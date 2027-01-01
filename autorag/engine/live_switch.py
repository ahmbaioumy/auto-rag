"""The admin's one switch `answer.live_source` for the published layer: where the figures of one calculation come from.

ON: the plan the engine is about to run on the layer runs in the source instead (`live_execute`). Everything before and
after it (reading, rights, notes, release) is the engine's own. A source that cannot be read live stays on the layer and
the answer says so. What cannot be calculated live is refused: the copy is never read in its place."""
from __future__ import annotations

import datetime as dt
import json
import logging
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from autorag.engine import build_run
from autorag.engine import generated_measures as gm
from autorag.engine import layer_publish
from autorag.engine.egress_guard import EgressBlockedError
from autorag.engine.live_contract import LivePlace, LiveRefusal, refusal
from autorag.engine.live_execute import LiveCalculator
from autorag.engine.live_sql import Ask
from autorag.engine.source_registry import SourceRegistry

OFF, LIVE, LAYER_ONLY = "layer", "live", "layer_only"
_LOG = logging.getLogger(__name__)
_SQL_SERVER = ("sql_server", "sqlserver", "mssql")


def readable_live(entry: Any) -> bool:
    """Only an SQL Server source is calculated in the source; a file (SQLite, Excel, CSV) is not."""
    return str(entry.get("dialect") or "").casefold() in _SQL_SERVER


def not_live(config: Any) -> list[str]:
    """The configured data sources that cannot be read live, by name."""
    return [str(entry.get("id") or entry.get("name") or entry.get("database"))
            for entry in config.get("sources.sql_connections") or () if not readable_live(entry)]


