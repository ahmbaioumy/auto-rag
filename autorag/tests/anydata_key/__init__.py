"""KEY, NOT FOR BUILDERS. Question helper for the any-data answer keys."""

from __future__ import annotations

from typing import Any


def q(qid: str, text: str, base: str, select: str, ref: str, *, tables: tuple[str, ...] = (), group: str | None = None,
      where: str | None = None, meas: tuple[tuple[str, str], ...] = (), links: tuple[tuple[str, str, str, str], ...] = ()) -> dict[str, Any]:
    """base/tables/links/meas use ORIGINAL names. select/group/where use <Table.Column> tokens. ref is hand-written SQL."""
    return {"id": qid, "text": text, "base": base, "tables": tuple(tables), "select": select, "group": group, "where": where,
            "meas": tuple(meas), "links": tuple(links), "ref": ref}
