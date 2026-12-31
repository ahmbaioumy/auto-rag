"""MATERIALIZE: the approved map applied ONCE to the tables of the copy, written as ONE ordinary table.

Every cast, unit, code, identity and correction happens here, never while a user asks. The table has canonical columns with
real types, the source table and row of every line, and indexes. A value that cannot be converted goes into the exceptions
with its reason and blocks the numbers it touches. The result is written into a staging file, which replaces the copy once.
"""
from __future__ import annotations

import datetime as dt
import math
import json
import os
import re
import shutil
import sqlite3
import statistics
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from decimal import Context, Decimal, Inexact, InvalidOperation
from pathlib import Path

from autorag.engine import plausibility, private_codes
from autorag.engine.config import ConfigService
from autorag.engine.copy_writer import CopyWriteError, register_exact_sum
from autorag.engine.execution_map import (ALL, NUMERIC, ApprovedMap, Readiness, check_map, intersect, text,
                                          write_readiness)
from autorag.engine.knowledge_model import canonical_json

_CONTEXT = Context(prec=100)
_EXACT = Context(prec=100, traps=[Inexact, InvalidOperation])
_NUMBER = re.compile(r"\s*-?\d+(\.\d+)?\s*")
_INT_LIMIT = 2 ** 63
_TOO_FINE = re.compile(r"\.\d{6}\d*[1-9]")  # a time finer than a microsecond cannot be kept exactly
_EPOCH = dt.datetime(1970, 1, 1)
_ORDER_PLACES, _ORDER_OFFSET, _ORDER_WIDTH = 18, 10 ** 45, 46
_SQL_TYPE = {"bool": "INTEGER", "int": "INTEGER", "float64": "REAL", "date": "DATE", "binary": "BLOB"}


class ConversionError(ValueError):
    """One value that cannot be brought over exactly; the text is the reason code."""


@dataclass(frozen=True)
class RelationResult:
    table: str
    rows: int
    source_rows: int
    superseded: int
    rejected: int
    left_out: int
    readiness: Readiness
    findings: tuple[str, ...]
    plausibility: dict[str, "plausibility.Figures"] | None = None  # column id -> what the comparison of its tables found


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def scaled_column(column, encodings) -> tuple[str, int]:
    """(SQL type, decimal places) of a canonical column. Decimals: whole numbers with a scale up to 18 digits, else text."""
    kind = column.type.kind
    if kind != "decimal":
        return _SQL_TYPE.get(kind, "TEXT"), 0
    encoding = encodings.get(column.id)
    if encoding is None:
        return "TEXT", 0
    return ("INTEGER" if encoding.encoding == "int64_scaled" else "TEXT"), encoding.decimal_scale


def _number(value: object, storage: str, scale: int | None) -> Decimal:
    """The stored value of the copy as an exact number; a text must look like a number, nothing is guessed."""
    if storage == "scaled_integer":
        return Decimal(value).scaleb(-(scale or 0), _CONTEXT)
    if storage in ("int", "bool"):
        return Decimal(value)
    if storage == "float64":
        number = Decimal(repr(value))
        if not number.is_finite():
            raise ConversionError("not_finite")
        return number
    if not isinstance(value, str) or not _NUMBER.fullmatch(value):
        raise ConversionError("not_a_number")
    return Decimal(value.strip())


def _plain(value: object, storage: str, scale: int | None) -> str:
    """A stored value as the text a code list is written with."""
    if storage in ("scaled_integer", "decimal_text", "float64"):
        number = _number(value, storage, scale)
        return format(number.quantize(Decimal(1)) if number == number.to_integral_value() else number.normalize(_CONTEXT), "f")
    return str(value)


# a day written year first, with - / or . (nothing to guess: day and month cannot change places), and what may follow it
_YEAR_FIRST = re.compile(r"(\d{4})([-/.])(\d{1,2})\2(\d{1,2})(?:[ T](.*))?")


def day_of(text: str) -> dt.date:
    """The day a date or a date with a time of day stands for: the day as written, a time zone does not move it."""
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        found = _YEAR_FIRST.fullmatch(text.strip())
        if not found:
            raise
    if found[5]:  # what follows must be a time of day, or the text is no date at all
        dt.time.fromisoformat(found[5].strip().removesuffix("Z").replace(" +", "+").replace(" -", "-"))
    return dt.date(int(found[1]), int(found[3]), int(found[4]))


def _typed(value: object, kind: str, places: int, sql_type: str) -> object:
    """An exact number or text in the canonical type, or a refusal."""
    if kind in ("int", "bool"):
        number = value if isinstance(value, Decimal) else _number(value, "text", None)
        if number != number.to_integral_value():
            raise ConversionError("not_whole")
        if not -_INT_LIMIT <= int(number) < _INT_LIMIT:
            raise ConversionError("too_large")
        return int(number)
    if kind == "decimal":
        number = value if isinstance(value, Decimal) else _number(value, "text", None)
        shifted = number.scaleb(places, _CONTEXT)
        if shifted != shifted.to_integral_value():
            raise ConversionError("scale_loss")
        if sql_type == "INTEGER":
            if not -_INT_LIMIT <= int(shifted) < _INT_LIMIT:
                raise ConversionError("too_large")
            return int(shifted)
        return format(number.quantize(Decimal(1).scaleb(-places), context=_CONTEXT), "f")
    if kind == "float64":
        found = float(value)
        if not math.isfinite(found):
            raise ConversionError("not_finite")
        return found
    if kind == "date":
        try:
            return day_of(str(value)).isoformat()
        except ValueError as exc:
            raise ConversionError("not_a_date") from exc
    if not isinstance(value, str):
        raise ConversionError("not_text")
    return value


def converter(mapping, column, encodings, storage: str, scale: int | None) -> Callable[[object], object]:
    """The one conversion of a stored value into the canonical type: the copy and the live part use the same."""
    sql_type, places = scaled_column(column, encodings)
    kind = column.type.kind
    codes = {pair.source.lexical: pair.target.lexical for pair in mapping.codes}
    factor, offset = Decimal(mapping.scale), Decimal(mapping.offset)

    def convert(value: object) -> object:
        if value is None:
            return None
        if codes:
            found = codes.get(_plain(value, storage, scale))
            if found is None:
                raise ConversionError("unknown_code")
            return _typed(found, kind, places, sql_type)
        if kind in NUMERIC or kind == "bool":
            number = _number(value, storage, scale)
            try:
                number = _EXACT.add(_EXACT.multiply(number, factor), offset)
            except Inexact as exc:
                raise ConversionError("inexact") from exc
            return _typed(number, kind, places, sql_type)
        if factor != 1 or offset != 0:
            raise ConversionError("factor_on_text")
        if storage in ("int", "bool", "scaled_integer", "float64"):
            value = _plain(value, storage, scale)
        return _typed(value, kind, places, sql_type)

    return convert


