"""Read and record the admin's decisions about one Build run.

Reading a page never writes. Nothing of a column that is not public leaves this service."""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import struct
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from autorag.engine import admin_review as ar
from autorag.engine import build_run, scan_answers, total_lines
from autorag.engine import generated_measures as gm
from autorag.engine.build_contract import Question
from autorag.engine.build_facts import CopyFacts
from autorag.engine.build_periods import label, name_token
from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_questions import question_states
from autorag.engine.knowledge_model import sha256_hex
from autorag.engine.plausibility import NEAR
from autorag.engine.sensitive import build_policy, column_key
from autorag.engine.source_registry import SourceRegistry

_MONTHS = ("January February March April May June July August September October November December").split()
_COLUMNS_SHOWN = 4  # monthly columns side by side on one question page
_OWN_WORDS = ("other", "dont_know")
_NO_FIGURES = {"period": "", "before": None}


def month_name(period: str) -> str:
    return label(period, _MONTHS)


def _written(value: Any) -> str:
    """An example as a person writes it: a package keeps a floating number as the bits it is stored with."""
    if value.type.kind != "float64":
        return value.lexical
    text = repr(struct.unpack(">d", bytes.fromhex(value.lexical))[0])
    return text[:-2] if text.endswith(".0") else text


def _together(reasons: Sequence[str]) -> list[str]:
    """The same reason for many months is one line with its months."""
    found: dict[str, list[str]] = {}
    for reason in reasons:
        dated = re.fullmatch(r"(.*?) from (\d{4}-\d{2})-\d{2}(.*)\.", reason)
        found.setdefault(dated[1] + dated[3] if dated else reason, []).extend([dated[2]] if dated else [])
    lines = []
    for text, periods in found.items():
        months = sorted(set(periods))
        if not months:
            lines.append(text)
        elif len(months) < 3:
            lines.append("{}: {}.".format(text, ", ".join(month_name(m) for m in months)))
        else:
            lines.append("{}: {} months, from {} to {}.".format(text, len(months), month_name(months[0]),
                                                                month_name(months[-1])))
    return lines


