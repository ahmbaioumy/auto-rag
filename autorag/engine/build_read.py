"""READ units: the AI says what columns, tables and passages mean; every statement is checked against this call."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

from autorag.engine.build_checks import CheckContext, ClaimProposal, check_claim
from autorag.engine.build_contract import (
    Claim, RowKindValue, StringListValue, StringValue, TableReply, TextReply, parse_reply, validate_work_items,
)
from autorag.engine.build_prompts import Instructions, schema
from autorag.engine.build_runner import Call, Model, Stats, run_unit
from autorag.engine.group_candidates import cryptic, not_english
from autorag.engine.package_render import Slice, table_slices, text_slices
from autorag.engine.source_package import Dependency, Envelope, Evidence

_STATEMENT_FIELD = {"definition": "meaning", "unit": "unit", "code": "code", "formula": "formula",
                    "coverage": "coverage", "exception": "meaning"}


@dataclass
class Work:
    """What every unit of one Build run needs."""
    run_id: str
    journal: Any
    model: Model
    instructions: Instructions
    settings: dict[str, Any]
    tokenizer: Callable[[str], Any]
    stats: Stats
    stopped: Callable[[], bool] = lambda: False

    def instruction(self, kind: str) -> str:
        text = self.instructions.system(kind)
        if len(self.tokenizer(text)) > int(self.settings["instruction_tokens"]):
            raise ValueError("instruction_too_long")
        return text

    def limits(self, output_key: str) -> dict[str, int]:
        return {"max_tokens": int(self.settings[output_key]), "timeout": int(self.settings["timeout_seconds"])}

    def unit(self, unit_id, kind, prompt_kind, handles, make, output_key="output_tokens", claims=lambda replies: ()):
        return run_unit(self.journal, self.run_id, f"{self.run_id}:{unit_id}", kind, self.model,
                        self.instruction(prompt_kind), handles, make, self.limits(output_key),
                        int(self.settings["max_no_progress"]), self.stats, claims, self.stopped)


def open_items(text: str, handles: tuple[str, ...]) -> str:
    """The slice text for a continuation: the evidence stays, the list of items shrinks to the open ones."""
    head, marker, listing = text.partition("\nITEMS:\n")
    if not marker:
        return text + "\nAnswer only: " + ", ".join(handles)
    return head + marker + "\n".join(line for line in listing.split("\n") if line.split(" ", 1)[0] in handles)


def checked_evidence(assertion_evidence, subject_id: str, value: str | None, field: str, part: Slice):
    """Every citation against the evidence of exactly this call. -> (validation, ((record, quote), ...))"""
    cited, states = [], []
    for quote in assertion_evidence:
        record = part.evidence.get(quote.ref)
        if record is None:
            states.append("unsupported")
            continue
        context = CheckContext(frozenset(part.subjects.values()), {record.id: record}, {}, {})
        states.append(check_claim(ClaimProposal(subject_id, field, value, record.id, quote.quote), context).validation)
        cited.append((record, quote.quote))
    if value is None:
        return "unknown", tuple(cited)
    if not states or "unsupported" in states:
        return "unsupported", tuple(cited)
    return ("unknown" if "unknown" in states else "supported"), tuple(cited)


def _claim(claim_id: str, package: Envelope, subject_id: str, field: str, value, reason, validation, cited) -> Claim:
    typed = None
    if isinstance(value, tuple):
        typed = StringListValue(kind="string_list", value=value)
    elif value is not None and field == "row_kind":
        typed = RowKindValue(kind="row_kind", value=value)
    elif value is not None:
        typed = StringValue(kind="string", value=value)
    return Claim(id=claim_id, subject_ids=(subject_id,), field=field, value=typed,
                 evidence=tuple(Evidence(content_id=record.id, content_hash=record.artifact_hash,
                                         locator=package.original_locator, quote=quote) for record, quote in cited),
                 dependencies=(Dependency(kind="content", id=package.package_id, revision=package.package_hash),),
                 unknown_reason=None if typed is not None else (reason or "not stated"),
                 validation="pending" if validation == "unknown" else validation, check_ids=())


def _strict_first(check_all: Callable[[Any], bool]):
    """A false citation is sent back once; the second time the item is kept as unsupported."""
    seen = []

    def decide(reply):
        seen.append(1)
        if len(seen) == 1 and not check_all(reply):
            raise ValueError("citation_not_in_this_call")
    return decide


_CODE_CLAIM = re.compile(r"\s*\([^()]*(?<![\w])[A-Z0-9]{1,3}['\"]?\s*(?:=|:|\bfor\b|\bmeans\b)[^()]*\)")


def supported_text(value: str, comment: str | None) -> str:
    """A meaning may say what single codes stand for only when the source says it itself."""
    found = _CODE_CLAIM.search(value)
    if found is None or (comment and found[0].strip(" ()").casefold() in comment.casefold()):
        return value
    return _CODE_CLAIM.sub("", value).strip() or value


def not_a_unit(value: str, settings: dict[str, Any]) -> bool:
    """A type, a format or "none" is no unit."""
    text = value.strip().casefold()
    return any(text == word or text.startswith(word + " ") for word in (w.casefold() for w in settings["not_units"]))


VAGUE = "only a general word for a unit"
REPEATS = "only repeats the name"


def _plain_words(text: str) -> set[str]:
    words = re.findall(r"[^\W_]+", text.casefold())
    return {w[2:] if len(w) > 4 and w.startswith("\u0627\u0644") else w for w in words if w not in ("the", "of", "a", "an")}


def repeats_name(value: str, name: str) -> bool:
    """A reading that only says the name again explains nothing where the name itself is not understood (another
    language, or no word at all)."""
    return (not_english(name) or cryptic(name)) and _plain_words(value) <= _plain_words(name)


def vague_unit(value: str, source: str, settings: dict[str, Any]) -> bool:
    """A general word for a unit, or a currency that neither the name nor the comment says."""
    text = value.strip().casefold()
    if text in (w.casefold() for w in settings["vague_units"]):
        return True
    return text in (w.casefold() for w in settings["money_units"]) and text.rstrip("s") not in source.casefold()


def read_table(work: Work, package: Envelope, only: frozenset[str] | None = None,
               table_level: bool = True) -> list[Claim]:
    claims: list[Claim] = []
    comments = {column.resource.id: column.comment for column in package.payload.columns}
    lines = {column.resource.id: f"{column.resource.name} {column.comment or ''}" for column in package.payload.columns}
    names = {column.resource.id: column.resource.name for column in package.payload.columns}
    for part in table_slices(package, work.settings, work.tokenizer, only, table_level):
        expected = {item.handle: (item.subject, item.field) for item in part.items}
        handles = tuple(expected)
        columns = tuple(h for h in part.subjects if h.startswith("C"))

        def make_claims(replies, part=part, expected=expected):
            made = []
            for reply in replies:
                for item in reply.items:
                    value = item.assertion.value
                    if item.field == "identity" and value is not None:
                        value = tuple(part.subjects[h] for h in value)
                    subject = part.subjects[item.subject]
                    reason = item.assertion.unknown_reason
                    if item.field == "meaning" and value is not None:
                        value = supported_text(value, comments.get(subject))
                        if subject in names and repeats_name(value, names[subject]):
                            value, reason = None, REPEATS
                    if item.field == "unit" and value is not None and not_a_unit(value, work.settings):
                        value, reason = None, "not a unit"
                    if item.field == "unit" and value is not None and vague_unit(value, lines.get(subject, ""), work.settings):
                        value, reason = None, VAGUE
                    shown = value if value is None or isinstance(value, str) else "+".join(value)
                    state, cited = checked_evidence(item.assertion.evidence, subject, shown, item.field, part)
                    made.append(_claim(f"{work.run_id}:{package.package_id}:{part.handle}:{item.item}", package, subject,
                                       item.field, value, reason, state if value is not None else "unknown", cited))
            return made

        def good(reply, part=part):
            return all(checked_evidence(i.assertion.evidence, part.subjects[i.subject], str(i.assertion.value), i.field,
                                        part)[0] != "unsupported" for i in reply.items if i.assertion.value is not None)

        decide = _strict_first(good)

        def make(open_handles, part=part, expected=expected, columns=columns, decide=decide):
            call = {"slice": part.handle, "items": open_handles, "evidence": tuple(part.evidence), "detail": expected,
                    "columns": columns}

            def validate(text):
                reply = parse_reply(TableReply, text)
                validate_work_items(reply, part.handle, open_handles)
                for item in reply.items:
                    if (item.subject, item.field) != expected[item.item]:
                        raise ValueError("item_subject_or_field_changed")
                    if item.field == "identity" and item.assertion.value is not None and not set(item.assertion.value) <= set(columns):
                        raise ValueError("unknown_column_handle")
                decide(reply)
                return reply
            return Call(open_items(part.text, open_handles), schema("read_table", call), validate)

        def stored(replies):
            return [(c.id, c.model_dump_json()) for c in make_claims(replies)]

        data = work.unit(f"READ_TABLE:{package.package_id}:{part.handle}", "READ_TABLE", "read_table", handles, make,
                         claims=stored)
        if data is not None:  # from the stored output, so that a resumed run gives the same claims
            claims += make_claims([TableReply.model_validate_json(_dump(reply)) for reply in data])
    return claims


def _dump(value) -> str:
    import json
    return json.dumps(value, ensure_ascii=False)


@dataclass(frozen=True)
class Statement:
    id: str
    document_id: str
    kind: str
    text: str
    period: str | None
    validation: str
    passage: str = ""  # the whole passage it was quoted from


def read_text(work: Work, package: Envelope) -> tuple[list[Claim], list[Statement]]:
    claims: list[Claim] = []
    statements: list[Statement] = []
    for part in text_slices(package, work.settings, work.tokenizer):
        handles = tuple(item.handle for item in part.items)

        def make_both(replies, part=part):
            found_claims, found = [], []
            for reply in replies:
                for item in reply.items:
                    for number, statement in enumerate(item.statements, 1):
                        claim = statement.claim
                        value = claim.value if claim.value is None or isinstance(claim.value, str) else " ".join(claim.value)
                        field = _STATEMENT_FIELD[statement.kind]
                        state, cited = checked_evidence(claim.evidence, part.subjects["D1"], value, field, part)
                        claim_id = f"{work.run_id}:{package.package_id}:{part.pieces[item.item][0]}:{part.pieces[item.item][1]}:{number}"
                        found_claims.append(_claim(claim_id, package, part.subjects["D1"], field, value,
                                                   claim.unknown_reason, state, cited))
                        if value is not None:
                            period = statement.effective_period.value
                            found.append(Statement(claim_id, part.subjects["D1"], statement.kind, value,
                                                   period if isinstance(period, str) else None, state,
                                                   "\n".join(record.text for record, _quote in cited)))
            return found_claims, found

        def make(open_handles, part=part):
            call = {"slice": part.handle, "items": open_handles, "evidence": tuple(part.evidence)}

            def validate(text):
                reply = parse_reply(TextReply, text)
                validate_work_items(reply, part.handle, open_handles)
                return reply
            shown = part.text if len(open_handles) == len(part.items) else part.text + "\nAnswer only: " + ", ".join(open_handles)
            return Call(shown, schema("read_text", call), validate)

        def stored(replies):
            return [(c.id, c.model_dump_json()) for c in make_both(replies)[0]]

        data = work.unit(f"READ_TEXT:{package.package_id}:{part.handle}", "READ_TEXT", "read_text", handles, make,
                         "text_output_tokens", claims=stored)
        if data is not None:
            found_claims, found = make_both([TextReply.model_validate_json(_dump(reply)) for reply in data])
            claims += found_claims
            statements += found
    return claims, statements