def order_key(value: object, descending: bool) -> str:
    """One correction mark as a text that sorts like the mark itself: numbers and times exactly, to the microsecond."""
    try:
        if isinstance(value, str) and not _NUMBER.fullmatch(value):
            if _TOO_FINE.search(value):
                raise ConversionError("marker_unreadable")
            moment = dt.datetime.fromisoformat(value.strip())
            zone = "a" if moment.tzinfo else "n"
            if moment.tzinfo:
                moment = moment.astimezone(dt.timezone.utc).replace(tzinfo=None)
            number = Decimal((moment - _EPOCH) // dt.timedelta(microseconds=1))
        else:
            zone = ""
            number = Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
        whole = number.scaleb(_ORDER_PLACES, _CONTEXT)
        if not number.is_finite() or whole != whole.to_integral_value() or abs(whole) >= _ORDER_OFFSET:
            raise ConversionError("marker_unreadable")
    except (ValueError, TypeError, InvalidOperation) as exc:
        raise ConversionError("marker_unreadable") from exc
    shifted = _ORDER_OFFSET + int(whole) if descending else _ORDER_OFFSET - int(whole)
    return f"{zone}{shifted:0{_ORDER_WIDTH}d}"


def copy_layout(connection: sqlite3.Connection) -> dict[str, dict[str, tuple[str, str, str, int | None]]]:
    """table id -> source column id -> (physical table, physical column, storage kind, scale)."""
    out: dict[str, dict] = {table_id: {} for table_id, in connection.execute("SELECT table_id FROM copy_tables")}
    for table_id, physical, column_id, short, storage, scale in connection.execute(
            "SELECT table_id,physical_table,column_id,physical_column,storage_kind,scale FROM copy_layout"):
        if table_id in out:  # a table counts only when its row in copy_tables says it is complete
            out[table_id][column_id] = (physical, short, storage, scale)
    return out


def read_columns(connection: sqlite3.Connection, held: dict, column_ids: list[str]) -> Iterator[tuple]:
    """(row_ordinal, values...) of one copied table; a wide table is read over its parts by row."""
    places = [held[column_id] for column_id in column_ids]
    every = sorted({place[0] for place in held.values()})
    if not every:
        return iter(())
    tables = sorted({place[0] for place in places}) or every[:1]
    alias = {name: f"p{index}" for index, name in enumerate(tables)}
    shown = ",".join(["p0.row_ordinal", *(f"{alias[physical]}.{short}" for physical, short, _s, _d in places)])
    joins = "".join(f" JOIN {name} {alias[name]} USING(row_ordinal)" for name in tables[1:])
    return connection.execute(f"SELECT {shown} FROM {tables[0]} p0{joins} ORDER BY p0.row_ordinal")


class _Materializer:
    def __init__(self, connection: sqlite3.Connection, approved: ApprovedMap, service: ConfigService):
        self.db, self.approved, self.service = connection, approved, service
        self.map, self.group = approved.map, approved.map.group
        self.encodings = {item.canonical_column_id: item for item in self.map.numeric_encodings}
        self.columns = list(self.group.columns)
        self.place = {column.id: index for index, column in enumerate(self.columns)}
        self.layout = copy_layout(connection)
        self.ready = check_map(approved, {key: set(value) for key, value in self.layout.items()}, service)
        self.batch = int(service.engine_setting("topic_table", "batch_size"))
        self.findings: list[str] = []
        self.links: list[tuple[str, str, str, str, str]] = []  # (column, over, list, its key column, its value column)
        self.figures: dict[str, plausibility.Figures] = {}
        self.late: list[tuple[str, int]] = []  # rows dated before their table: kept only as a correction of an earlier row
        self.members = [m for m in self.group.members if m.state == "approved" and m.table_id in self.layout
                        and m.period_start is not None]
        # a canonical column that is private in any table is held as one-way codes in every table
        self.coded = {m.canonical_column_id for m in self.group.mappings
                      if self.layout.get(m.table_id, {}).get(m.source_column_id, ("", "", ""))[2] == private_codes.STORAGE}
        self._secret: bytes | None = None
        self.zones: set[str] = set()

    def secret(self) -> bytes:
        """The key that made the codes of this copy, and no other."""
        if self._secret is None:
            found = self.db.execute("SELECT fingerprint FROM copy_key").fetchone()
            key = private_codes.key()
            if key is None or found is None or private_codes.fingerprint(key) != found[0]:
                raise CopyWriteError("private_key_changed")
            self._secret = key
        return self._secret

    def setting(self, key: str):
        return self.service.engine_setting("topic_table", key)

    def block(self, column_id: str, span, code: str, **values: object) -> None:
        self.ready.block(column_id, span, code, text(self.service, code, **values))

    def span_of(self, member) -> tuple[dt.date, dt.date]:
        return member.period_start.date(), member.period_end.date()

    # ---- conversion ------------------------------------------------------------------------------------------------------

    def stage(self) -> None:
        columns = ",".join(f"v{i}" for i in range(len(self.columns)))
        self.db.execute(f"CREATE TEMP TABLE stage (table_id TEXT,row_ordinal INTEGER,source_id TEXT,key TEXT,sig TEXT,"
                        f"marker,state TEXT,winner TEXT,{columns})")
        self.db.execute("DELETE FROM copy_exceptions WHERE table_id IN (%s)" % ",".join("?" * len(self.group.members)),
                        [m.table_id for m in self.group.members])
        for number, member in enumerate(self.members):
            self.stage_member(number, member)

    def stage_member(self, number: int, member) -> None:
        span = self.span_of(member)
        first, after = span[0].isoformat(), span[1].isoformat()
        held = self.layout[member.table_id]
        wanted: list[str] = []
        plan: list[tuple[int, list]] = []
        for mapping_column in self.columns:
            found = [m for m in self.group.mappings if m.table_id == member.table_id
                     and m.canonical_column_id == mapping_column.id and m.source_column_id in held
                     and m.decision.state == "approved"]
            if not found:
                continue
            choices = []
            for mapping in found:
                if mapping.source_column_id not in wanted:
                    wanted.append(mapping.source_column_id)
                _physical, _short, storage, scale = held[mapping.source_column_id]
                choices.append((wanted.index(mapping.source_column_id) + 1,
                                mapping.effective_from and mapping.effective_from.date().isoformat(),
                                mapping.effective_to and mapping.effective_to.date().isoformat(),
                                self.value_of(mapping, mapping_column, storage, scale)))
            plan.append((self.place[mapping_column.id], choices))
        date_place = self.place.get(self.map.period_binding.canonical_date_column_id)
        time_id = self.map.period_binding.mapping_time_column_id
        time_place = self.place.get(time_id) if time_id else date_place
        plan.sort(key=lambda item: item[0] not in (date_place, time_place))  # the dates first: they select the mappings
        identity = [self.place[key] for key in self.group.identity.canonical_key_ids if key in self.place]
        compared = [self.place[key] for key in self.map.delivery_policy.comparison_column_ids if key in self.place]
        namespace = {"group": "", "source": member.source_id, "table": member.table_id}[self.group.identity.namespace]
        marker_places = [self.place[key] for key in self.group.correction.order_column_ids if key in self.place]
        insert = f"INSERT INTO stage VALUES ({','.join('?' * (8 + len(self.columns)))})"
        rows: list[list] = []
        exceptions: list[tuple] = []
        failed: dict[int, int] = {}
        outside = unordered = 0
        for row in read_columns(self.db, held, wanted):
            ordinal = row[0]
            values: list = [None] * len(self.columns)
            rejected = ""
            when = first
            for place, choices in plan:
                chosen = [c for c in choices if (c[1] is None or c[1] <= when) and (c[2] is None or when < c[2])]
                try:
                    if len(chosen) != 1:
                        raise ConversionError("no_mapping_for_date")
                    values[place] = chosen[0][3](row[chosen[0][0]])
                except (ConversionError, InvalidOperation, ValueError) as exc:
                    reason = str(exc) if isinstance(exc, ConversionError) else "not_convertible"
                    failed[place] = failed.get(place, 0) + 1
                    exceptions.append((member.table_id, ordinal, self.columns[place].id,
                                       "rejected" if place == date_place or place in identity else "error", reason, None, None))
                    if place == date_place or place in identity:
                        rejected = reason
                if place == time_place and values[place] is not None:
                    when = str(values[place])
            date = values[date_place] if date_place is not None else None
            if not rejected and date is None:
                rejected = "no_date"
                exceptions.append((member.table_id, ordinal, None, "rejected", rejected, None, None))
            elif not rejected and not date < after:
                rejected = "date_outside_table_period"
                outside += 1
                exceptions.append((member.table_id, ordinal, None, "rejected", rejected, None, None))
            if not rejected and date < first:
                self.late.append((member.table_id, ordinal))
            key = sig = None
            if identity and all(values[i] is not None for i in identity):
                key = canonical_json([namespace, *(values[i] for i in identity)])
                sig = canonical_json([values[i] for i in compared])
            elif not rejected and self.group.grain.row_kind not in ("snapshot", "cumulative"):  # a list of states has no row identity
                rejected = "no_identity"
                exceptions.append((member.table_id, ordinal, None, "rejected", rejected, None, None))
            try:
                marker = self.marker([values[i] for i in marker_places])
            except ConversionError as exc:
                marker, rejected = None, str(exc)
                unordered += 1
                exceptions.append((member.table_id, ordinal, None, "rejected", rejected, None, None))
            rows.append([member.table_id, ordinal, member.source_id, key, sig, marker,
                         "rejected" if rejected else "accepted", None, *values])
            if len(rows) >= self.batch:
                self.db.executemany(insert, rows)
                rows = []
        self.db.executemany(insert, rows)
        self.db.executemany("INSERT INTO copy_exceptions VALUES(?,?,?,?,?,?,?)", exceptions)
        for place, count in failed.items():
            column = self.columns[place]
            stops_all = place == date_place or place in identity
            self.block(ALL if stops_all else column.id, span, "values_not_converted", count=count, column=str(column.name),
                       start=first)
        if unordered:
            self.block(ALL, span, "marker_unreadable", count=unordered, start=first)
        if outside or any(e[4] in ("no_date", "no_identity") for e in exceptions):
            self.block(ALL, span, "rows_rejected", start=first)

    def value_of(self, mapping, column, storage: str, scale: int | None) -> Callable[[object], object]:
        if storage == private_codes.STORAGE:  # made at the copy
            return lambda value: value
        if column.id in self.coded:  # open in this table, private elsewhere: the same codes
            secret = self.secret()
            return lambda value: None if value is None else private_codes.code(secret, value)
        return converter(mapping, column, self.encodings, storage, scale)

    def marker(self, values: list) -> str | None:
        """The rank of a row's correction mark over all order columns. None = every one of them is empty."""
        if self.group.correction.mode != "latest" or all(value is None for value in values):
            return None
        descending = self.group.correction.direction == "descending"
        keys = ["" if value is None else order_key(value, descending) for value in values]
        self.zones |= {key[0] for key in keys if key[:1] in ("a", "n")}
        if len(self.zones) > 1:  # times with and without a zone cannot be put in order
            raise ConversionError("marker_unreadable")
        return "|".join(keys)

    # ---- identity, repeated deliveries, corrections ------------------------------------------------------------------------

    def resolve(self) -> None:
        db, correction, policy = self.db, self.group.correction, self.map.delivery_policy
        db.execute("CREATE INDEX temp.stage_key ON stage(key)")
        if correction.mode == "latest" and any(key not in self.place for key in correction.order_column_ids):
            self.block(ALL, None, "marker_missing_column")
        if correction.mode == "priority":
            order = {table_id: len(correction.table_priority) - i for i, table_id in enumerate(correction.table_priority)}
            db.executemany("UPDATE stage SET marker=? WHERE table_id=?", [(rank, table) for table, rank in order.items()])
        db.execute("CREATE TEMP TABLE twice AS SELECT key,MAX(marker) AS top,COUNT(*) AS n,COUNT(marker) AS marked FROM stage "
                   "WHERE state='accepted' AND key IS NOT NULL GROUP BY key HAVING COUNT(*)>1")
        db.execute("CREATE INDEX temp.twice_key ON twice(key)")
        if policy.repeat_action == "keep_all":
            self.repeated_stays()
            return
        # an empty marker is silently "earlier" only when the admin said so
        if correction.mode == "latest" and policy.null_marker_policy == "block":
            self.conflict("SELECT key FROM twice WHERE marked>0 AND marked<n", "marker_missing")
        same_rank = "s.marker IS t.top"
        self.conflict("SELECT s.key FROM twice t JOIN stage s ON s.key=t.key WHERE s.state='accepted' AND "
                      f"{same_rank} GROUP BY s.key HAVING COUNT(DISTINCT s.sig)>1", "conflicting_rows")
        db.execute("CREATE TEMP TABLE winner AS SELECT s.key AS key,MIN(s.rowid) AS id FROM twice t JOIN stage s ON "
                   f"s.key=t.key WHERE s.state='accepted' AND {same_rank} GROUP BY s.key")
        db.execute("CREATE INDEX temp.winner_key ON winner(key)")
        db.execute("UPDATE stage SET state='superseded',winner=(SELECT w2.table_id||':'||w2.row_ordinal FROM winner w JOIN "
                   "stage w2 ON w2.rowid=w.id WHERE w.key=stage.key) WHERE state='accepted' AND key IN (SELECT key FROM winner) "
                   "AND rowid NOT IN (SELECT id FROM winner)")
        db.execute("INSERT INTO copy_exceptions SELECT table_id,row_ordinal,NULL,'superseded','same_identity',NULL,winner "
                   "FROM stage WHERE state='superseded'")

    def late_rows(self) -> None:
        """A row dated before its table's period is a late delivery only when the same event stands there already."""
        db, date = self.db, self.place.get(self.map.period_binding.canonical_date_column_id)
        if not self.late or date is None:
            return
        db.execute("CREATE TEMP TABLE late (table_id TEXT,row_ordinal INTEGER)")
        db.executemany("INSERT INTO late VALUES(?,?)", self.late)
        db.execute("CREATE INDEX temp.stage_row ON stage(table_id,row_ordinal)")
        lost = db.execute(f"SELECT s.table_id,s.row_ordinal,s.v{date} FROM late l JOIN stage s ON s.table_id=l.table_id AND "
                          "s.row_ordinal=l.row_ordinal WHERE s.state='accepted' AND (s.key IS NULL OR s.key NOT IN "
                          "(SELECT key FROM twice))").fetchall()
        for table_id, ordinal, day in lost:
            db.execute("UPDATE stage SET state='rejected' WHERE table_id=? AND row_ordinal=?", (table_id, ordinal))
            db.execute("INSERT INTO copy_exceptions VALUES(?,?,NULL,'rejected','date_outside_table_period',NULL,NULL)",
                       (table_id, ordinal))
            when = dt.date.fromisoformat(day)  # only that day is in doubt: the row belongs to no other period
            self.block(ALL, (when, when + dt.timedelta(1)), "rows_rejected", start=day)

    def conflict(self, keys: str, reason: str) -> None:
        """Rows nobody can decide between leave the table, and every number of their periods is blocked."""
        db = self.db
        db.execute("DROP TABLE IF EXISTS temp.bad")
        db.execute(f"CREATE TEMP TABLE bad AS {keys}")
        if not db.execute("SELECT 1 FROM bad LIMIT 1").fetchone():
            return
        chosen = "state='accepted' AND key IN (SELECT key FROM bad)"
        tables = [r[0] for r in db.execute(f"SELECT DISTINCT table_id FROM stage WHERE {chosen}")]
        count = db.execute("SELECT COUNT(*) FROM bad").fetchone()[0]
        db.execute(f"INSERT INTO copy_exceptions SELECT table_id,row_ordinal,NULL,'rejected','{reason}',NULL,NULL FROM stage "
                   f"WHERE {chosen}")
        db.execute(f"UPDATE stage SET state='rejected' WHERE {chosen}")
        db.execute("DELETE FROM twice WHERE key IN (SELECT key FROM bad)")
        for member in self.members:
            if member.table_id in tables:
                self.block(ALL, self.span_of(member), reason, count=count, start=self.span_of(member)[0].isoformat())

    def repeated_stays(self) -> None:
        """Keep-all with one row per event: an identity that stands twice would be counted twice."""
        count = self.db.execute("SELECT COUNT(*) FROM twice").fetchone()[0]
        if not count:
            return
        tables = {r[0] for r in self.db.execute("SELECT DISTINCT s.table_id FROM twice t JOIN stage s ON s.key=t.key "
                                                "WHERE s.state='accepted'")}
        for member in self.members:
            if member.table_id in tables:
                self.block(ALL, self.span_of(member), "identity_repeats", count=count,
                           start=self.span_of(member)[0].isoformat())

    # ---- checks on the converted values ----------------------------------------------------------------------------------

    def unit_jumps(self) -> None:
        """A column whose typical value changes by a unit's factor from one table to the next was probably not converted."""
        factors = [float(f) for f in self.setting("unit_jump_factors")]
        tolerance = math.log(float(self.setting("unit_jump_tolerance")))
        least = int(self.setting("unit_jump_min_values"))
        step = int(self.setting("unit_jump_sample_step"))
        ordered = sorted(self.members, key=lambda m: (self.span_of(m)[0], m.table_id))
        identity = set(self.group.identity.canonical_key_ids)
        for column in self.columns:
            if column.type.kind not in ("int", "decimal", "float64") or column.id in identity:
                continue
            medians = []
            for member in ordered:
                sample = [float(r[0]) for r in self.db.execute(
                    f"SELECT v{self.place[column.id]} FROM stage WHERE table_id=? AND v{self.place[column.id]} IS NOT NULL "
                    "AND row_ordinal % ? = 0", (member.table_id, step))]
                if len(sample) >= least and statistics.median(sample) > 0:
                    medians.append((member, statistics.median(sample)))
            for (_earlier, a), (later, b) in zip(medians, medians[1:]):
                jump = abs(math.log(b / a))
                if any(abs(jump - math.log(f)) <= tolerance for f in factors):
                    # which side is wrong cannot be told: every table of the column waits
                    self.block(column.id, None, "unit_jump", column=str(column.name),
                               start=self.span_of(later)[0].isoformat())
                    self.findings.append(f"unit_jump:{column.id}:{later.table_id}")
                    break

    def plausible(self) -> None:
        """Every number column: its converted values table by table. A column that looks far waits for a second Yes."""
        identity = set(self.group.identity.canonical_key_ids)
        for column in self.columns:
            if column.type.kind not in NUMERIC or column.id in identity:
                continue
            _sql_type, places = scaled_column(column, self.encodings)
            shift = 10.0 ** (-places if _sql_type == "INTEGER" else 0)
            factors = {m.table_id: float(Decimal(m.scale)) for m in self.group.mappings
                       if m.canonical_column_id == column.id and not m.codes}
            place, parts = f"v{self.place[column.id]}", []
            for member in self.members:
                if member.table_id not in factors:
                    continue
                values = [float(r[0]) * shift for r in self.db.execute(
                    f"SELECT {place} FROM stage WHERE table_id=? AND state='accepted' AND {place} IS NOT NULL",
                    (member.table_id,))]
                parts.append(plausibility.Part(member.table_id, self.span_of(member)[0].isoformat(),
                                               [v for v in values if v], sum(not v for v in values),
                                               factors[member.table_id]))
            found = plausibility.compare(
                parts, least=int(self.setting("conversion_min_values")),
                distinct=int(self.setting("conversion_min_distinct")), far_ratio=float(self.setting("conversion_far_ratio")),
                better_margin=float(self.setting("conversion_better_margin")),
                spread_limit=float(self.setting("conversion_spread_limit")),
                usual_factors=[float(f) for f in self.setting("conversion_usual_factors")])
            self.figures[column.id] = found
            if found.result != plausibility.FAR:
                continue
            first = min(self.span_of(m)[0] for m in self.members if m.table_id in found.tables).isoformat()
            self.findings.append(f"conversion_far:{column.id}:{first}:{found.ratio:.3g}:{found.better_factor or ''}")
            if column.id not in self.approved.confirmed_far:
                if found.better_factor:
                    self.block(column.id, None, "conversion_better", column=str(column.name), start=first,
                               better=f"{found.better_factor:g}", applied=f"{found.applied_factor:g}")
                else:
                    self.block(column.id, None, "conversion_far", column=str(column.name), start=first,
                               ratio=f"{found.ratio:.3g}")

    def code_sets(self) -> None:
        """Tables read with the SAME code list must show the same codes; a different set asks for the meaning by period."""
        by_list: dict[tuple, dict[frozenset, list]] = {}
        for member in self.members:
            for mapping in self.group.mappings:
                if mapping.table_id != member.table_id or not mapping.codes or mapping.decision.state != "approved":
                    continue
                place = self.layout[member.table_id].get(mapping.source_column_id)
                if place is None:
                    continue
                physical, short, storage, scale = place
                seen = frozenset(_plain(r[0], storage, scale) for r in self.db.execute(
                    f"SELECT DISTINCT {short} FROM {physical} WHERE {short} IS NOT NULL"))
                wanted = tuple(sorted((p.source.lexical, p.target.lexical) for p in mapping.codes))
                by_list.setdefault((mapping.canonical_column_id, wanted), {}).setdefault(seen, []).append(member)
        names = {column.id: str(column.name) for column in self.columns}
        for (column_id, _wanted), sets in by_list.items():
            if len(sets) < 2 or column_id in self.approved.accepted_code_gaps:
                continue
            common = max(sets, key=lambda s: len(sets[s]))
            for seen, members in sets.items():
                if seen != common:
                    for member in members:
                        start = self.span_of(member)[0].isoformat()
                        self.block(column_id, None, "code_set_differs", column=names[column_id], start=start)
                        self.findings.append(f"code_set_differs:{column_id}:{member.table_id}")

    # ---- the one table ---------------------------------------------------------------------------------------------------

    def linked_type(self, rule, place: int) -> tuple[str, str, int]:
        """(kind of the value, SQL type, decimals) of one column brought over a link: the list's own type is kept."""
        held = [self.layout[t.table_id][t.value_column_ids[place]] for t in rule.targets
                if t.value_column_ids[place] in self.layout.get(t.table_id, {})]
        kind = rule.columns[place].kind
        if any(found[2] == private_codes.STORAGE for found in held):
            return "text", private_codes.CODE_SQL_TYPE, 0
        if kind == "decimal" and held and all(found[2] == "scaled_integer" for found in held):
            return "decimal", "INTEGER", max(found[3] or 0 for found in held)
        if kind in ("int", "bool", "float64", "date"):
            return kind, _SQL_TYPE[kind], 0
        return "text", "TEXT", 0

    def lookups(self) -> tuple[list[str], list[str], list[tuple[str, str, str, int]]]:
        """(join clauses, selected expressions, (id, name, SQL type, decimals)) of the linked columns."""
        joins, selected, described = [], [], []
        for number, rule in enumerate(self.approved.lookups):
            if any(v not in self.place for v in rule.vias):
                continue
            count = len(rule.columns)
            fields = ",".join(f"x{i}" for i in range(count))
            keys = [f"k{i}" for i in range(len(rule.vias))]  # the whole key: every part has to match
            self.db.execute(f"CREATE TEMP TABLE link{number} (source_id TEXT,{','.join(keys)},{fields})")
            vias = [next(c for c in self.columns if c.id == v) for v in rule.vias]
            typed = [scaled_column(via, self.encodings) for via in vias]
            types = [self.linked_type(rule, place) for place in range(count)]
            for target in rule.targets:
                held = self.layout.get(target.table_id, {})
                ids = [*target.keys, *target.value_column_ids]
                if rule.decision.state != "approved" or any(i not in held for i in ids):
                    continue
                coded = [held[k][2] == private_codes.STORAGE for k in target.keys]
                if any(c and via.id not in self.coded for c, via in zip(coded, vias)):
                    continue  # a private key and an open one cannot be matched: unmatched rows block
                rows = []
                for row in read_columns(self.db, held, ids):
                    cells = [None if v is None else _plain(v, held[i][2], held[i][3]) for i, v in zip(ids, row[1:])]
                    size = len(target.keys)
                    if any(cell is None for cell in cells[:size]):
                        continue
                    key = [(cell if coded[i] else private_codes.code(self.secret(), row[1 + i])) if via.id in self.coded
                           else _typed(cell, via.type.kind, typed[i][1], typed[i][0])
                           for i, (cell, via) in enumerate(zip(cells, vias))]
                    linked = [None if cell is None else
                              private_codes.code(self.secret(), raw) if kind == private_codes.CODE_SQL_TYPE
                              and held[i][2] != private_codes.STORAGE else
                              cell if name == "text" else _typed(cell, name, scale, kind)
                              for cell, raw, i, (name, kind, scale) in zip(cells[size:], row[1 + size:], ids[size:], types)]
                    rows.append((target.source_id, *key, *linked))
                self.db.executemany(f"INSERT INTO link{number} VALUES ({','.join('?' * (count + len(keys) + 1))})", rows)
            self.db.execute(f"CREATE INDEX temp.link{number}_key ON link{number}(source_id,{','.join(keys)})")
            many = self.db.execute(
                f"SELECT 1 FROM link{number} GROUP BY source_id,{','.join(keys)} HAVING COUNT(*)>1 LIMIT 1").fetchone()
            values = [f"s.v{self.place[v]}" for v in rule.vias]
            if many:  # joining it would count rows twice: it is not joined at all
                for column in rule.columns:
                    self.block(column.id, None, "link_not_one", column=column.name)
                    selected.append("NULL")
                    described.append((column.id, column.name, "TEXT", 0))
                continue
            matching = " AND ".join(f"l{number}.{k}={v}" for k, v in zip(keys, values))
            joins.append(f" LEFT JOIN link{number} l{number} ON l{number}.source_id=s.source_id AND {matching}")
            for index, column in enumerate(rule.columns):
                selected.append(f"l{number}.x{index}")
                described.append((column.id, column.name, types[index][1], types[index][2]))
                self.links.extend((column.id, via, target.table_id, key, target.value_column_ids[index])
                                  for target in rule.targets for via, key in zip(rule.vias, target.keys))
            if rule.unmatched == "block":
                for member in self.members:
                    filled = " AND ".join(f"{v} IS NOT NULL" for v in values)
                    same = " AND ".join(f"l.{k}={v}" for k, v in zip(keys, values))
                    lost = self.db.execute(
                        f"SELECT COUNT(*) FROM stage s WHERE s.table_id=? AND s.state='accepted' AND {filled} "
                        f"AND NOT EXISTS (SELECT 1 FROM link{number} l WHERE l.source_id=s.source_id AND {same})",
                        (member.table_id,)).fetchone()[0]
                    if lost:
                        for column in rule.columns:
                            self.block(column.id, self.span_of(member), "link_unmatched", column=column.name, count=lost,
                                       start=self.span_of(member)[0].isoformat())
        return joins, selected, described

    def amounts(self) -> tuple[list[str], list[tuple[str, str, str, int]]]:
        """(selected expressions, (id, name, SQL type, decimals)) of what a line is worth, as the admin said it.

        Exact whole numbers where the parts are exact; a line with a part missing has no amount and blocks its period,
        and a product that would not fit is refused."""
        selected, described = [], []
        by_id = {c.id: c for c in self.columns}
        for rule in self.approved.amounts:
            if rule.decision.state != "approved" or any(c not in self.place or c in self.coded for c in rule.inputs):
                continue
            parts = [(f"s.v{self.place[c]}", *scaled_column(by_id[c], self.encodings)) for c in rule.inputs]
            (price, price_type, places), rest = parts[0], parts[1:]
            expression, sql_type, scale = price, price_type, places
            if rule.mode == "product":
                quantity, quantity_type, quantity_places = rest[0]
                expression = f"{price}*{quantity}"
                sql_type, scale = "INTEGER", places + quantity_places
                off = rest[1] if len(rest) > 1 else None
                real = "REAL" in (price_type, quantity_type, off[1] if off else "")
                if off:
                    whole = 10 ** off[2]
                    expression = f"{expression}*({whole}-{off[0]})"
                    scale += off[2]
                if real:
                    divisor = 10 ** scale
                    expression, sql_type, scale = f"{expression}*1.0/{divisor}" if divisor > 1 else expression, "REAL", 0
            fits = self._amount_fits(rule, parts, sql_type)
            if not fits:
                self.block(rule.id, None, "amount_too_large", column=rule.name)
                expression = "NULL"
            for member in self.members:
                empty = self.db.execute(
                    f"SELECT COUNT(*) FROM stage s WHERE s.table_id=? AND s.state='accepted' AND "
                    f"({' OR '.join(f'{p[0]} IS NULL' for p in parts)})", (member.table_id,)).fetchone()[0]
                if empty:
                    self.block(rule.id, self.span_of(member), "amount_incomplete", column=rule.name, count=empty,
                               start=self.span_of(member)[0].isoformat())
            selected.append(expression)
            described.append((rule.id, rule.name, sql_type, scale if sql_type == "INTEGER" else 0))
        return selected, described

    def _amount_fits(self, rule, parts, sql_type: str) -> bool:
        """SQLite would silently turn a too large whole number into a rounded one: bounded beforehand."""
        if sql_type != "INTEGER" or rule.mode != "product":
            return True
        tops = [(self.db.execute(f"SELECT MAX(ABS({column})) FROM stage s").fetchone()[0] or 0, places)
                for column, _type, places in parts]
        price, quantity, *off = tops
        largest = max(price[0], 1) * max(quantity[0], 1)
        for found, places in off:  # (whole - discount)
            largest *= found + 10 ** places
        return largest < _INT_LIMIT // 2

    def things(self, taken: set) -> tuple[list[str], list[tuple[str, str, str, int]]]:
        """One column per thing that no single column stands for: a key of several columns, or keys that mean different
        things in different databases. Counting the different ones of it is right; one part alone would not be."""
        selected, described = [], []
        for rule in self.approved.lookups:
            several = len(rule.vias) > 1
            if rule.decision.state != "approved" or not rule.target or (not several and rule.shared != "no") \
                    or any(v not in self.place or v in self.coded for v in rule.vias):
                continue
            parts = " || ' / ' || ".join(f"s.v{self.place[v]}" for v in rule.vias)
            if rule.shared != "yes":
                parts = f"s.source_id || ' ' || {parts}"
            name = base = str(self.service.engine_setting("topic_table", "texts")["thing_name"]).format(list=rule.target)
            number = 1
            while name.casefold() in taken:
                number += 1
                name = f"{base} {number}"
            taken.add(name.casefold())
            thing = f"thing:{'+'.join(rule.vias)}"
            self.ready.columns[thing] = name
            self.ready.proven[thing] = list(self.ready.proven.get(rule.via_column_id, []))
            for via in rule.more_via:
                self.ready.proven[thing] = intersect(self.ready.proven[thing], self.ready.proven.get(via, []))
            for item in list(self.ready.blocks):
                if item.column_id in rule.vias:
                    self.ready.block(thing, (item.start, item.end) if item.start else None, item.code, item.reason)
            selected.append(parts)
            described.append((thing, name, "TEXT", 0))
        return selected, described

    def unshared(self) -> None:
        """Key columns whose equal values are not proven to be the same thing in every database."""
        names = {c.id: str(c.name) for c in self.columns}
        self.db.execute("CREATE TABLE IF NOT EXISTS topic_unshared (group_id TEXT,name TEXT)")
        self.db.execute("DELETE FROM topic_unshared WHERE group_id=?", (self.group.id,))
        self.db.executemany("INSERT INTO topic_unshared VALUES(?,?)", [
            (self.group.id, names[v]) for rule in self.approved.lookups if rule.shared != "yes"
            for v in rule.vias if v in names])

    def write(self, name: str) -> tuple[str, int]:
        db = self.db
        described = [(c.id, str(c.name), private_codes.CODE_SQL_TYPE, 0) if c.id in self.coded else
                     (c.id, str(c.name), *scaled_column(c, self.encodings)) for c in self.columns]
        joins, linked, extra = self.lookups()
        worth, made = self.amounts()
        linked, extra = [*linked, *worth], [*extra, *made]
        keys, named = self.things({n.casefold() for _i, n, _t, _p in [*described, *extra]})
        linked, extra = [*linked, *keys], [*extra, *named]
        self.unshared()
        every = [*described, *extra]
        if len({n.casefold() for _i, n, _t, _p in every} | {"source_table", "source_row"}) != len(every) + 2:
            raise CopyWriteError("duplicate_column_name")
        for old, in db.execute("SELECT table_name FROM topic_tables WHERE group_id=?", (self.group.id,)).fetchall():
            db.execute(f"DROP TABLE IF EXISTS {quote(old)}")
        if db.execute("SELECT 1 FROM sqlite_master WHERE name=? COLLATE NOCASE", (name,)).fetchone():
            raise CopyWriteError("topic_table_name_taken")
        definitions = ",".join(f"{quote(n)} {t}" for _i, n, t, _p in every)
        db.execute(f"CREATE TABLE {quote(name)} ({definitions},source_table TEXT NOT NULL,source_row INTEGER NOT NULL)")
        shown = [*(f"s.v{i}" for i in range(len(self.columns))), *linked, "s.table_id", "s.row_ordinal"]
        date = self.map.period_binding.canonical_date_column_id
        order = f" ORDER BY s.v{self.place[date]}" if date in self.place else ""
        db.execute(f"INSERT INTO {quote(name)} SELECT {','.join(shown)} FROM stage s{''.join(joins)} "
                   f"WHERE s.state='accepted'{order}")
        self.indexes(name, every)
        self.state(name, every, date)
        rows = db.execute(f"SELECT COUNT(*) FROM {quote(name)}").fetchone()[0]
        db.execute("DELETE FROM topic_tables WHERE group_id=?", (self.group.id,))
        db.execute("INSERT INTO topic_tables VALUES(?,?,?,?,?)",
                   (self.group.id, name, self.map.hash, rows, self.group.identity.namespace))
        db.execute("DELETE FROM topic_lookups WHERE group_id=?", (self.group.id,))
        db.executemany("INSERT INTO topic_lookups VALUES(?,?,?)", [(self.group.id, *pair) for pair in self.pairs()])
        db.execute("DELETE FROM topic_columns WHERE group_id=?", (self.group.id,))
        db.executemany("INSERT INTO topic_columns VALUES(?,?,?,?,?)",
                       [(self.group.id, i, n, t, p) for i, n, t, p in every])
        db.execute("DELETE FROM topic_links WHERE group_id=?", (self.group.id,))
        db.executemany("INSERT INTO topic_links VALUES(?,?,?,?,?,?)", [(self.group.id, *link) for link in self.links])
        return name, rows

    def pairs(self) -> list[tuple[str, str]]:
        """(column that points over an approved link, column the link brings in): which ids have words beside them."""
        names = {c.id: str(c.name) for c in self.columns}
        return [(names[rule.via_column_id], str(column.name)) for rule in self.approved.lookups
                if rule.decision.state == "approved" and rule.via_column_id in names for column in rule.columns]

    def state(self, name: str, every: list, date: str) -> None:
        """A list of states: code proves over every row that thing and date occur once. Proven, the pair is also a unique index of
        the table; not proven, no figure of it is given."""
        db = self.db
        db.execute("DELETE FROM topic_state WHERE group_id=?", (self.group.id,))
        if self.group.grain.row_kind not in ("snapshot", "cumulative"):
            return
        names = {i: n for i, n, _t, _p in every}
        day = names.get(date)
        found, cases = [], -1  # -1: no date, or no column that names the thing
        for ids in self.approved.things if day else ():
            things = [names[i] for i in ids if i in names and i != date]
            if len(things) != len(ids):
                continue
            pair = ",".join(map(quote, (*things, day)))
            empty = " OR ".join(f"{quote(c)} IS NULL" for c in (*things, day))
            twice = db.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM {quote(name)} GROUP BY {pair} HAVING COUNT(*)>1)").fetchone()[0]
            twice += db.execute(f"SELECT COUNT(*) FROM {quote(name)} WHERE {empty}").fetchone()[0]
            if not twice:
                found, cases = things, 0
                db.execute(f"CREATE UNIQUE INDEX {quote(name + '_state')} ON {quote(name)}({pair})")
                break
            cases = twice if cases < 0 else min(cases, twice)
        db.execute("INSERT INTO topic_state VALUES(?,?,?,?)", (self.group.id, day or "", json.dumps(found), cases))

    def indexes(self, name: str, every: list) -> None:
        """The period, then each often used column together with the period (the settings say how many).

        First the references (a text that is no identity, code list or link key: what "how many different" asks for), then
        what questions group by. An index that starts with such a column answers its distinct count from the index alone."""
        names = {i: n for i, n, _t, _p in every}
        date = names.get(self.map.period_binding.canonical_date_column_id)
        if date is None:
            return
        coded = [m.canonical_column_id for m in self.group.mappings if m.codes]
        linked = [c.id for rule in self.approved.lookups for c in rule.columns]
        vias = [via for rule in self.approved.lookups for via in rule.vias]
        known = {*coded, *vias, *self.group.identity.canonical_key_ids}
        references = [c.id for c in self.columns if c.type.kind == "text" and c.id not in known]
        wanted = [names[i] for i in (*references, *linked, *coded, *vias, *self.setting("index_columns")) if i in names]
        self.db.execute(f"CREATE INDEX {quote(name + '_period')} ON {quote(name)}({quote(date)})")
        for number, column in enumerate(list(dict.fromkeys(wanted))[:int(self.setting("max_indexes"))]):
            if column != date:
                self.db.execute(f"CREATE INDEX {quote(f'{name}_d{number}')} ON {quote(name)}({quote(column)},{quote(date)})")

    # ---- the accounting --------------------------------------------------------------------------------------------------

    def account(self) -> tuple[int, int, int, int]:
        db = self.db
        db.execute("DELETE FROM topic_counts WHERE group_id=?", (self.group.id,))
        db.execute("DELETE FROM topic_sums WHERE group_id=?", (self.group.id,))
        totals = [0, 0, 0, 0]
        for member in self.group.members:
            found = db.execute("SELECT rows FROM copy_tables WHERE table_id=?", (member.table_id,)).fetchone()
            source = found[0] if found else 0
            states = dict(db.execute("SELECT state,COUNT(*) FROM stage WHERE table_id=? GROUP BY state", (member.table_id,)))
            accepted, superseded, rejected = (states.get(k, 0) for k in ("accepted", "superseded", "rejected"))
            left = source - accepted - superseded - rejected
            db.execute("INSERT INTO topic_counts VALUES(?,?,?,?,?,?,?)",
                       (self.group.id, member.table_id, source, accepted, superseded, rejected, left))
            for i, value in enumerate((source, superseded, rejected, left)):
                totals[i] += value
        for column in self.columns:
            if column.type.kind not in NUMERIC:
                continue
            place = f"v{self.place[column.id]}"
            sql_type, places = scaled_column(column, self.encodings)
            shift = -places if sql_type == "INTEGER" else 0  # the sums are kept as true values, not as stored ones

            def true(value: str | None) -> str:
                return format(Decimal(value or "0").scaleb(shift, _CONTEXT), "f")

            for member in self.members:
                sums = dict(db.execute(f"SELECT state,exact_sum({place}) FROM stage WHERE table_id=? GROUP BY state",
                                       (member.table_id,)))
                db.execute("INSERT INTO topic_sums VALUES(?,?,?,?,?,?)", (self.group.id, member.table_id, column.id,
                           true(sums.get("accepted")), true(sums.get("superseded")), true(sums.get("rejected"))))
        return tuple(totals)