class BuildReviewService:
    """The journal of the run directory is authoritative; the packages and the admin rights service supply the facts.

    `settings`: (section, key) reader that also opens the run directory's file names (a ConfigService).
    `knowledge`: () -> the app's AdminKnowledge or None. `copy_again`: (accept_unaligned) -> None, starts a Build.
    `running`: () -> a Build is running now."""

    def __init__(self, root: Path, *, svc: Any, example_count: Callable[[], int] = lambda: 3,
                 knowledge: Callable[[], Any] = lambda: None, copy_again: Callable[[bool], None] | None = None,
                 running: Callable[[], bool] = lambda: False):
        self.root, self.svc, self.example_count = Path(root), svc, example_count
        self.knowledge, self.copy_again, self.running = knowledge, copy_again, running
        self.publisher: Callable[[str], None] | None = None  # the app sets these two: Publish, and the map now served
        self.served: Callable[[], str] = lambda: ""
        self.lists: Callable[[], Mapping[str, Any]] = lambda: {}  # the layer in use: what is left out, its rule texts

    # ---- reading
    def journal(self, create: bool = False) -> BuildJournal | None:
        path = build_run.file_of(self.root, self.svc, "journal_file")
        return BuildJournal(path) if create or path.is_file() else None

    def _read_without_questions(self, journal: BuildJournal | None) -> bool:
        """A Build that ran to its end and had nothing to ask: its figures can be prepared and published like any other."""
        return journal is not None and build_run.file_of(self.root, self.svc, "run_file").is_file()

    def _load(self) -> tuple[BuildJournal | None, list[Question], dict[str, str], dict[str, str]]:
        """journal, the questions (what a question depends on comes before it), their states, the answers that hold."""
        journal = self.journal()
        if journal is None:
            return None, [], {}, {}
        by_id = {q.id: q for q in (Question.model_validate_json(payload) for payload, _state in journal.questions())}
        order: dict[str, Question] = {}

        def place(question: Question) -> None:
            if question.id in order:
                return
            for needed in question.dependencies:
                if needed.id in by_id:
                    place(by_id[needed.id])
            order[question.id] = question

        for question in by_id.values():
            place(question)
        answers = {key: value for key, value in journal.answers().items() if key in order}
        return journal, list(order.values()), question_states(list(order.values()), answers), answers

    def _columns(self) -> dict[str, tuple[str, Any, Any]]:
        """column id -> (table name, column, profile)."""
        found = {}
        for package in build_run.load_packages(self.root, self.svc):
            if package.payload_kind != "TABLE":
                continue
            profiles = {p.column_id: p for p in package.payload.profiles}
            for column in package.payload.columns:
                found[column.resource.id] = (package.payload.table.name, column, profiles.get(column.resource.id))
        return found

    def _hashes(self) -> set[str]:
        return {value for p in build_run.load_packages(self.root, self.svc)
                for value in (p.package_hash, p.content_fingerprint)}

    def overview(self) -> dict[str, Any]:
        """What the next screen is about; no writes."""
        if self.running():
            return {"screen": "running"}
        journal, questions, states, answers = self._load()
        if questions and not build_run.key_matches(self.root, self.svc):
            return {"screen": "key"}
        events = journal.copy_events() if journal is not None else ()
        if events and events[-1][0] == "changed":
            return {"screen": "copy"}
        if not questions and not self._read_without_questions(journal):
            return {"screen": "none"}
        left = sum(1 for state in states.values() if state in ("open", "waiting"))
        common = {"mixed": [c for c in build_run.load_scans(self.root, self.svc) if c.get("mixed")],
                  "left": left, "total": len(questions), "clicks": journal.clicks(),
                  "of": sum(1 for state in states.values() if state != "not_needed"),
                  "unaligned": build_run.not_one_moment(self.root, self.svc),
                  "totals": {"left": total_lines.read(self.root)["left"], "doubt": total_lines.open_rows(self.root)},
                  "answered": [{"at": n, "title": q.wording.split("\n")[0],
                                "answer": next((c.label for c in q.choices if c.id == answers.get(q.id)), "")}
                               for n, q in enumerate(questions) if states[q.id] in ("answered", "deferred")]}
        ready = journal.ready()
        if ready is None:  # kept values can be changed until the Build is finished
            common["kept"] = [c for c in build_run.load_scans(self.root, self.svc) if "held" in c]
        # an update publishes while a question about something new is open: after the Publish it is still asked
        if ready is not None and not (self.served() == ready[0] and "open" in states.values()):
            documents, passages, _said = build_run.passages_of(self.root, self.svc)
            return {"screen": "ready", "blocked": _together(ready[1]), "published": self.served() == ready[0],
                    "documents": {"documents": documents, "passages": passages} if passages else None,
                    "text_only": ready[0].startswith("text:"),
                    "layer": self.lists() if self.served() == ready[0] else {},
                    "nothing": ready[0].startswith(build_run.NOTHING),
                    "can_publish": self.publisher is not None and not ready[0].startswith(build_run.NOTHING),
                    "tables": self._tables(questions, states), **common}
        first = next((n for n, q in enumerate(questions) if states[q.id] == "open"), None)
        if first is None:
            return {"screen": "finish", **common}
        return {"screen": "question", "at": first, **common}

    def _tables(self, questions: list[Question], states: Mapping[str, str]) -> dict[str, Any] | None:
        """"n of m tables used": each one left out with its reason and, where an answer left it out, the way back."""
        rows = build_run.used_tables(self.root, self.svc)
        if not rows:
            return None
        def asked(table: str) -> int | None:
            return next((n for n, q in enumerate(questions) if states[q.id] == "answered" and q.kind == "membership"
                         and any(table in c.effect.target_ids for c in q.choices if c.effect.kind == "select_members")),
                        None)
        return {"used": sum(role != "left" for _t, _n, role, _w in rows), "of": len(rows),
                "explains": [name for _t, name, role, _w in rows if role == "explains"],
                "notes": [{"name": name, "note": why} for _t, name, role, why in rows if role != "left" and why],
                "left": [{"name": name, "reason": why, "at": asked(table)}
                         for table, name, role, why in rows if role == "left"]}

    def page(self, at: int | None = None) -> dict[str, Any]:
        data = self.overview()
        if data["screen"] in ("running", "copy", "none", "key"):
            return data
        _journal, questions, states, _answers = self._load()
        if at is None:
            if data["screen"] != "question":
                return data
            at = data["at"]
        if not 0 <= at < len(questions) or states[questions[at].id] in ("waiting", "not_needed"):
            return data
        return {**data, "screen": "question", "at": at, "question": self._question(at, questions, states)}

    def _question(self, at: int, questions: list[Question], states: Mapping[str, str]) -> dict[str, Any]:
        question = questions[at]
        journal = self.journal()
        answers = journal.answer_records()
        columns = self._columns()
        hashes = self._hashes()
        lines = [line for line in question.wording.split("\n") if line.strip()]
        earlier = [n for n in range(at) if states[questions[n].id] in ("open", "answered", "deferred")]
        item: dict[str, Any] = {
            "id": question.id, "proposal_hash": question.proposal_hash, "kind": question.kind,
            "title": lines[0] if lines else "", "lines": lines[1:],
            "stale": any(e.content_hash not in hashes for e in question.evidence),
            "answer": answers.get(question.id, {}).get("choice_id") or "",
            "choices": [{"id": c.id, "label": c.label, "consequence": c.consequence}
                        for c in question.choices if c.id not in _OWN_WORDS],
            "unknown_consequence": next((c.consequence for c in question.choices if c.id == "dont_know"), ""),
            "previous": earlier[-1] if earlier else None}
        entries = self._entries(question)
        if question.kind == "scan":
            item["other"] = self._own_fields(question)
            held = self._scan_cells()
            values = next(c for c in question.choices if c.id == "other").effect.values
            record = answers.get(question.id, {})
            item["seen"] = record.get("id", "none")  # the answer this page was drawn over
            saved = None
            if record.get("choice_id") == "other":
                saved = json.loads(record["verbatim"]).get("scan", {})
            elif record.get("choice_id") == "right":
                saved = {cell["key"]: cell["read"] for cell in item["other"]["cells"]}
            for cell, v in zip(item["other"]["cells"], values):
                source = held.get((v.value[1], v.value[2]), {})
                cell["crops"] = source.get("crops", [])
                cell["page"] = source.get("page", "")
                cell["row_name"] = source.get("row_name", "")
                cell.update(self._judged_cell(cell["read"], source))
                cell["saved"] = saved is not None
                cell["value"] = cell["shown"] if saved is None else saved.get(cell["key"], "")
                cell["skipped"] = saved is not None and not cell["value"]
                item["proofs"] = source.get("proofs", [])
        elif entries:
            for entry in entries:
                entry["private"] = all(i in columns and columns[i][1].privacy != "public" for i in entry["ids"])
            item["entries"] = entries
        else:
            item["columns"] = self._examples(question, columns)
            item["other"] = self._own_fields(question)
        figures = journal.figures(question.id)
        if figures is None and any(c.effect.kind == "set_unit" for c in question.choices):
            item["conversion"] = self._conversion(_NO_FIGURES, "1", None)
        elif figures is not None:
            found = json.loads(figures)
            yes = next(c for c in question.choices if c.effect.kind == "set_unit")
            factor = yes.effect.values[0].value
            item["conversion"] = self._conversion(found, factor, found["by_factor"].get(factor))
        return item

    def _scan_cells(self) -> dict[tuple[str, str], Mapping[str, Any]]:
        return {(c["column_id"], str(c["row"])): c
                for c in build_run.load_scans(self.root, self.svc) if not c.get("mixed")}

    @staticmethod
    def _judged_cell(read: str, source: Mapping[str, Any]) -> dict[str, Any]:
        """What the readings saw at one place. `shown`: the value filled in, when every reading saw it, or when one
        differs and the number cut out and read again confirms the others (`proposed`)."""
        cell = {**source, "read": read}
        agree = scan_answers.agrees(cell)
        found = scan_answers.readings(cell)
        if any(any(ch.isdigit() for ch in text) for text in found):  # "TTA" read for a number is no choice to offer
            found = [text for text in found if any(ch.isdigit() for ch in text)]
        proposal = "" if agree else source.get("proposal", "")
        return {"readings": found, "agree": agree, "shown": read if agree else proposal, "proposed": bool(proposal),
                "why": source.get("why", ""), "look": scan_answers.needs_look(cell)}

    def _resolve(self, question: Question, fields: Mapping[str, str]) -> tuple[str, Any]:
        """What Save means: ("open", number), ("invalid", None) or ("values", [(cell, value or "" = not used)])."""
        cells = self._own_fields(question)["cells"]
        keys = {c["key"] for c in cells}
        if any(name.rpartition("cell:")[0] not in ("", "pick:", "mark:", "skip:")
               or "cell:" + name.rpartition("cell:")[2] not in keys for name in fields):
            return "invalid", None
        held = self._scan_cells()
        values = next(c for c in question.choices if c.id == "other").effect.values
        result, still = [], 0
        for cell, v in zip(cells, values):
            key = cell["key"]
            source = held.get((v.value[1], v.value[2]), {})
            judged = self._judged_cell(cell["read"], source)
            typed, pick = fields.get(key, "").strip(), fields.get("pick:" + key, "")
            shown = judged["shown"].strip()
            if pick and pick not in judged["readings"]:
                return "invalid", None
            if "skip:" + key in fields:
                value = ""
            elif typed and typed != shown:
                value = typed
            elif pick and (not typed or pick != shown):
                value = pick
            elif shown and typed == shown and fields.get("mark:" + key) == "ok":
                value = shown
            else:
                still += 1
                continue
            place = "{} {}{}".format(cell["column"], cell["row"],
                                     " {}".format(source["row_name"]) if source.get("row_name") else "")
            if source.get("page"):
                place = "{}, {}".format(source["page"], place)
            result.append(({**cell, "place": place}, value))
        return ("open", still) if still else ("values", result)

    def rows(self, words: Callable[..., str]) -> dict[str, Any] | None:
        """The open questions of one kind as rows of one page (POINT-24). None where there is only one, or where the
        next question has a page of its own (a scanned page, a list confirmed as one)."""
        data = self.overview()
        if data["screen"] != "question":
            return None
        _journal, questions, states, _answers = self._load()
        kind = questions[data["at"]].kind
        if kind == "scan":
            return None
        hashes, holding = self._hashes(), self.journal().answer_records()
        rows = []
        for at, question in enumerate(questions):
            if question.kind != kind or states[question.id] != "open" or self._entries(question):
                continue
            item = self._question(at, questions, states)
            plain = [(c["id"], c["label"]) for c in item["choices"]]
            unit = any(c.effect.kind == "set_unit" for c in question.choices)
            near = (item.get("conversion") or {}).get("result") == NEAR
            # what has to be typed, or confirmed a second time, keeps its own page
            if item["stale"] or (item.get("other") or {}).get("unknown") or not plain or unit and not near:
                if not rows:
                    return None
                continue
            lines = item["lines"]
            consequences = {c.id: c.consequence for c in question.choices}
            proposal = "yes" if any(cid == "yes" for cid, _ in plain) and (question.evidence or lines) else None
            if unit:
                plain = [(cid, label) for cid, label in plain if cid == "yes"]
            shown = "; ".join("{}: {}".format(c["name"], ", ".join(c["values"][:3]))
                              for c in item.get("columns") or [] if not c["private"] and c.get("values"))
            rows.append(ar.ReviewRow(
                item_id=question.id, name=item["title"], value=dict(plain).get(proposal, ""),
                effect=consequences.get(proposal, ""), evidence=" ".join(lines) or shown, proposal=proposal,
                choices=tuple((cid, text) for cid, text in plain if cid != proposal), later=True,
                proposal_revision=question.proposal_hash[:16],
                former_answer_revision=holding.get(question.id, {}).get("id", ""),
                details=tuple("{}: {}".format(c.label, c.consequence) for c in question.choices
                              if c.id not in _OWN_WORDS),
                link=("/admin/build-review?at={}".format(at), words("ADMIN-REVIEW-ALONE"))))
        if len(rows) < 2:
            return None
        return {**data, "kind": kind, "rows": rows}

    def save_rows(self, principal: str, choices: Mapping[str, str]) -> str:
        """question id -> choice id, as one save: all of them or none."""
        journal, questions, states, _answers = self._load()
        if journal is None or self.running():
            return "stale"
        by_id, hashes = {q.id: q for q in questions}, self._hashes()
        holding = journal.answer_records()
        answers = []
        for question_id, choice_id in choices.items():
            question = by_id.get(question_id)
            if question is None or states[question_id] != "open" or any(e.content_hash not in hashes
                                                                        for e in question.evidence):
                return "stale"
            choice = next((c for c in question.choices if c.id == choice_id and c.id != "other"), None)
            if choice is None or self._entries(question) or question.kind == "scan":
                return "invalid"
            answers.append((question_id, question.proposal_hash, holding.get(question_id, {}).get("id", ""),
                            choice.label, choice.id))
        try:
            journal.submit_answers(answers, principal)
        except ValueError:
            return "stale"
        return "saved"

    @staticmethod
    def _entries(question: Question) -> list[dict[str, Any]]:
        """The entries of a list that is confirmed as one; each can be taken out."""
        yes = next((c for c in question.choices if c.id == "yes"), None)
        if question.kind != "mapping" or yes is None or yes.effect.kind != "set_mapping":
            return []
        return [{"key": v.value[2], "table": v.value[0], "name": v.value[1], "months": len(v.value) - 2,
                 "ids": list(v.value[2:])} for v in yes.effect.values if v.kind == "string_list"]

    def _examples(self, question: Question, columns: Mapping[str, tuple]) -> list[dict[str, Any]]:
        wanted = [e.content_id for e in question.evidence if e.content_id in columns]
        if not wanted:
            wanted = [i for c in question.choices for i in c.effect.target_ids if i in columns]
        wanted = list(dict.fromkeys(wanted))
        if len(wanted) > _COLUMNS_SHOWN:  # one per written name first, then the newest
            first = list({columns[i][1].resource.name: i for i in reversed(wanted)}.values())[::-1]
            wanted = list(dict.fromkeys([*first, wanted[0], wanted[-1]]))[:_COLUMNS_SHOWN]
        shown = []
        for column_id in wanted:
            table, column, profile = columns[column_id]
            period = name_token(table)
            private = column.privacy != "public"
            values = [] if private or profile is None else [_written(v) for v in profile.examples[:self.example_count()]]
            item = {"month": month_name(period) if period else table, "name": column.resource.name,
                    "private": private, "values": values}
            if len(set(values)) < len(values):  # "183, 183, 147" says little: the different values and how often each
                counts = self._common(column_id)
                if counts:
                    item["counts"] = counts
                else:
                    item["values"] = list(dict.fromkeys(values))
            shown.append((period or table, item))
        return [item for _when, item in sorted(shown, key=lambda found: found[0])]

    def _common(self, column_id: str) -> list[tuple[str, int]]:
        """The most frequent values of one public column over every row of the copy; none without the copy."""
        if not build_run.file_of(self.root, self.svc, "copy_file").is_file():
            return []
        return self._facts().common(column_id, self.example_count())

    @staticmethod
    def _own_fields(question: Question) -> dict[str, Any]:
        """What "Something else" asks for. Only words the app can read may change the map."""
        other = next((c for c in question.choices if c.id == "other"), None)
        if other is None:
            return {}
        if question.kind == "scan":
            return {"type": "scan", "cells": [{"key": scan_answers.cell_key(n), "row": v.value[2], "read": v.value[3],
                                               "column": v.value[4]} for n, v in enumerate(other.effect.values)]}
        if any(c.effect.kind == "set_unit" for c in question.choices):
            return {"type": "factor"}
        if question.kind == "codes":
            meanings: dict[str, str] = {}
            for entry in other.effect.values:
                _table, code, meaning, _count = entry.value
                meanings[code] = meanings.get(code) or meaning
            return {"type": "codes", "codes": sorted(meanings.items()),
                    "unknown": any(not meaning for meaning in meanings.values())}
        if any(c.effect.kind == "set_coverage" and c.id == "through" for c in question.choices):
            return {"type": "day"}
        if question.kind == "relationship" and len(other.effect.values) == 3:
            return {"type": "names", "names": list(other.effect.values[2].value)}
        return {"type": "words"}

    def _conversion(self, found: Mapping[str, Any], factor: str, figures: Mapping[str, Any] | None) -> dict[str, Any]:
        before = found.get("before")
        month = found["period"]
        shown = {"factor": factor, "period": month_name(month) if re.fullmatch(r"\d{4}-\d{2}(-\d{2}/\d{4}-\d{2}-\d{2})?", month or "") else month,
                 "before": _number(before), "after": _number(None if before is None else before * float(factor)),
                 "typical": None, "typical_others": None, "result": "missing"}
        if figures and figures.get("typical") is not None and figures.get("typical_others") is not None:
            shown.update(typical=_number(figures["typical"]), typical_others=_number(figures["typical_others"]),
                         result=figures["result"])
        return shown

    # ---- answering
    def answer(self, principal: str, question_id: str, proposal_hash: str, choice_id: str,
               fields: Mapping[str, str], confirmed: bool,
               confirmation_hash: str | None = None, seen: str | None = None) -> tuple[str, dict[str, Any]]:
        """("saved" | "stale" | "elsewhere" | "invalid" | "confirm", what the confirmation page shows)."""
        journal, questions, states, _answers = self._load()
        question = next((q for q in questions if q.id == question_id), None)
        if journal is None or question is None or question.proposal_hash != proposal_hash:
            return "stale", {}
        if any(e.content_hash not in self._hashes() for e in question.evidence) or self.running():
            return "stale", {}
        if states[question_id] in ("waiting", "not_needed"):
            return "stale", {}
        if question.kind == "scan":
            if seen is not None and seen != journal.answer_records().get(question_id, {}).get("id", "none"):
                return "elsewhere", {}  # answered in another window meanwhile: that answer was not on this page
            changes = None
            if choice_id == "save":
                kind, found = self._resolve(question, fields)
                if kind == "open":
                    return "open", {"open": found, "at": next(n for n, q in enumerate(questions) if q.id == question_id)}
                if kind == "invalid":
                    return "invalid", {}
                changes = [{"place": c["place"], "read": c["read"], "value": value}
                           for c, value in found if value != c["read"].strip() or not value]
                choice_id = "other" if changes else "right"
                fields = {c["key"]: value for c, value in found} if changes else {}
            elif choice_id == "right":  # only where no value is left to be decided
                held = self._scan_cells()
                values = next(c for c in question.choices if c.id == "other").effect.values
                if fields or not all(self._judged_cell(v.value[3], held.get((v.value[1], v.value[2]), {}))["shown"]
                                     == v.value[3] != "" for v in values):
                    return "invalid", {}
        else:
            changes = None
        choice = next((c for c in question.choices if c.id == choice_id), None)
        if choice is None or self._entries(question):
            return "invalid", {}
        verbatim, typed = choice.label, []
        if choice_id == "other":
            made = self._typed(question, fields)
            if made is None:
                return "invalid", {}
            verbatim, typed = made
        elif fields:
            return "invalid", {}
        check = None
        figures = journal.figures(question_id)
        if figures is None and choice_id != "dont_know" and any(c.effect.kind == "set_unit" for c in question.choices):
            check = self._conversion(_NO_FIGURES, "1", None)  # nothing to check against: the second confirmation says so
        elif figures is not None and choice_id != "dont_know":
            found = json.loads(figures)
            factor = (choice.effect.values[0].value if choice.effect.kind == "set_unit"
                      else json.loads(verbatim)["factor"])
            values = found["by_factor"].get(factor)
            if values is None:  # a factor the admin typed: compared now, over every row
                values = build_run.compare(found["parts"], factor, self._facts(), self.svc)
            shown = self._conversion(found, factor, values)
            if shown["result"] != NEAR:
                check = shown
        scan_confirmation = (sha256_hex(json.dumps([question_id, proposal_hash, verbatim], ensure_ascii=False))
                             if choice_id == "other" and question.kind == "scan" else None)
        scan_changed = scan_confirmation is not None and confirmed and confirmation_hash != scan_confirmation
        if (choice_id == "other" or check is not None) and (not confirmed or scan_changed):
            return "confirm", {"question": question.wording.split("\n")[0], "choice": choice.label, "typed": typed,
                               "conversion": check, "confirmation_hash": scan_confirmation, "changes": changes}
        try:
            journal.submit_answer(question_id, proposal_hash, principal, verbatim, choice_id, replace=True,
                                  confirmed_hash=sha256_hex(verbatim) if choice_id == "other" else None,
                                  clicks=2 if confirmed else 1)
        except ValueError:
            return "stale", {}
        return "saved", {}

    def change_kept(self, table_id: str, column_id: str, row: str, old: str, value: str) -> str:
        """Another value for one that was decided in an earlier Build; "" = the value is not used."""
        journal = self.journal()
        if journal is None or journal.ready() is not None or self.running():
            return "stale"
        cells = build_run.load_scans(self.root, self.svc)
        cell = next((c for c in cells if "held" in c and (c["table_id"], c["column_id"], str(c["row"])) ==
                     (table_id, column_id, row)), None)
        if cell is None:
            return "stale"
        if cell["held"] != old:
            return "elsewhere"
        cell["held"] = value.strip()
        build_run.file_of(self.root, self.svc, "scan_file").write_text(json.dumps(cells, ensure_ascii=False),
                                                                      encoding="utf-8")
        return "saved"

    def _facts(self) -> CopyFacts:
        return CopyFacts(build_run.file_of(self.root, self.svc, "copy_file"),
                         build_run.private_columns(build_run.load_packages(self.root, self.svc)))

    def _typed(self, question: Question, fields: Mapping[str, str]) -> tuple[str, list[tuple[str, str]]] | None:
        """(the answer as the map reads it, what the confirmation shows), or None when the words cannot be used."""
        wanted = self._own_fields(question)
        kind = wanted.get("type")
        values = {key: value.strip() for key, value in fields.items()}
        if kind == "factor":
            try:
                number = Decimal(values.get("factor", "").replace(",", "."))
            except InvalidOperation:
                return None
            if set(values) != {"factor"} or not number.is_finite() or number <= 0:
                return None
            text = format(number, "f")
            return json.dumps({"factor": text}), [("factor", text)]
        if kind == "codes":
            keys = {"code:{}".format(n): code for n, (code, _meaning) in enumerate(wanted["codes"])}
            if set(values) - set(keys) or any(not values.get(k) for k, (_c, m) in zip(keys, wanted["codes"]) if not m):
                return None
            meant = {keys[key]: value for key, value in values.items() if value}
            if not meant:
                return None
            return json.dumps({"codes": meant}, ensure_ascii=False, sort_keys=True), sorted(meant.items())
        if kind == "day":
            try:
                day = dt.date.fromisoformat(values.get("day", ""))
            except ValueError:
                return None
            first, after = question.scope.period_start.date(), question.scope.period_end.date()
            if set(values) != {"day"} or not first <= day < after:
                return None
            return json.dumps({"day": day.isoformat()}), [("day", day.isoformat())]
        if kind == "scan":
            cells = {cell["key"]: cell for cell in wanted["cells"]}
            if set(values) - set(cells):
                return None
            own = {key: value for key, value in values.items() if value}
            shown = [("{} {}".format(cells[key]["column"], cells[key]["row"]), value) for key, value in own.items()]
            return json.dumps({"scan": own}, ensure_ascii=False, sort_keys=True), shown
        if kind == "names":
            names = [values.get("name:{}".format(n), "") for n in range(len(wanted["names"]))]
            if len(values) != len(names) or not all(names) or len({n.casefold() for n in names}) != len(names):
                return None
            return json.dumps({"names": names}, ensure_ascii=False), list(zip(wanted["names"], names))
        if set(values) != {"words"} or not values["words"]:
            return None
        return json.dumps({"note": values["words"]}, ensure_ascii=False), [("words", values["words"])]

    def confirm_list(self, principal: str, question_id: str, proposal_hash: str, kept: Sequence[str]) -> str:
        """One confirmation for the whole list; `kept`: the entries the admin left in it."""
        journal, questions, states, _answers = self._load()
        question = next((q for q in questions if q.id == question_id), None)
        if journal is None or question is None or question.proposal_hash != proposal_hash or self.running():
            return "stale"
        entries = {e["key"]: e["ids"] for e in self._entries(question)}
        if not entries or states[question_id] in ("waiting", "not_needed"):
            return "invalid"
        if len(set(kept)) != len(kept) or not set(kept) <= set(entries):
            return "invalid"
        selected = tuple(column for key in entries if key in set(kept) for column in entries[key])
        choice = next(c for c in question.choices if c.id == ("yes" if selected else "no"))
        try:
            journal.submit_answer(question_id, proposal_hash, principal, choice.label, choice.id, replace=True,
                                  selected=selected, clicks=1)
        except ValueError:
            return "stale"
        return "saved"

    def finish(self, principal: str) -> str:
        journal, questions, states, _answers = self._load()
        if journal is None or (not questions and not self._read_without_questions(journal)) or any(s in ("open", "waiting") for s in states.values()) or self.running():
            return "stale"
        try:
            build_run.finish(self.root, self.svc, principal)
        except build_run.RunError as exc:
            logging.getLogger(__name__).error("figures_failed reason=%s", exc)  # a reason code, no data
            return "stale" if str(exc) == "build_changed" else "failed"
        return "saved"

    def total_answer(self, principal: str, key: str, choice: str) -> str:
        """The admin says what a line that says total is. A layer in use is prepared and published again with it."""
        journal = self.journal()
        if journal is None or self.running() or not total_lines.answer(self.root, key, choice):
            return "stale"
        ready = journal.ready()
        if ready is None:  # the next preparation takes the answer
            return "saved"
        published = self.served() == ready[0]
        try:
            build_run.finish(self.root, self.svc, principal)
        except build_run.RunError as exc:
            logging.getLogger(__name__).error("figures_failed reason=%s", exc)
            return "failed"
        return self.publish(principal) if published and self.publisher is not None else "saved"

    def publish(self, principal: str, without: bool = True) -> str:
        """The admin's Publish button: from now on the chat answers from what was prepared. `without` False: a table that
        is not used was not knowingly left out on the page, so nothing is published."""
        if not without and any(role == "left" for _t, _n, role, _w in build_run.used_tables(self.root, self.svc)):
            return "invalid"
        journal = self.journal()
        if journal is None or journal.ready() is None or self.publisher is None or self.running():
            return "stale"
        try:
            self.publisher(principal)
        except build_run.RunError as exc:
            return "stale" if str(exc) == "build_changed" else "failed"
        except Exception as exc:  # the layer in use stays; only the kind of the failure is logged
            logging.getLogger(__name__).error("publish_failed err=%s", type(exc).__name__)
            return "failed"
        return "saved"

    # ---- the copy
    def build_again(self, principal: str, accept_unaligned: bool) -> str:
        if self.copy_again is None or self.running():
            return "invalid"
        journal = self.journal()
        if journal is None:
            return "invalid"
        if accept_unaligned:
            events = journal.copy_events()
            if not events or events[-1][0] != "changed":
                return "stale"
        journal.note_copy("accepted" if accept_unaligned else "again", principal)
        self.copy_again(accept_unaligned)
        return "saved"

    # ---- private columns
    def _registry(self) -> SourceRegistry:
        return SourceRegistry(build_run.file_of(self.root, self.svc, "registry_file"))

    def _built_private(self) -> list[dict[str, Any]] | None:
        """The closed columns of the last Build, one entry per column name; None when there is no Build."""
        columns = self._columns()
        if not columns:
            return None
        config = self.svc.load()
        policy, personal = build_policy(config, self.svc), gm.Settings.read(self.svc)
        opened = self._registry().opened_names()
        closed_by_hand = self._registry().closed_names()
        contact = set(self.svc.engine_setting("sensitive_floor", "value_patterns"))
        found: dict[str, dict[str, Any]] = {}
        for table, column, _profile in columns.values():
            key, name = column_key(column.resource.name), column.resource.name
            said = str(column.comment or "").split(":")[0]
            # "please confirm": in the layer although too few values were there to judge; the admin can close it here
            unjudged = column.privacy == "public" and said == "please confirm"
            if column.privacy == "public" and key not in opened and not unjudged and key not in closed_by_hand:
                continue
            strong = said in contact or policy.name_match(name) or gm.is_personal(name, personal, table)
            item = found.setdefault(key, {
                "id": "build:" + key, "table": table, "name": name, "reason": column.comment or column.privacy,
                "open": key not in closed_by_hand and (key in opened or column.privacy == "public"),
                "strong_warning": strong, "lists": 0,
                "counted": column.type.kind != "binary" and not policy.secret_name(name),
                "last_opened_by": opened.get(key, ("", ""))[0],
                "last_opened_at": opened.get(key, ("", ""))[1][:16].replace("T", " ")})
            item["lists"] += 1
        return [found[key] for key in sorted(found)]

    def private_columns(self, principal: str) -> list[dict[str, Any]] | None:
        """Every closed (or knowingly opened) column with its reason and its use; None while there is neither a Build nor
        a knowledge layer."""
        built = self._built_private()
        if built is not None:
            return built
        knowledge = self.knowledge()
        if knowledge is None:
            return None
        from autorag.engine import column_model
        found = column_model.found(knowledge.source_id)
        held = {subject: item for subject, item in found.items()
                if item.get("state") in {column_model.CLOSED, column_model.OPENED}}
        listed = knowledge.columns(principal)
        names: dict[str, tuple[str, str, str, bool]] = {}
        for _table, entries in listed.get("tables", ()):
            for entry in entries:
                proposal = entry.get("proposal")
                if proposal is None:
                    continue
                personal = proposal.kind in {gm.P_PERSONAL, gm.P_NAMES}
                names[proposal.subject] = (proposal.table, proposal.column, proposal.reason, personal)
                if entry.get("choice") == gm.HIDDEN:
                    held.setdefault(proposal.subject, {"table": proposal.table, "column": proposal.column,
                                                       "reason": proposal.reason, "kind": proposal.kind,
                                                       "state": column_model.CLOSED})
                elif personal and entry.get("choice") == gm.USE:
                    held.setdefault(proposal.subject, {"table": proposal.table, "column": proposal.column,
                                                       "reason": proposal.reason, "kind": proposal.kind,
                                                       "state": column_model.OPENED})
        journal = self.journal()
        opened = journal.openings() if journal is not None else {}
        result = []
        for subject, item in sorted(held.items()):
            table, column, reason, strong = names.get(
                subject, (str(item.get("table", "")), str(item.get("column", "")),
                          str(item.get("reason", "")), item.get("kind") in {gm.P_PERSONAL, gm.P_NAMES}))
            who, when = opened.get(subject, ("", ""))
            result.append({"id": subject, "table": table, "name": column, "reason": reason,
                           "open": item.get("state") == column_model.OPENED, "strong_warning": strong,
                           "last_opened_by": who, "last_opened_at": when[:16].replace("T", " ")})
        return result

    def set_private_open(self, principal: str, column_id: str, opened: bool) -> str:
        if column_id.startswith("build:"):  # takes effect at the next copy
            current = next((item for item in self._built_private() or () if item["id"] == column_id), None)
            if current is None or current["open"] == opened or self.running():
                return "stale"
            if opened and not current["counted"]:
                return "invalid"
            at = dt.datetime.now(dt.timezone.utc).isoformat()
            self._registry().set_opened(column_id[len("build:"):], principal, at, opened)
            self._registry().set_closed(column_id[len("build:"):], principal, at, not opened)
            if opened:
                self.journal(create=True).note_opening(column_id, principal)
            return "saved"
        knowledge = self.knowledge()
        if knowledge is None:
            return "invalid"
        from autorag.engine import column_model
        found = column_model.found(knowledge.source_id).get(column_id)
        current = next((item for item in self.private_columns(principal) if item["id"] == column_id), None)
        if current is None or current["open"] == opened:
            return "stale"
        try:
            if opened:
                if found is not None and found.get("state") == column_model.CLOSED:
                    from autorag.ui import understood_pages
                    result = understood_pages.look_at(knowledge, principal, str(found.get("table", "")),
                                                      column_model.CLOSED, "open")
                else:
                    result = knowledge.choose(column_id, gm.USE, by=principal, name="", words=(), time_column="")
                if result != "saved":
                    return "invalid"
                self.journal(create=True).note_opening(column_id, principal)
            else:
                knowledge.close_column(column_id)
        except (ValueError, PermissionError):
            return "invalid"
        return "saved"


def _number(value: float | None) -> str | None:
    """A figure as a person writes it: no more than three significant places after the point."""
    if value is None:
        return None
    if value == int(value) or abs(value) >= 100:
        return "{:,.0f}".format(value)
    return "{:.3g}".format(value)
