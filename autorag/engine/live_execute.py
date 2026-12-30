"""The switch ON: the same plan as on the published layer, calculated in the source.

The gate is the published layer's own (plan form, the person's rights, private columns, proven periods). Then the live
source is compared with what the Build read, one statement calculates, and rights are checked again before the figure is
released. Nothing here ever reads a figure from the copy: what can not be done live is refused."""
from __future__ import annotations

import datetime as dt
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from decimal import Context, Decimal
from importlib.resources import files
from typing import Any

import yaml

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import metric_builder as mb
from autorag.engine.answer_engine import cg_top
from autorag.engine.config import ConfigService
from autorag.engine.execution_map import ApprovedMap
from autorag.engine.group_candidates import parse_period
from autorag.engine.live_contract import LiveAnswer, LivePlace, LiveRefusal, refusal, tables_of
from autorag.engine.live_sql import Ask, Member, Statement, compile_live, literal, quote
from autorag.engine.source_package import Envelope

_OPERATIONS = (gm.ROWS, gm.DIFFERENT, gm.OP_SUM, gm.OP_AVG, gm.OP_MIN, gm.OP_MAX)
_MEAN = Context(prec=60)
_GATES: dict[str, threading.BoundedSemaphore] = {}
_GATES_LOCK = threading.Lock()


def _gate(server: str, size: int) -> threading.BoundedSemaphore:
    with _GATES_LOCK:
        return _GATES.setdefault(server, threading.BoundedSemaphore(size))


def _strings() -> dict[str, str]:
    return yaml.safe_load(files("autorag").joinpath("engine", "live_strings.proposal.yaml").read_text(encoding="utf-8"))


