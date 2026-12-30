"""Cards of an approved topic: the table, its columns, the group, code meanings, links and passages of documents.

Only what the admin approved is said as fact. An open point says "unknown" and why. Every card names where it comes from and
who may read it. A column that is private never gets a card: it is not in the approved map's table at all."""
from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from typing import Any

from autorag.engine.execution_map import ApprovedMap, Readiness

UNKNOWN = "unknown"
_WORD = re.compile(r"[^\W_]+")


def make_cards(approved: ApprovedMap, ready: Readiness, statements: Sequence[Any] = ()) -> list[dict[str, Any]]:
    """`statements`: passages of documents the Build read (`build_read.Statement`); only the checked ones go in."""
    group = approved.map.group
    rights = {"roles": list(group.rights.allowed_roles), "deny": list(group.rights.deny_roles),
              "admin_only": group.rights.admin_only}
    sources = sorted({member.table_id for member in group.members if member.state == "approved"})
    cards: list[dict[str, Any]] = []

    def card(kind: str, name: str, text: str, where: Sequence[str], **more: Any) -> None:
        cards.append({"kind": kind, "name": name, "text": text, "source": list(where), "rights": rights, **more})

    table = approved.table_name or str(group.name)
    open_points = sorted({block.reason for block in ready.blocks})
    card("table", table, group.grain.description if group.grain.state == "approved" else UNKNOWN, sources,
         open=open_points)
    card("group", str(group.name), f"{len(sources)} tables", sources)
    for column in group.columns:
        if column.id in approved.private:
            continue
        mapped = [m for m in group.mappings if m.canonical_column_id == column.id and m.decision.state == "approved"]
        approved_column = column.decision.state == "approved"
        card("column", str(column.name), (column.meaning or UNKNOWN) if approved_column else UNKNOWN,
             sorted({m.source_column_id for m in mapped}), unit=(column.unit if approved_column else UNKNOWN),
             names=list(column.aliases),
             open=sorted({b.reason for b in ready.blocks if b.column_id == column.id}))
        meanings: dict[str, str] = {}
        for mapping in mapped:
            for pair in mapping.codes:
                meanings.setdefault(pair.target.lexical, pair.meaning)
        for value, meaning in sorted(meanings.items()):
            card("code", f"{column.name}: {value}", meaning or UNKNOWN, sorted({m.source_column_id for m in mapped if m.codes}))
    for rule in approved.lookups:
        if rule.decision.state != "approved":
            continue
        card("link", ", ".join(c.name for c in rule.columns), f"taken over the link of {', '.join(rule.vias)}",
             sorted(t.table_id for t in rule.targets))
    for statement in statements:
        if getattr(statement, "validation", "") == "supported":
            card("text", statement.kind, statement.text, [statement.document_id], period=statement.period or UNKNOWN)
    return cards


def search(cards: Sequence[dict[str, Any]], words: str, roles: Collection[str], *, admin: bool = False) -> list[dict[str, Any]]:
    """The cards a person with these roles may see that share a word, the most shared words first."""
    asked = {w.casefold() for w in _WORD.findall(words)}
    found = []
    for place, card in enumerate(cards):
        rights = card["rights"]
        if not admin and (rights["admin_only"] or set(rights["deny"]) & set(roles) or not set(rights["roles"]) & set(roles)):
            continue
        said = {w.casefold() for part in (card["name"], card["text"], *card.get("names", ())) for w in _WORD.findall(str(part))}
        if asked & said:
            found.append((-len(asked & said), place, card))
    return [card for _n, _p, card in sorted(found, key=lambda item: item[:2])]
