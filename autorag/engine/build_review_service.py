"""Read and record the admin decisions for one resumable Build run."""
from __future__ import annotations

import json
import datetime as dt
from pathlib import Path
from typing import Any, Callable, Sequence

from autorag.engine.build_contract import Question
from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_questions import count_clicks
from autorag.engine.source_package import Envelope
from autorag.engine.copy_writer import NOT_ONE_MOMENT

# Supplied by the app-coreone branch. The copy engine owns the figure calculation.
from autorag.engine.plausibility import FAR, NEAR, NOT_COMPARABLE, Figures

_COPY_DECISION_ID = "build-review-copy-consistency"
_PRIVATE_AUDIT_ID = "build-review-private-audit"
_CLICK_COUNT_ID = "build-review-click-count"


class BuildReviewService:
    """The journal is authoritative; packages and the existing admin rights service supply supporting facts."""

    def __init__(self, journal: BuildJournal, *, packages: Sequence[Envelope] = (), knowledge: Any = None,
                 run_dir: Path | None = None, settings: Callable[[str], Any] | None = None,
                 figures_for_question: Callable[[Question], Figures | None] | None = None,
                 retry_copy: Callable[..., Any] | None = None,
                 copy_note: Callable[[], str | None] | None = None):
        self.journal = journal
        self.packages = tuple(packages)
        self.knowledge = knowledge
        self.run_dir = Path(run_dir) if run_dir is not None else journal.path.parent
        self.settings = settings
        self.figures_for_question = figures_for_question
        self.copy_runner = retry_copy
        self.copy_note_reader = copy_note

    @classmethod
    def from_run_dir(cls, run_dir: Path, *, packages: Sequence[Envelope], **services: Any) -> "BuildReviewService":
        """Open the live Build journal in its run directory; callers pass its package and app services."""
        root = Path(run_dir)
        journals = tuple(path for path in root.glob("*.sqlite") if path.is_file())
        if len(journals) != 1:
            raise ValueError("build_journal_not_unique")
        return cls(BuildJournal(journals[0]), packages=packages, run_dir=root, **services)

    def _question_rows(self) -> tuple[tuple[Question, str], ...]:
        with self.journal._connect() as db:
            rows = db.execute("SELECT payload,state FROM questions ORDER BY question_id").fetchall()
        return tuple((Question.model_validate_json(payload), state) for payload, state in rows)

    def _answers(self) -> dict[str, str]:
        return self.journal.answers()

    @staticmethod
    def _clear_match_question(question: Question) -> bool:
        yes = next((choice for choice in question.choices if choice.id == "yes"), None)
        return (question.kind == "mapping" and not question.evidence and question.scope.period_start is None
                and yes is not None and yes.effect.kind == "set_mapping"
                and tuple(yes.effect.target_ids) == tuple(question.subject_ids))

    @staticmethod
    def _conversion_question(question: Question) -> bool:
        return question.kind == "unit" and any(choice.effect.kind == "set_unit" for choice in question.choices)

    def _clear_match_rows(self, question: Question) -> list[dict[str, str]]:
        columns = {column.resource.id: (package, column)
                   for package in self.packages if package.payload_kind == "TABLE"
                   for column in package.payload.columns}
        result = []
        yes = next(choice for choice in question.choices if choice.id == "yes")
        for target_id in yes.effect.target_ids:
            found = columns.get(target_id)
            if found is None:
                continue
            package, column = found
            stamp = package.data_time.snapshot_at or package.data_time.source_modified or package.data_time.read_finished
            month = stamp.strftime("%B %Y") if stamp else package.payload.table.name
            result.append({"question_id": question.id, "target_id": target_id,
                           "label": "{}: {}".format(month, column.resource.name)})
        return result

    def _examples(self, question: Question) -> tuple[list[str], list[dict[str, Any]]]:
        by_column = {column.resource.id: (package, column)
                     for package in self.packages if package.payload_kind == "TABLE"
                     for column in package.payload.columns}
        months: list[str] = []
        columns: list[dict[str, Any]] = []
        for evidence in question.evidence:
            found = by_column.get(evidence.content_id)
            if found is None:
                continue
            package, column = found
            stamp = package.data_time.snapshot_at or package.data_time.source_modified or package.data_time.read_finished
            month = stamp.strftime("%B %Y") if stamp else package.payload.table.name
            profile = next((item for item in package.payload.profiles if item.column_id == column.resource.id), None)
            private = column.privacy != "public"
            limit = int(self.settings("example_count")) if self.settings is not None else 0
            values = [] if private or profile is None else [item.lexical for item in profile.examples[:limit]]
            months.append(month)
            columns.append({"name": column.resource.name, "private": private, "values": values})
        return months, columns

    def _typical(self, question: Question) -> dict[str, Any] | None:
        if self.figures_for_question is None:
            return None
        figures = self.figures_for_question(question)
        if figures is None:
            return None
        if figures.typical is None or figures.typical_others is None:
            return None
        return {"converted": figures.typical, "other_months": figures.typical_others,
                "far": figures.result == FAR, "not_comparable": figures.result == NOT_COMPARABLE,
                "near": figures.result == NEAR}

    def _private_columns(self, principal: str) -> list[dict[str, Any]]:
        if self.knowledge is None:
            return []
        from autorag.engine import column_model, generated_measures as gm
        found = column_model.found(self.knowledge.source_id)
        held = {subject: item for subject, item in found.items()
                if item.get("state") in {column_model.CLOSED, column_model.OPENED}}
        listed = self.knowledge.columns(principal)
        names: dict[str, tuple[str, str, str, bool]] = {}
        audit = self._read_private_audit()
        for table, entries in listed.get("tables", ()):
            for entry in entries:
                proposal = entry.get("proposal")
                if proposal is not None:
                    personal = proposal.kind in {gm.P_PERSONAL, gm.P_NAMES}
                    names[proposal.subject] = (proposal.table, proposal.column, proposal.reason, personal)
                    if entry.get("choice") == gm.HIDDEN:
                        held.setdefault(proposal.subject, {"table": proposal.table, "column": proposal.column,
                                                            "reason": proposal.reason, "kind": proposal.kind,
                                                            "state": column_model.CLOSED})
                    elif proposal.kind in {gm.P_PERSONAL, gm.P_NAMES} and entry.get("choice") == gm.USE:
                        held.setdefault(proposal.subject, {"table": proposal.table, "column": proposal.column,
                                                            "reason": proposal.reason, "kind": proposal.kind,
                                                            "state": column_model.OPENED})
        result = []
        for subject, item in sorted(held.items()):
            table, column, reason, strong = names.get(
                subject, (str(item.get("table", "")), str(item.get("column", "")),
                          str(item.get("reason", "")), item.get("kind") in {gm.P_PERSONAL, gm.P_NAMES}))
            last = audit.get(subject, {})
            result.append({"id": subject, "name": column, "reason": reason,
                           "open": item.get("state") == column_model.OPENED,
                           "strong_warning": strong,
                           "last_opened_by": str(last.get("who", "")),
                           "last_opened_at": str(last.get("when", ""))})
        return result

    def _read_private_audit(self) -> dict[str, dict[str, str]]:
        with self.journal._connect() as db:
            row = db.execute("SELECT payload FROM claims WHERE claim_id=?", (_PRIVATE_AUDIT_ID,)).fetchone()
        try:
            value = json.loads(row[0]) if row is not None else {}
        except (TypeError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def review_page(self, principal: str) -> dict[str, Any]:
        rows = self._question_rows()
        answers = self._answers()
        questions = []
        clear_matches = []
        for question, state in rows:
            if self._clear_match_question(question):
                if state == "open" and not self._is_stale(question):
                    matches = self._clear_match_rows(question)
                    if matches:
                        clear_matches.extend(matches)
                        continue
            months, columns = self._examples(question)
            answer = answers.get(question.id, "")
            stale = self._is_stale(question)
            item = {"id": question.id, "proposal_hash": question.proposal_hash, "state": state, "stale": stale,
                    "wording": question.wording, "choices": [{"id": choice.id, "label": choice.label,
                    "consequence": choice.consequence} for choice in question.choices], "months": months,
                    "columns": columns, "answer": answer, "editable": state in {"answered", "deferred"},
                    "why": "", "evidence": [{"private": self._evidence_private(evidence.content_id),
                    "quote": evidence.quote or ""} for evidence in question.evidence]}
            if self._conversion_question(question):
                typical = self._typical(question)
                if typical is not None:
                    item["typical"] = typical
                else:
                    item["typical_missing"] = True
            questions.append(item)
        click_count = count_clicks([question for question, _state in rows], answers)
        self._store_click_count(click_count)
        pending_count = sum(1 for item in questions if item["state"] == "open" or item["stale"] is True
                            or item["state"] == "answered" and item["editable"] is True)
        pending_count += len({item["question_id"] for item in clear_matches})
        with self.journal._connect() as db:
            run = db.execute("SELECT run_id FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
            claims = tuple(row[0] for row in db.execute(
                "SELECT c.payload FROM claims c JOIN units u ON u.unit_id=c.unit_id "
                "WHERE u.run_id=? AND c.claim_id NOT IN (?,?,?) ORDER BY c.claim_id",
                (run[0], _COPY_DECISION_ID, _PRIVATE_AUDIT_ID, _CLICK_COUNT_ID))) if run is not None else ()
        return {"questions": questions, "click_count": click_count, "pending_count": pending_count,
                "clear_matches": clear_matches,
                "claims": claims, "checks": (), "private_columns": self._private_columns(principal),
                "copy_consistency": self._copy_consistency()}

    def _store_click_count(self, click_count: int) -> None:
        with self.journal._connect() as db:
            unit = db.execute("SELECT unit_id FROM units ORDER BY rowid DESC LIMIT 1").fetchone()
            if unit is None:
                return
            db.execute("INSERT OR REPLACE INTO claims(claim_id,unit_id,payload) VALUES (?,?,?)",
                       (_CLICK_COUNT_ID, unit[0], json.dumps({"count": click_count})))

    def _evidence_private(self, content_id: str) -> bool:
        found = next((column for package in self.packages if package.payload_kind == "TABLE"
                      for column in package.payload.columns if column.resource.id == content_id), None)
        return found is None or found.privacy != "public"

    def _is_stale(self, question: Question) -> bool:
        for evidence in question.evidence:
            matching = next((package for package in self.packages if package.payload_kind == "TABLE"
                             and any(column.resource.id == evidence.content_id for column in package.payload.columns)), None)
            if matching is not None:
                if evidence.content_hash != matching.package_hash:
                    return True
                continue
            matching_text = next((package for package in self.packages if package.payload_kind == "TEXT"
                                  and any(span.id == evidence.content_id for span in package.payload.spans)), None)
            if matching_text is not None:
                if evidence.content_hash != matching_text.content_fingerprint:
                    return True
                continue
            related = [package for package in self.packages if package.resource_id in question.subject_ids]
            for package in related:
                if package.payload_kind == "TABLE" or package.payload_kind == "TEXT":
                    return True
            if self.packages and related:
                return True
        return False

    def answer(self, principal: str, question_id: str, proposal_hash: str, choice_id: str, verbatim: str,
               plausibility_confirmed: bool) -> str:
        found = next(((question, state) for question, state in self._question_rows() if question.id == question_id), None)
        if found is None or found[0].proposal_hash != proposal_hash:
            return "stale"
        question, _state = found
        if self._is_stale(question):
            return "stale"
        if self._clear_match_question(question):
            return "invalid"
        if choice_id not in {choice.id for choice in question.choices} or not isinstance(verbatim, str):
            return "invalid"
        if choice_id == "other" and not verbatim.strip():
            return "invalid"
        if choice_id != "other" and verbatim.strip():
            return "invalid"
        if self._conversion_question(question):
            typical = self._typical(question)
            if typical is None or (typical["far"] or typical["not_comparable"]) and not plausibility_confirmed:
                return "invalid"
        with self.journal._connect() as db:
            existing = db.execute("SELECT choice_id,verbatim FROM answers WHERE question_id=? AND suspended=0 "
                                  "ORDER BY rowid DESC LIMIT 1", (question_id,)).fetchone()
        if existing is not None and (existing[0], existing[1]) != (choice_id, verbatim):
            with self.journal._connect() as db:
                db.execute("UPDATE answers SET suspended=1 WHERE question_id=? AND suspended=0", (question_id,))
                db.execute("UPDATE questions SET state='open' WHERE question_id=?", (question_id,))
        try:
            self.journal.submit_answer(question_id, proposal_hash, principal, verbatim, choice_id)
        except ValueError as exc:
            return "stale" if str(exc) in {"stale_or_unknown_question"} else "invalid"
        return "saved"

    def confirm_clear_matches(self, principal: str, question_id: str, selected_target_ids: Sequence[str]) -> str:
        rows = dict((question.id, (question, state)) for question, state in self._question_rows())
        found = rows.get(question_id)
        if found is None or not self._clear_match_question(found[0]):
            return "invalid"
        question, state = found
        if state != "open" or self._is_stale(question):
            return "stale"
        yes = next((choice for choice in question.choices if choice.id == "yes"), None)
        no = next((choice for choice in question.choices if choice.id == "no"), None)
        permitted = set(yes.effect.target_ids) if yes is not None else set()
        if no is None or len(set(selected_target_ids)) != len(selected_target_ids) or not set(selected_target_ids) <= permitted:
            return "invalid"
        choice_id = "yes" if selected_target_ids else no.id
        verbatim = json.dumps({"selected_subject_ids": list(selected_target_ids)}, ensure_ascii=False) if selected_target_ids else ""
        try:
            self.journal.submit_answer(question.id, question.proposal_hash, principal, verbatim, choice_id)
        except ValueError:
            return "stale"
        return "saved"

    def set_private_open(self, principal: str, column_id: str, opened: bool) -> str:
        if self.knowledge is None:
            return "invalid"
        from autorag.engine import column_model, generated_measures as gm
        found = column_model.found(self.knowledge.source_id).get(column_id)
        current = next((item for item in self._private_columns(principal) if item["id"] == column_id), None)
        if current is None or current["open"] == opened:
            return "stale"
        try:
            if opened:
                if found is not None and found.get("state") == column_model.CLOSED:
                    from autorag.ui import understood_pages
                    result = understood_pages.look_at(self.knowledge, principal, str(found.get("table", "")),
                                                      column_model.CLOSED, "open")
                else:
                    result = self.knowledge.choose(column_id, gm.USE, by=principal, name="", words=(), time_column="")
                if result != "saved":
                    return "invalid"
                audit = self._read_private_audit()
                audit[column_id] = {"who": principal, "when": dt.datetime.now(dt.timezone.utc).isoformat()}
                self._store_private_audit(audit)
            else:
                self.knowledge.close_column(column_id)
        except (ValueError, PermissionError):
            return "invalid"
        return "saved"

    def _store_private_audit(self, audit: dict[str, dict[str, str]]) -> None:
        with self.journal._connect() as db:
            unit = db.execute("SELECT unit_id FROM units ORDER BY rowid DESC LIMIT 1").fetchone()
            if unit is None:
                return
            db.execute("INSERT OR REPLACE INTO claims(claim_id,unit_id,payload) VALUES (?,?,?)",
                       (_PRIVATE_AUDIT_ID, unit[0], json.dumps(audit, ensure_ascii=False)))

    def _copy_consistency(self) -> dict[str, Any] | None:
        with self.journal._connect() as db:
            row = db.execute("SELECT payload FROM claims WHERE claim_id=?", (_COPY_DECISION_ID,)).fetchone()
        record = json.loads(row[0]) if row is not None else {}
        note = record.get("basis") if isinstance(record, dict) else None
        if not note and self.copy_note_reader is not None:
            note = self.copy_note_reader()
        unstable = note == NOT_ONE_MOMENT
        if note == NOT_ONE_MOMENT:
            note = "BUILD-REVIEW-COPY-INCONSISTENT-NOTE"
        return {"unstable": unstable, "note": str(note or "")} if unstable or note else None

    def retry_copy(self, principal: str) -> str:
        if self.copy_runner is None:
            return "invalid"
        return "saved" if self._store_copy_decision(self.copy_runner(accept_unaligned=False)) else "invalid"

    def accept_inconsistent_copy(self, principal: str) -> str:
        if self.copy_runner is None:
            return "invalid"
        with self.journal._connect() as db:
            unit = db.execute("SELECT unit_id,state,input_hash,output_hash FROM units ORDER BY rowid DESC LIMIT 1").fetchone()
        if unit is None:
            return "invalid"
        result = self.copy_runner(accept_unaligned=True)
        return "saved" if self._store_copy_decision(result, unit_id=unit[0]) else "invalid"

    def _store_copy_decision(self, result: Any, unit_id: str | None = None) -> bool:
        if unit_id is None:
            with self.journal._connect() as db:
                unit = db.execute("SELECT unit_id FROM units ORDER BY rowid DESC LIMIT 1").fetchone()
            if unit is None:
                return False
            unit_id = unit[0]
        basis = str(getattr(result, "consistency_basis", ""))
        with self.journal._connect() as db:
            db.execute("INSERT OR REPLACE INTO claims(claim_id,unit_id,payload) VALUES (?,?,?)",
                       (_COPY_DECISION_ID, unit_id, json.dumps({"basis": basis})))
        return True
