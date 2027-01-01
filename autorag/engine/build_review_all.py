"""All open Build questions as the rows of one page (figures2): each with its suggestion, saved by one button.

Glue over BuildReviewService (its questions, `confirm_list` and `save_rows`); it changes nothing by itself. A suggestion
counts only when the admin presses Save. What is not sure stands on top and is marked; what the data or documents state
stands last. A scanned page, a question with a field to type in and one that is not near the others keep their own page."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from autorag.engine import admin_review as ar
from autorag.engine.plausibility import NEAR

_ASKED = ("open", "waiting")  # a waiting question is shown too, so one press can answer it after what it depends on
_NOT_SURE_KINDS = ("conflict", "membership")


def rows(service: Any, words: Callable[..., str]) -> dict[str, Any] | None:
    """The page data of `build_review_view.rows_page`, or None where there is nothing to put together (fewer than two)."""
    data = service.overview()
    if data["screen"] != "question":
        return None
    _journal, questions, states, _answers = service._load()  # noqa: SLF001
    hashes, holding = service._hashes(), service.journal().answer_records()  # noqa: SLF001
    found: list[tuple[int, int, ar.ReviewRow]] = []
    asked: set[str] = set()  # on this page; what waits is shown only where this page can answer all it waits for
    for at, question in enumerate(questions):
        if states[question.id] not in _ASKED or question.kind == "scan" or any(
                states[d.id] != "answered" and d.id not in asked for d in question.dependencies):
            continue
        row = _row(service, words, at, questions, states, hashes, holding)
        if row is not None:
            found.append((*row[0], row[1]))
            asked.add(question.id)
    if len(found) < 2:
        return None
    return {**data, "kind": "all", "rows": [row for _rank, _at, row in sorted(found, key=lambda f: f[:2])]}


def _row(service: Any, words: Callable[..., str], at: int, questions: list, states: Mapping[str, str], hashes: set,
         holding: Mapping[str, Any]) -> tuple[tuple[int, int], ar.ReviewRow] | None:
    question = questions[at]
    item = service._question(at, questions, states)  # noqa: SLF001
    plain = [(c["id"], c["label"]) for c in item["choices"]]
    unit = any(c.effect.kind == "set_unit" for c in question.choices)
    near = (item.get("conversion") or {}).get("result") == NEAR
    entries = item.get("entries")
    if item["stale"] or not plain or not entries and (item.get("other") or {}).get("unknown") or unit and not near:
        return None
    if unit:
        plain = [(cid, label) for cid, label in plain if cid == "yes"]
    proposal = "yes" if any(cid == "yes" for cid, _label in plain) else plain[0][0]
    stated = question.kind == "codes" and proposal == "right" and bool(question.evidence)
    unsure = not stated and (question.kind in _NOT_SURE_KINDS or proposal != "yes"
                             or not (question.evidence or item["lines"]))
    shown = "; ".join("{}: {}".format(c["name"], ", ".join(c["values"][:3]))
                      for c in item.get("columns") or [] if not c["private"] and c.get("values"))
    said = " ".join(item["lines"]) or shown
    if entries:
        said = words("BUILD-REVIEW-ALL-LIST", names=", ".join(e["name"] for e in entries))
    mark = words("BUILD-REVIEW-ALL-UNSURE") if unsure else words("BUILD-REVIEW-ALL-STATED") if stated else ""
    after = words("BUILD-REVIEW-ALL-AFTER") if states[question.id] == "waiting" else ""
    consequences = {c.id: c.consequence for c in question.choices}
    row = ar.ReviewRow(
        item_id=question.id, name=item["title"], value=dict(plain)[proposal], effect=consequences.get(proposal, ""),
        evidence=" ".join(filter(None, (mark, after, said))), proposal=proposal,
        choices=tuple((cid, label) for cid, label in plain if cid != proposal), later=not entries,
        proposal_revision=question.proposal_hash[:16],
        former_answer_revision=holding.get(question.id, {}).get("id", ""),
        details=tuple("{}: {}".format(c.label, c.consequence) for c in question.choices
                      if c.id not in ("other", "dont_know")),
        link=("/admin/build-review?at={}".format(at), words("ADMIN-REVIEW-ALONE")))
    return (0 if unsure else 2 if stated else 1, at), row


def suggested(found: Mapping[str, Any]) -> dict[str, ar.ReviewDecision]:
    """Every row pre-marked with its suggestion. It is a mark on the page only: nothing is kept before Save."""
    return {row.item_id: ar.ReviewDecision("accepted", "", "hand", row.revision, row.value[:ar.SHOWN_KEPT])
            for row in found["rows"]}


def save(service: Any, principal: str, choices: Mapping[str, str]) -> str:
    """question id -> choice id, as the page sent them; what waits for another answer is saved after that one."""
    pending = dict(choices)
    while pending:
        _journal, questions, states, _answers = service._load()  # noqa: SLF001
        by_id = {q.id: q for q in questions}
        if not set(pending) <= set(by_id):
            return "stale"
        now = {ident: pending.pop(ident) for ident in list(pending) if states[ident] == "open"}
        if not now:
            break  # what is left is not asked after the answers just given
        plain = {}
        for ident, choice in now.items():
            entries = service._entries(by_id[ident])  # noqa: SLF001
            if not entries:
                plain[ident] = choice
                continue
            if choice not in ("yes", "no"):
                continue  # "not known yet" leaves a list open
            result = service.confirm_list(principal, ident, by_id[ident].proposal_hash,
                                          [e["key"] for e in entries] if choice == "yes" else [])
            if result != "saved":
                return result
        if plain:
            result = service.save_rows(principal, plain)
            if result != "saved":
                return result
    return "saved"
