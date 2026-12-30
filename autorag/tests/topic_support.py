"""TEST helpers for the one table: copy SQLite databases into one file and write an approved map by hand.

Everything a map says here is the test's "admin": nothing of it is inside the app.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from autorag.engine.build_contract import (CoverageRule, DeliveryPolicy, ExecutionMap, NumericEncoding, PeriodBinding)
from autorag.engine.canonical_copy import CopyTable, Counts
from autorag.engine.copy_writer import CopyBuilder, CopyColumn
from autorag.engine.execution_map import ApprovedMap, LookupColumn, LookupRule, LookupTarget
from autorag.engine.source_package import (Coverage, Decision, Dependency, Evidence, Grain, Locator, Presence, Rights,
                                           Scalar, TypeSpec, Version)
from autorag.engine.topic_group import CanonicalColumn, CodePair, CorrectionRule, GroupCard, IdentityRule, Mapping, Member

HASH = "a" * 64
WHEN = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)


def utc(day: dt.date) -> dt.datetime:
    return dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc)


def decision(state: str = "approved") -> Decision:
    approved = state == "approved"
    return Decision(id="d", state=state, actor_id="admin" if approved else None, decided_at=WHEN if approved else None,
                    answer_verbatim="yes" if approved else None, proposal_hash=HASH, evidence=(evidence(),),
                    dependencies=(Dependency(kind="decision", id="d", revision=HASH),))


def evidence() -> Evidence:
    return Evidence(content_id="hand", content_hash=HASH, quote=None, locator=Locator(
        uri="test", page=None, sheet=None, region=None, row=None, column=None, start=None, end=None, selector=None))


def type_of(kind: str) -> TypeSpec:
    return TypeSpec(kind=kind, native_name=kind, precision=None, scale=None, max_length=None, timezone=None, collation=None)


def codes(pairs: dict, kind: str) -> tuple:
    return tuple(CodePair(source=Scalar(type=type_of("text"), lexical=a), target=Scalar(type=type_of("text"), lexical=b),
                          meaning=b) for a, b in pairs.items())


def template(table_id: str, columns) -> CopyTable:
    return CopyTable(table_id=table_id, schema_hash=HASH,
                     source_column_ids=tuple(c.id for c in columns if not c.private and not c.reason),
                     canonical_column_ids=(), group_id=None, map_hash=None,
                     counts=Counts(source=0, accepted=0, superseded=0, rejected=0, excluded=0), rows_hash=HASH,
                     coverage=Coverage(inventory_complete=True, inventory_hash=HASH, units=(), copy_complete=False,
                                       schema_complete=True, profiles_complete=False, reasons=()),
                     rights=Rights(policy_id="policy", revision=HASH, resource_ids=(table_id,), row_scope_id="rows",
                                   allowed_roles=("analyst",), deny_roles=(), admin_only=False), data_time_id="time")


_KINDS = {"INTEGER": "int", "REAL": "float64", "DATE": "date", "TEXT": "text"}


def copy_sqlite(databases: dict[str, Path], target: Path, *, private: frozenset = frozenset(),
                decimals: dict[str, tuple[int, int]] | None = None, skip: frozenset = frozenset(),
                ids: dict | None = None) -> dict:
    """All tables of all database files into one copy. Table id "database.table", column id "table id.column".
    `decimals`: column -> (precision, scale), stored as text in the source. Returns (database, table) -> (id, columns).
    `ids`: the ids to use instead, in the same shape (those the app's packages carry)."""
    done: dict = {}
    decimals = decimals or {}
    with CopyBuilder(target, batch_size=512, largest_copy_bytes=10_000_000_000, max_sqlite_columns=2000) as copy:
        for database, path in databases.items():
            with closing(sqlite3.connect(path)) as source:
                for table, in source.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
                    if f"{database}.{table}" in skip:
                        continue
                    table_id, given = ids[(database, table)] if ids else (f"{database}.{table}", {})
                    columns = []
                    for _n, name, declared, *_rest in source.execute(f'PRAGMA table_info("{table}")'):
                        kind = "decimal" if name in decimals else _KINDS[declared]
                        precision, scale = decimals.get(name, (None, None))
                        columns.append(CopyColumn(given.get(name, f"{table_id}.{name}"), name, kind, precision, scale,
                                                  private=name in private))
                    writer = copy.table(table_id, columns=columns, copy_table_template=template(table_id, columns),
                                        name=table_id)
                    kept = [c for c in columns if not c.private]
                    quoted = ",".join(f'"{c.name}"' for c in kept)
                    cursor = source.execute(f'SELECT {quoted} FROM "{table}"')
                    while batch := cursor.fetchmany(512):
                        writer.add([[Decimal(v) if c.kind == "decimal" and v is not None else v
                                     for c, v in zip(kept, row)] for row in batch])
                    writer.close()
                    done[(database, table)] = (table_id, {c.name: c.id for c in kept})
        copy.finish()
    return done


class Hand:
    """The admin's answers, written by hand."""

    def __init__(self, found: dict):
        self.found = found
        self.members: list = []
        self.columns: list = []
        self.mappings: list = []
        self.presence: dict = {}
        self.coverage: list = []
        self.encodings: list = []

    def column(self, key: str, kind: str, *, meaning: str = "", unit: str | None = None, scale: int | None = None,
               as_text: bool = False) -> None:
        self.columns.append(CanonicalColumn(id=key, name=key, type=type_of(kind), meaning=meaning or key, unit=unit,
                                            aliases=(), decision=decision()))
        if scale is not None:
            self.encodings.append(NumericEncoding(canonical_column_id=key, encoding="decimal_text" if as_text else
                                                  "int64_scaled", decimal_scale=scale, exact_cast_policy="exact_only",
                                                  aggregate_implementation="exact"))

    def member(self, database: str, table: str, first: dt.date, after: dt.date, parts: dict, *, recorded: dt.date | None = None,
               state: str = "approved") -> str:
        """`parts`: canonical column -> (source column, scale, {code: meaning} or None). A column not named is absent."""
        table_id, ids = self.found.get((database, table), (f"{database}.{table}", {}))
        self.members.append(Member(table_id=table_id, source_id=database, schema_hash=HASH, content_hash=HASH,
                                   period_start=utc(first), period_end=utc(after), period_meaning="data of the period",
                                   state=state, decision=decision("approved")))
        for column in self.columns:
            part = parts.get(column.id)
            where = "excluded" if state == "excluded" else ("present" if part else "absent")
            source_id = ids.get(part[0], f"{table_id}.{part[0]}") if part else None
            self.presence[(table_id, column.id)] = Presence(table_id=table_id, canonical_column_id=column.id,
                                                            source_column_id=source_id, state=where, decision_id="d")
            if not part or state == "excluded":
                continue
            source, scale, pairs = part
            exact = scale != "1" or pairs is not None or column.type.kind != "text"
            self.mappings.append(Mapping(
                id=f"{table_id}:{column.id}", table_id=table_id, source_column_id=source_id, canonical_column_id=column.id,
                effective_from=None, effective_to=None, cast="exact" if exact else "identity", scale=scale, offset="0",
                codes=codes(pairs, column.type.kind) if pairs else (), unknown_code="block", decision=decision()))
            end = recorded or after
            self.coverage.append(CoverageRule(member_id=table_id, column_id=column.id, interval_start=utc(first),
                                              interval_end=utc(end), state="partial" if recorded else "complete",
                                              reason="declared by the source", evidence=(), decision_id="d"))
        return table_id

    def approved(self, *, name: str, date: str, identity: tuple, namespace: str, compared: tuple, marker: tuple = (),
                 repeat: str = "collapse_equal_same_identity", nulls: str = "distinct", lookups: tuple = (),
                 confirmed_far: frozenset = frozenset()) -> ApprovedMap:
        ids = tuple(c.id for c in self.columns)
        group = GroupCard(
            format=Version(major=1, minor=0), id=f"group-{name}", revision=1, name=name, members=tuple(self.members),
            columns=tuple(self.columns), mappings=tuple(self.mappings),
            presence=tuple(self.presence[(m.table_id, c)] for m in self.members for c in ids),
            grain=Grain(state="approved", description="one row per event", row_kind="event", identity_columns=identity,
                        period_column_id=date, decision=decision()),
            identity=IdentityRule(canonical_key_ids=identity, namespace=namespace, decision=decision()),
            correction=CorrectionRule(mode="latest" if marker else "none", order_column_ids=marker, table_priority=(),
                                      direction="descending", ties="block", decision=decision()),
            links=(), rights=Rights(policy_id="p", revision=HASH, resource_ids=(), row_scope_id="rows",
                                    allowed_roles=("analyst",), deny_roles=(), admin_only=False),
            dependencies=(), decision=decision(), content_hash=HASH)
        parts = dict(
            version=Version(major=1, minor=0), group=group,
            period_binding=PeriodBinding(period_role="event", canonical_date_column_id=date, timezone="UTC",
                                         mapping_time_column_id=None, decision_id="d"),
            delivery_policy=DeliveryPolicy(identity_rule_id="d", comparison_column_ids=compared, technical_column_ids=marker,
                                           repeat_action=repeat, precedence_keys=marker, missing_marker_policy="distinct",
                                           null_marker_policy=nulls, tie_action="block", decision_ids=("d",)),
            numeric_encodings=tuple(self.encodings), coverage_rules=tuple(self.coverage), relationship_rules=())
        stamp = hashlib.sha256(repr(parts).encode("utf-8")).hexdigest()
        return ApprovedMap(map=ExecutionMap(**parts, hash=stamp), lookups=lookups, table_name=name, confirmed_far=confirmed_far)


def lookup(found: dict, via: str, column: str, table: str, key: str, value: str, databases) -> LookupRule:
    targets = tuple(LookupTarget(database, found[(database, table)][0], found[(database, table)][1][key],
                                 (found[(database, table)][1][value],)) for database in databases if (database, table) in found)
    return LookupRule(via, (LookupColumn(column, column, "text", column),), targets, decision())