_META = (("topic_tables", "group_id TEXT,table_name TEXT,map_hash TEXT,rows INTEGER,identity_namespace TEXT"),
         ("topic_columns", "group_id TEXT,column_id TEXT,name TEXT,sql_type TEXT,scale INTEGER"),
         ("topic_counts", "group_id TEXT,table_id TEXT,source INTEGER,accepted INTEGER,superseded INTEGER,rejected INTEGER,"
                          "left_out INTEGER"),
         ("topic_sums", "group_id TEXT,table_id TEXT,column_id TEXT,accepted TEXT,superseded TEXT,rejected TEXT"),
         ("topic_findings", "group_id TEXT,finding TEXT"),
         ("topic_links", "group_id TEXT,column_id TEXT,via_column_id TEXT,table_id TEXT,key_column_id TEXT,"
                         "value_column_id TEXT"),
         ("topic_lookups", "group_id TEXT,via TEXT,named TEXT"),
         ("topic_state", "group_id TEXT,date_column TEXT,things TEXT,cases INTEGER"))


def materialize(copy_path: str | Path, approved: ApprovedMap, *, service: ConfigService | None = None) -> RelationResult:
    """Build the one table of `approved` inside the copy file. A break anywhere leaves the file as it was."""
    service = service or ConfigService()
    copy_path = Path(copy_path)
    handle, name = tempfile.mkstemp(prefix="topic-stage-", suffix=".sqlite", dir=copy_path.parent)
    os.close(handle)
    stage = Path(name)
    try:
        shutil.copyfile(copy_path, stage)
        connection = sqlite3.connect(stage)
        try:
            connection.execute("PRAGMA journal_mode=OFF")
            connection.execute("PRAGMA synchronous=OFF")
            connection.execute(f"PRAGMA cache_size=-{int(service.engine_setting('topic_table', 'build_cache_kib'))}")
            register_exact_sum(connection)
            connection.execute("BEGIN")
            for table, definition in _META:
                connection.execute(f"CREATE TABLE IF NOT EXISTS {table} ({definition})")
            work = _Materializer(connection, approved, service)
            work.stage()
            work.resolve()
            work.late_rows()
            work.unit_jumps()
            work.plausible()
            work.code_sets()
            table, rows = work.write(approved.table_name or str(approved.map.group.name))
            source, superseded, rejected, left_out = work.account()
            connection.execute("DELETE FROM topic_findings WHERE group_id=?", (work.group.id,))
            connection.executemany("INSERT INTO topic_findings VALUES(?,?)", [(work.group.id, f) for f in work.findings])
            write_readiness(connection, work.ready, work.group.id)
            connection.commit()
        finally:
            connection.close()
        with open(stage, "rb+") as written:
            os.fsync(written.fileno())
        try:
            os.replace(stage, copy_path)
        except OSError as exc:
            raise CopyWriteError("copy_in_use") from exc
    finally:
        stage.unlink(missing_ok=True)
    return RelationResult(table, rows, source, superseded, rejected, left_out, work.ready, tuple(work.findings), work.figures)


def calculate(connection: sqlite3.Connection, sql: str, parameters: tuple = (),
              service: ConfigService | None = None) -> list[tuple]:
    """Plain SQL on the one table. A sum beyond 63 bits is a named refusal, never a wrong or rounded number."""
    try:
        return connection.execute(sql, parameters).fetchall()
    except sqlite3.OperationalError as exc:
        if "integer overflow" in str(exc):
            raise CopyWriteError(text(service or ConfigService(), "number_too_large")) from exc
        raise