class LiveSwitch:
    """`sources`: the KnowledgeSources of the configured databases, read as the daily update reads them."""

    def __init__(self, data_root: Path, *, svc: Any, store: Any, sources: Callable[[], Sequence[Any]],
                 clock: Callable[[], dt.datetime] | None = None) -> None:
        self.root, self.svc, self.store, self.sources = Path(data_root), svc, store, sources
        self.clock = clock or (lambda: dt.datetime.now().astimezone())
        self._lock = threading.Lock()
        self._held: tuple[str, tuple, tuple] | None = None  # (published map, maps, packages)
        self._running: dict[str, set[threading.Event]] = {}  # the live queries under way, by who asked

    def stop(self, principal: str) -> int:
        """The person pressed Stop (or left the page): their running live queries end. How many there were."""
        with self._lock:
            events = tuple(self._running.get(principal, ()))
        for event in events:
            event.set()
        return len(events)

    def _entries(self) -> dict[str, Any]:
        config = self.svc.load()
        return {str(e.get("id") or e.get("name") or e.get("database")): e
                for e in config.get("sources.sql_connections") or ()}

    def server_off(self) -> bool:
        """The published layer holds data of an SQL Server source while the admin's SQL Server switch is off."""
        from autorag.engine.app_sources import server_switched_off

        if not server_switched_off(self.svc.load()):
            return False
        record = layer_publish.served_record(self.store)
        if record is None:
            return False
        used = self._used(record)
        entries = self._entries()
        # a source that was removed from the settings may have been a server: refused as well
        return any(n not in entries or readable_live(entries[n]) for n in used)

    def mode(self) -> str:
        """Read for every calculation: a change of the switch needs no restart and no new Build."""
        if self.svc.engine_setting("answer", "live_source") != "on":
            return OFF
        record = layer_publish.served_record(self.store)
        if record is None:
            return OFF
        entries, used = self._entries(), self._used(record)
        return LIVE if used and all(n in entries and readable_live(entries[n]) for n in used) else LAYER_ONLY

    def _used(self, record: Any) -> list[str]:
        """The sources of the published layer; a Build that is not published yet has no say in them."""
        if record["source_id"] != layer_publish.LAYER:
            return [record["source_id"]]
        if record.get("sources"):
            return record["sources"]
        run = build_run.file_of(self.root, self.svc, "run_file")  # a publication of before
        return json.loads(run.read_text(encoding="utf-8"))["sources"] if run.is_file() else []

    def _published(self) -> tuple[tuple, tuple]:
        record = layer_publish.served_record(self.store)
        with self._lock:
            if self._held is None or self._held[0] != record["map"]:
                found = layer_publish.published_maps(self.store)
                if found is not None:
                    maps, packages = found
                else:  # a publication of before kept no maps
                    _outcome, packages, maps = build_run.approve_all(self.root, self.svc)
                    maps = build_run.prepared(build_run.file_of(self.root, self.svc, "ready_file"), maps)
                if not maps or build_run.combined_hash(maps) != record["map"]:
                    raise refusal("SOURCE_CHANGED", what="the data was built again and is not published yet")
                self._held = (record["map"], maps, packages)
            return self._held[1], self._held[2]

    def _map(self, table: str) -> tuple[Any, tuple]:
        maps, packages = self._published()
        for one in maps:
            if str(one.table_name).casefold() == table.casefold():
                return one, packages
        raise refusal("MAP_INVALID")

    def coverage(self, table: str) -> tuple[dt.date, dt.date]:
        """(first day, last day) of the approved lists: the periods a split over time walks through."""
        approved, _packages = self._map(table)
        members = [m for m in approved.map.group.members if m.state == "approved" and m.period_start is not None]
        if not members:
            raise refusal("MAP_INVALID")
        return (min(m.period_start for m in members).date(),
                max(m.period_end for m in members).date() - dt.timedelta(days=1))

    def _places(self) -> dict[str, LivePlace]:
        registry = SourceRegistry(build_run.file_of(self.root, self.svc, "registry_file"))
        entries, found = self._entries(), {}
        for source in self.sources():
            entry = entries.get(source.source_id)
            if entry is None or not readable_live(entry):
                continue
            found[registry.get_id("source", (source.source_id, source.source_id))] = LivePlace(
                source, str(entry["database"]),
                f"{entry.get('server')}:{entry.get('port')}:{entry.get('username')}".casefold())
        return found

    def figures(self, *, table: str, operation: str, measure: str, filters: Sequence[tuple[str, str, str]],
                groups: Sequence[str], period: tuple[dt.date, dt.date] | None, date_column: str = "",
                stop: threading.Event | None = None,
                principal: str = "") -> tuple[list[tuple[tuple[str | None, ...], Any]], bool, dt.datetime]:
        """(rows as (labels, value), all from one moment, the time read). Names are the columns of the published table.
        LiveRefusal = no figure."""
        stop = stop or threading.Event()
        with self._lock:
            self._running.setdefault(principal, set()).add(stop)
        try:
            approved, packages = self._map(table)
            ids = {str(c.name): c.id for c in approved.map.group.columns}
            ids.update({c.name: c.id for rule in approved.lookups for c in rule.columns})

            def column_id(name: str) -> str:
                if name not in ids:
                    raise refusal("PLAN_UNSUPPORTED")
                return ids[name]

            if date_column and column_id(date_column) != approved.map.period_binding.canonical_date_column_id:
                raise refusal("PLAN_UNSUPPORTED")
            ask = Ask(operation, "" if operation == gm.ROWS else column_id(measure),
                      tuple((column_id(c), op, value) for c, op, value in filters),
                      tuple(column_id(g) for g in groups), *(period or (None, None)))
            live = LiveCalculator(None, approved, packages, self._places(), svc=self.svc, moving_data_accepted=True)
            rows, snapshot = live.run(ask, stop)
            return rows, snapshot, self.clock()
        except (LiveRefusal, EgressBlockedError):
            raise
        except build_run.RunError as exc:
            _LOG.error("live_map_unreadable reason=%s", exc)
            raise refusal("MAP_INVALID") from exc
        except Exception as exc:  # no figure and never the copy; the log keeps the kind of failure
            _LOG.error("live_failed error_type=%s", type(exc).__name__, exc_info=True)
            raise refusal("SOURCE_UNAVAILABLE") from exc
        finally:
            with self._lock:
                left = self._running.get(principal, set())
                left.discard(stop)
                if not left:
                    self._running.pop(principal, None)

    @staticmethod
    def moment(value: str | dt.datetime, today: dt.date | None = None) -> str:
        """"14:32" for a reading of now, "30 Dec 07:00" for the layer."""
        if isinstance(value, dt.datetime):
            return value.strftime("%H:%M")
        try:
            found = dt.datetime.fromisoformat(value)
        except ValueError:
            return value
        return (found.astimezone() if found.tzinfo else found).strftime("%d %b %H:%M")