class LiveCalculator:
    """`engine`: the AnswerEngine of the published layer. `approved`, `packages`: what the Build published it from.
    `places`: source id of a package -> where it is now."""

    def __init__(self, engine: Any, approved: ApprovedMap, packages: Sequence[Envelope],
                 places: Mapping[str, LivePlace], *, svc: ConfigService, moving_data_accepted: bool | None = None) -> None:
        self.engine, self.approved, self.svc = engine, approved, svc
        self.tables = tables_of(packages)
        self.places = dict(places)
        self.moving_data_accepted = moving_data_accepted  # the admin's one yes; None: the setting
        self.last_sql = ""

    def setting(self, key: str) -> Any:
        return self.svc.engine_setting("live", key)

    # ---- the question ---------------------------------------------------------------------------------------------------

    def _rights(self, principal: str) -> object:
        return self.engine._ask_back._access(principal)  # noqa: SLF001

    def _prepare(self, plan: Mapping[str, Any], principal: str) -> tuple[Ask, Any, tuple[str, ...]]:
        asked = cg.read_plan(plan)
        catalogue = self.engine.catalogue_now()
        self.engine._plan_rights(catalogue, asked, principal)  # noqa: SLF001 - the one rights check of a plan
        if catalogue.topic is None:
            raise refusal("MAP_INVALID")
        catalogue.topic.refuse_private(asked)
        prepared = cg.prepare(catalogue, asked, operation_words=asked.operation)
        catalogue.topic.require(prepared, asked.period())
        if (prepared.operation not in _OPERATIONS or asked.operation != prepared.operation or asked.per or prepared.edge
                or asked.typed):
            raise refusal("PLAN_UNSUPPORTED")
        columns = [f"{table}.{column}" for table, column in prepared.columns]
        if set(columns) & self.engine._crowd_columns():  # noqa: SLF001 - figures about few persons are guarded there only
            raise refusal("PLAN_UNSUPPORTED")
        group = self.approved.map.group
        ids = {str(c.name): c.id for c in group.columns}
        ids.update({c.name: c.id for rule in self.approved.lookups for c in rule.columns})

        def column_id(entry: str) -> str:
            found = ids.get(entry.rpartition(".")[2])
            if found is None:
                raise refusal("MAP_INVALID")
            return found

        date_id = self.approved.map.period_binding.canonical_date_column_id
        if asked.date_column and column_id(asked.date_column) != date_id:
            raise refusal("PLAN_UNSUPPORTED")
        compare = dict(asked.compare)
        filters = tuple((column_id(entry), compare.get(entry, "="), self._stored(entry, value.strip(), principal))
                        for entry, value in asked.filters)
        groups = tuple(g if g in (cg.MONTH, cg.YEAR) else column_id(g) for g in asked.split)
        measure = "" if asked.operation == gm.ROWS else column_id(asked.column)
        period = asked.period()
        resources = tuple(path + (f"/{column}" if column else "") for table, column in prepared.columns
                          for path in mb.table_paths((table,), catalogue.source_id))
        return (Ask(asked.operation, measure, filters, groups, *(period or (None, None))), asked, resources)

    def _stored(self, entry: str, value: str, principal: str) -> str:
        """The value as the published data writes it, when the person wrote it with other capitals."""
        table, _, column = entry.rpartition(".")
        known = self.engine._connector.execute_query(  # noqa: SLF001
            f"SELECT DISTINCT {_name(column)} AS v FROM {_name(table)} WHERE LOWER({_name(column)}) = "
            f"LOWER('{value.replace(chr(39), chr(39) * 2)}')")
        found = [str(row["v"]) for row in known]
        return value if value in found or len(found) != 1 else found[0]

    # ---- the source -------------------------------------------------------------------------------------------------------

    def _used(self) -> tuple[list[Any], set[str]]:
        """(members of the group, ids of the linked tables of their sources)."""
        members = [m for m in self.approved.map.group.members if m.state == "approved" and m.period_start is not None]
        if not members or any(m.table_id not in self.tables for m in members):
            raise refusal("MAP_INVALID")
        sources = {m.source_id for m in members}
        linked = {t.table_id for rule in self.approved.lookups for t in rule.targets if t.source_id in sources}
        if not sources <= set(self.places):
            raise refusal("SOURCE_UNAVAILABLE")
        if len({self.places[s].server for s in sources}) != 1:
            raise refusal("SEVERAL_SERVERS")
        return members, linked & set(self.tables)

    def _sources(self) -> dict[str, str]:
        """table id -> the source the map puts it in."""
        found = {t.table_id: t.source_id for rule in self.approved.lookups for t in rule.targets}
        found.update({m.table_id: m.source_id for m in self.approved.map.group.members})
        return found

    def _rows(self, place: LivePlace, allowed: Sequence[str], sql: str, run: Callable[[Any, str], list]) -> list:
        with place.source.network():  # the app's network guard lets this source through, and nothing else
            connector = place.source.connect(list(allowed))
            try:
                if not connector.test_connection().ok:
                    raise refusal("SOURCE_UNAVAILABLE")
                return run(connector, sql)
            finally:
                getattr(connector, "close", lambda: None)()

    def _check_source(self, members, linked: set[str], run) -> tuple[dict[str, str], list[tuple[str, dt.date]]]:
        """(table id -> schema, month lists that look like members and are not approved). Refused when a table or a column
        of what the Build read is gone, renamed, new or of another type."""
        wanted = [*(m.table_id for m in members), *linked]
        source_of = self._sources()
        by_database: dict[str, list[str]] = {}
        for table_id in wanted:
            by_database.setdefault(self.places[source_of[table_id]].database, []).append(table_id)
        member_ids = {m.table_id for m in members}
        schemas: dict[str, str] = {}
        unapproved: list[tuple[str, dt.date]] = []
        excluded = {self.tables[m.table_id].name.casefold() for m in self.approved.map.group.members
                    if m.state == "excluded" and m.table_id in self.tables}
        for database, ids in by_database.items():
            place = self.places[source_of[ids[0]]]
            db = quote(database)
            names = {self.tables[i].name: i for i in ids}
            families = set()
            for table_id in ids:
                name = self.tables[table_id].name
                token = parse_period(name).token
                if table_id in member_ids and token:
                    families.add(name.replace(token, "").casefold())
            like = [literal(self.tables[i].name) for i in ids]
            patterns = " OR ".join(
                f"o.name LIKE {literal(name.replace(parse_period(name).token, '%'))}"
                for name in {self.tables[i].name for i in ids if i in member_ids and parse_period(self.tables[i].name).token})
            sql = (f"SELECT s.name AS sch, o.name AS tbl, c.name AS col, t.name AS typ, c.precision AS prec, "
                   f"c.scale AS scl FROM {db}.sys.objects AS o JOIN {db}.sys.schemas AS s ON s.schema_id = o.schema_id "
                   f"JOIN {db}.sys.columns AS c ON c.object_id = o.object_id JOIN {db}.sys.types AS t ON "
                   f"t.user_type_id = c.user_type_id WHERE o.name IN ({', '.join(like)})")
            listed = (f"SELECT s.name AS sch, o.name AS tbl FROM {db}.sys.objects AS o JOIN {db}.sys.schemas AS s ON "
                      f"s.schema_id = o.schema_id WHERE o.is_ms_shipped = 0 AND ({patterns or '1 = 0'})")
            allowed = [f"{database}.sys.{view}" for view in ("objects", "schemas", "columns", "types")]
            columns = self._rows(place, allowed, sql, run)
            found: dict[str, dict[str, dict[str, tuple]]] = {}
            for row in columns:
                found.setdefault(row["tbl"], {}).setdefault(row["sch"], {})[row["col"]] = (
                    str(row["typ"]).casefold(), row["prec"], row["scl"])
            for name, table_id in names.items():
                table = self.tables[table_id]
                wanted_names = {c.name for c in table.columns.values()}
                there = found.get(name, {})
                # the same name in two schemas: the one that looks like what the Build read
                exact = [s for s, held in there.items() if set(held) == wanted_names]
                if len(there) > 1 and len(exact) != 1:
                    raise refusal("SOURCE_CHANGED", what=f"the list {name} stands in several places")
                if not there:
                    raise refusal("SOURCE_CHANGED", what=f"the list {name} is gone")
                schema = exact[0] if exact else next(iter(there))
                held = there[schema]
                for column in table.columns.values():
                    if column.name not in held:
                        raise refusal("SOURCE_CHANGED", what=f"the column {column.name} of {name} is gone or renamed")
                    native, precision, scale = held[column.name]
                    if native != column.native or (column.precision and (column.precision, column.scale) != (precision, scale)):
                        raise refusal("SOURCE_CHANGED", what=f"the column {column.name} of {name} has another type")
                new = sorted(set(held) - wanted_names)
                if new:
                    raise refusal("SOURCE_CHANGED", what=f"{name} has a new column {new[0]}")
                schemas[table_id] = schema
            if patterns:
                known = {name.casefold() for name in names} | excluded
                for row in self._rows(place, allowed, listed, run):
                    name = str(row["tbl"])
                    period = parse_period(name)
                    if (period.value and name.casefold() not in known and row["sch"] in set(schemas.values())
                            and name.replace(period.token, "").casefold() in families):
                        year, month = (int(part) for part in period.value.split("-"))
                        unapproved.append((name, dt.date(year, month, 1)))
        return schemas, unapproved

    # ---- the run ------------------------------------------------------------------------------------------------------------

    def calculate(self, plan: Mapping[str, Any], principal: str, *, stop: threading.Event | None = None) -> LiveAnswer:
        started = time.monotonic()
        read_from = dt.datetime.now(dt.timezone.utc)
        try:
            return self._calculate(plan, principal, stop or threading.Event(), started, read_from)
        except LiveRefusal as refused:
            return LiveAnswer(code=refused.code, message=str(refused), seconds=time.monotonic() - started,
                              sql=self.last_sql, cause=repr(refused.__cause__ or ""))
        except cg.Refused as refused:  # the published layer's own reason, in its own words
            answer = self.engine._refusal(refused, principal)  # noqa: SLF001
            return LiveAnswer(code=answer.message_id, message=answer.message, seconds=time.monotonic() - started)

    def run(self, ask: Ask, stop: threading.Event) -> tuple[list, bool]:
        """The source part alone, for a caller that has checked rights and the plan itself (`live_switch`): every group,
        uncut, and whether all of it is of one moment. LiveRefusal = no figure."""
        found, statement, members, snapshot = self._read(ask, stop, time.monotonic())
        if not snapshot and not (self.setting("moving_data_accepted")
                                 if self.moving_data_accepted is None else self.moving_data_accepted):
            raise refusal("CONSISTENCY_UNAVAILABLE")
        self._blocked(found, statement, members, ask)
        return list(self._figures(found, statement, ask, None)), snapshot

    def _read(self, ask: Ask, stop: threading.Event, started: float) -> tuple[list, Statement, list, bool]:
        members, linked = self._used()
        deadline = started + float(self.setting("time_limit_seconds"))
        server = self.places[members[0].source_id].server
        gate = _gate(server, int(self.setting("parallel_statements")))
        while not gate.acquire(timeout=max(0.0, min(deadline - time.monotonic(), float(self.setting("poll_seconds"))))):
            self._going(stop, deadline)
        try:
            databases = tuple(dict.fromkeys(self.places[m.source_id].database for m in members))
            used: dict[str, bool] = {}

            def run(connector: Any, sql: str) -> list:
                return self._watched(connector, sql, stop, deadline, databases, used)

            schemas, unapproved = self._check_source(members, linked, run)
            late = [name for name, day in unapproved if ask.end is None or
                    (day < ask.end and ask.start < dt.date(day.year + day.month // 12, day.month % 12 + 1, 1))]
            if late:
                raise refusal("NEW_LIST", what=", ".join(sorted(late)))
            mine = [Member(self.tables[m.table_id], self.places[m.source_id].database, schemas[m.table_id],
                           m.period_start.date(), m.period_end.date(), m.source_id) for m in members]
            source_of = self._sources()
            lists = {i: (self.places[source_of[i]].database, schemas[i]) for i in linked}
            statement = compile_live(self.approved, self.tables, mine, lists, ask)
            allowed = [f"{x.database}.{x.schema}.{x.table.name}" for x in mine]
            allowed += [f"{database}.{schema}.{self.tables[i].name}" for i, (database, schema) in lists.items()]
            used.clear()
            self.last_sql = statement.sql
            found = self._rows(self.places[members[0].source_id], allowed, statement.sql, run)
            snapshot = used.get("snapshot", False)
        finally:
            gate.release()
        return found, statement, members, snapshot

    def _calculate(self, plan, principal, stop, started, read_from) -> LiveAnswer:
        access = self._rights(principal)
        ask, asked, resources = self._prepare(plan, principal)
        found, statement, members, snapshot = self._read(ask, stop, started)
        deadline = started + float(self.setting("time_limit_seconds"))
        accepted = self.moving_data_accepted
        if not snapshot and not (self.setting("moving_data_accepted") if accepted is None else accepted):
            raise refusal("CONSISTENCY_UNAVAILABLE")
        self._blocked(found, statement, members, ask)
        rows = self._figures(found, statement, ask, asked)
        # the right may have been taken away while the source calculated
        if access != self._rights(principal) or not self.engine._gate.check(principal, resources).allowed:  # noqa: SLF001
            raise refusal("RIGHTS_CHANGED")
        self._going(stop, deadline)
        return LiveAnswer(rows=rows, note=_strings()["snapshot" if snapshot else "moving_data"], read_from=read_from,
                          read_to=dt.datetime.now(dt.timezone.utc), seconds=time.monotonic() - started, sql=statement.sql)

    @staticmethod
    def _going(stop: threading.Event, deadline: float) -> None:
        if stop.is_set():
            raise refusal("CANCELLED")
        if time.monotonic() >= deadline:
            raise refusal("DEADLINE")

    def _watched(self, connector: Any, sql: str, stop: threading.Event, deadline: float,
                 databases: tuple[str, ...], used: dict[str, bool]) -> list:
        """One statement, ended by Stop or by the time limit."""
        self._going(stop, deadline)
        ends: list[Callable[[], None]] = []
        watch = getattr(connector, "watch_statements", None)
        if watch is not None:
            watch(ends.append, databases)
        connector.statement_timeout_sec = max(1.0, deadline - time.monotonic())
        box: dict[str, Any] = {}

        def work() -> None:
            try:
                box["rows"] = connector.execute_query(sql, deadline=deadline)
            except BaseException as exc:  # noqa: BLE001 - raised again by the caller's thread
                box["error"] = exc

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        while thread.is_alive():
            thread.join(float(self.setting("poll_seconds")))
            if thread.is_alive() and (stop.is_set() or time.monotonic() >= deadline):
                for end in ends:
                    try:
                        end()
                    except Exception:  # noqa: BLE001 - it is being ended
                        pass
                self._going(stop, deadline)
        self._going(stop, deadline)
        if "error" in box:
            if not isinstance(box["error"], Exception):
                raise box["error"]
            raise refusal("SOURCE_UNAVAILABLE") from box["error"]
        if len(box["rows"]) >= int(self.svc.load().get("sources.max_rows_per_query")):
            raise refusal("LIMIT_EXCEEDED")  # a result cut short is no result
        used["snapshot"] = bool(getattr(connector, "snapshot_used", False))
        return box["rows"]

    # ---- the answer -------------------------------------------------------------------------------------------------------

    def _blocked(self, found: list, statement: Statement, members: list, ask: Ask) -> None:
        """What would block the number on the published layer blocks it here: by the columns and days it concerns."""

        def asked(first: dt.date, after: dt.date) -> bool:
            return ask.start is None or (first < ask.end and ask.start < after)

        names = {c.id: str(c.name) for c in self.approved.map.group.columns}
        date_id = self.approved.map.period_binding.canonical_date_column_id
        identity = set(self.approved.map.group.identity.canonical_key_ids)
        used = {date_id, *identity, ask.measure, *(f[0] for f in ask.filters), *ask.groups,
                *(link.via for link in statement.links)}
        linked = {c.id: c.name for rule in self.approved.lookups for c in rule.columns}
        for row in found:
            kind = row["kind"]
            if kind == "figure":
                continue
            count = int(row["c"] or 0)
            if kind == "manylink":
                raise refusal("LINK_CARDINALITY")
            member = members[int(row["t"])]
            first, after = member.period_start.date(), member.period_end.date()
            table = self.tables[member.table_id].name
            if kind == "late":
                day = dt.date.fromisoformat(str(row["g0"]))
                if asked(day, day + dt.timedelta(1)):
                    raise refusal("ROWS_REJECTED", count=count, table=table)
                continue
            if not asked(first, after):
                continue
            if kind == "values":
                for index, column_id in enumerate(statement.columns):
                    wrong = int(row[f"e{index}"] or 0)
                    if wrong and (column_id in used or column_id not in names):
                        raise refusal("VALUES_NOT_CONVERTED", count=wrong, column=names.get(column_id, "a correction mark"),
                                      table=table)
                if count:
                    raise refusal("ROWS_REJECTED", count=count, table=table)
            elif kind == "conflict":
                raise refusal("CONFLICTING_ROWS", count=count, table=table)
            elif kind == "repeat":
                raise refusal("REPEATED_ROWS", count=count, table=table)
            elif kind == "unmatched":
                link = statement.links[int(row["g0"])]
                raise refusal("LINK_UNMATCHED", count=count, table=f"{table} ({linked[link.column]})")
            else:
                raise refusal("ROWS_REJECTED", count=count, table=table)

    def _figures(self, found: list, statement: Statement, ask: Ask, asked: Any) -> tuple:
        rows = []
        kind = next((c.type.kind for c in self.approved.map.group.columns if c.id == ask.measure), "")
        for row in found:
            if row["kind"] != "figure":
                continue
            labels = tuple(None if row[f"g{i}"] is None else str(row[f"g{i}"]) for i in range(len(ask.groups)))
            count = int(row["c"] or 0)
            if ask.operation in (gm.ROWS, gm.DIFFERENT):
                value: Any = count
            else:
                if not count:
                    continue
                if kind == "float64":
                    value = float(row["w"])
                    if ask.operation == gm.OP_AVG:
                        value = value / count
                else:
                    value = Decimal(row["v"])
                    if ask.operation == gm.OP_AVG:
                        value = _MEAN.divide(value, Decimal(count))
                    elif kind in ("int", "bool"):
                        value = int(value)
            rows.append((labels, value))
        if not rows and ask.operation not in (gm.ROWS, gm.DIFFERENT):
            raise refusal("NO_DATA")
        if not rows and not ask.groups:
            rows = [((), 0)]
        rows.sort(key=lambda r: tuple("" if label is None else label for label in r[0]))
        if asked is not None:  # None: the engine cuts the top itself
            rows = cg_top(rows, asked.top, lambda r: r[1], asked.low)
        if len(rows) > int(self.setting("result_rows")):
            raise refusal("LIMIT_EXCEEDED")
        return tuple(rows)


def _name(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'
