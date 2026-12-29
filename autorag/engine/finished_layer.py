"""What the data page says about the published joined table: produced from the approved map and the readiness check.

Only names, units, conversions, code meanings, periods and who confirmed them; no value of any row. A private column is
named and nothing more. Saved at Publish beside the admin's settings file, read by the data page.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from autorag.engine import build_links
from autorag.engine.execution_map import ALL, ApprovedMap, Readiness, merge
from autorag.tools.config_loader import shared_proof_config

_G1 = Path(__file__).resolve().parents[1] / "config" / "g1_config.yaml"
_DAY = dt.timedelta(days=1)


def _span(start: dt.date | None, after: dt.date | None) -> list[str]:
    """[first day, last day]; empty = every period."""
    return [] if start is None else [start.isoformat(), (after - _DAY).isoformat()]


def _by(decision: Any) -> tuple[str, str]:
    """Who confirmed and when; empty when nobody did."""
    if decision.state != "approved" or not decision.actor_id or not decision.decided_at:
        return "", ""
    return str(decision.actor_id), decision.decided_at.date().isoformat()


def _open(ready: Readiness, column_id: str) -> list[dict[str, Any]]:
    """What blocks this column, one line per reason with the whole stretch it holds for."""
    found: dict[str, list[Any]] = {}
    for block in ready.blocks:
        if block.column_id != column_id:
            continue
        held = found.setdefault(block.reason, [block.start, block.end])
        if block.start is None or held[0] is None:
            held[0] = held[1] = None
        else:
            held[0], held[1] = min(held[0], block.start), max(held[1], block.end)
    return [{"reason": reason, "span": _span(*held)} for reason, held in found.items()]


def facts(approved: ApprovedMap, ready: Readiness, packages: Sequence[Any] = ()) -> dict[str, Any]:
    """`packages`: what the Build read, for the names the columns have in the sources."""
    group = approved.map.group
    tables = {p.resource_id: p.payload for p in packages if p.payload_kind == "TABLE"}
    source_names = {c.resource.id: str(c.resource.name) for payload in tables.values() for c in payload.columns}
    # held as codes: named in the private list only, never among the columns
    closed = {c.resource.id for payload in tables.values() for c in payload.columns if c.privacy == "private"}
    members = sorted((m for m in group.members if m.state != "excluded"),
                     key=lambda m: (m.period_start is None, m.period_start or dt.datetime.min.replace(tzinfo=dt.timezone.utc),
                                    m.table_id))

    def month(member: Any) -> list[str]:
        if member.period_start is None:
            return []
        return _span(member.period_start.date(), member.period_end.date())

    def usable(column_id: str) -> list[list[str]]:
        return [_span(start, after) for start, after in merge(ready.usable(column_id))]

    columns = []
    for column in group.columns:
        if any(m.canonical_column_id == column.id and m.source_column_id in closed for m in group.mappings):
            continue
        months = []
        for member in members:
            found = [m for m in group.mappings if (m.table_id, m.canonical_column_id) == (member.table_id, column.id)]
            for mapping in found or [None]:
                by, at = _by(mapping.decision) if mapping else ("", "")
                months.append({
                    "span": month(member), "there": mapping is not None,
                    "source": source_names.get(mapping.source_column_id, str(column.name)) if mapping else "",
                    "factor": mapping.scale if mapping else "1",
                    "codes": [[p.source.lexical, p.meaning] for p in mapping.codes] if mapping else [],
                    "by": by, "at": at})
        confirmed = column.decision.state == "approved"
        columns.append({"name": str(column.name), "unit": (column.unit or "") if confirmed else "",
                        "meaning": (column.meaning or "") if confirmed and column.meaning != str(column.name) else "",
                        "usable": usable(column.id), "months": months, "open": _open(ready, column.id)})
    for rule in approved.lookups:
        targets = {t.source_id: t for t in rule.targets}
        by, at = _by(rule.decision)
        for place, column in enumerate(rule.columns):
            if any(t.value_column_ids[place] in closed for t in rule.targets):
                continue
            months = []
            for member in members:
                target = targets.get(member.source_id)
                source = source_names.get(target.value_column_ids[place], str(column.name)) if target else ""
                months.append({"span": month(member), "there": target is not None, "source": source, "factor": "1",
                               "codes": [], "by": by if target else "", "at": at if target else ""})
            columns.append({"name": str(column.name), "unit": "", "meaning": column.meaning if by else "",
                            "usable": usable(column.id), "months": months, "open": _open(ready, column.id)})
    for rule in approved.amounts:
        by, at = _by(rule.decision)
        parts = [next(str(c.name) for c in group.columns if c.id == i) for i in rule.inputs]
        columns.append({"name": rule.name, "unit": "", "meaning": " x ".join(parts) if by else "",
                        "usable": usable(rule.id), "open": _open(ready, rule.id),
                        "months": [{"span": month(member), "there": True, "source": " x ".join(parts), "factor": "1",
                                    "codes": [], "by": by, "at": at} for member in members]})
    private = dict.fromkeys(str(c.resource.name) for member in members if member.table_id in tables
                            for c in tables[member.table_id].columns if c.privacy == "private")
    return {"title": approved.table_name or str(group.name), "period": usable(ready.date_column_id),
            "columns": columns, "blocks": _open(ready, ALL), "private": list(private),
            "many_to_many": [[table, list(lists)] for table, lists in build_links.bridges(tuple(packages))]}


def _file(settings_file: Path | str) -> Path:
    return Path(str(settings_file) + str(shared_proof_config(_G1)["paths"]["finished_layer_suffix"]))


def save(settings_file: Path | str, found: dict[str, Any]) -> None:
    path = _file(settings_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".new")
    temporary.write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def load(settings_file: Path | str) -> dict[str, Any] | None:
    try:
        found = json.loads(_file(settings_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) and isinstance(found.get("columns"), list) else None
