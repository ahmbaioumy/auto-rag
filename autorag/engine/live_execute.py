"""Guarded request orchestration. Callbacks own map, schema, rights and release validation."""
from __future__ import annotations

import threading
import time
import json
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

from autorag.engine.live_contract import LiveRequest, RefusalCode, refusal


class ServerStatementGate:
    """Process-local serialization until the shared lease implementation is wired in."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def acquire(self, server_id: str, deadline: float, poll_interval: float,
                cancelled: Callable[[], bool]) -> threading.Lock:
        with self._guard:
            lock = self._locks.setdefault(server_id, threading.Lock())
        while time.monotonic() < deadline:
            if cancelled():
                raise refusal(RefusalCode.CANCELLED)
            if lock.acquire(timeout=min(poll_interval, max(0.0, deadline - time.monotonic()))):
                return lock
        raise refusal(RefusalCode.DEADLINE)


_GATE = ServerStatementGate()


def merge_partial_results(partials: Sequence[Sequence[Mapping[str, Any]]], *, shape: str,
                          dimensions: tuple[str, ...], result_row_limit: int,
                          distinct_key_limit: int | None = None,
                          result_scale: int | None = None) -> list[dict[str, Any]]:
    """Join per-database aggregates by dimension values, exchanging keys for distinct counts."""
    if not partials or result_row_limit <= 0:
        raise refusal(RefusalCode.MAP_INVALID)
    if shape not in ("count", "sum", "average", "smallest", "largest", "date_range", "distinct_count"):
        raise refusal(RefusalCode.PLAN_UNSUPPORTED)
    if shape == "distinct_count":
        if distinct_key_limit is None or distinct_key_limit <= 0:
            raise refusal(RefusalCode.MAP_INVALID)
        key_groups: dict[tuple[Any, ...], set[Any]] = {}
        exchanged = 0
        for rows in partials:
            for row in rows:
                exchanged += 1
                if exchanged > distinct_key_limit:
                    raise refusal(RefusalCode.DISTINCT_KEYS_EXCEEDED)
                try:
                    group_key = tuple(row[name] for name in dimensions)
                    distinct_key = row["_key"]
                    if distinct_key is None:
                        raise refusal(RefusalCode.MAP_INVALID)
                    key_groups.setdefault(group_key, set()).add(distinct_key)
                except TypeError as exc:
                    raise refusal(RefusalCode.MAP_INVALID) from exc
        if not dimensions:
            key_groups.setdefault((), set())
        output = [dict(zip(dimensions, key), _value=len(values)) for key, values in key_groups.items()]
    else:
        buckets: dict[tuple[Any, ...], dict[str, Any]] = {}
        if not dimensions:
            buckets[()] = {"_sum": Decimal(0), "_count": 0, "_seen": False, "_value": None,
                           "_minimum": None, "_maximum": None}
        for rows in partials:
            for row in rows:
                try:
                    group_key = tuple(row[name] for name in dimensions)
                    bucket = buckets.setdefault(group_key, {"_sum": Decimal(0), "_count": 0, "_seen": False, "_value": None,
                                                            "_minimum": None, "_maximum": None})
                    if shape == "count":
                        value = row["_value"]
                        if type(value) is not int or value < 0:
                            raise refusal(RefusalCode.MAP_INVALID)
                        bucket["_count"] += value
                    elif shape in ("sum", "average"):
                        raw_total = row["_sum"] if shape == "average" else row["_value"]
                        count = row["_count"] if shape == "average" else 0
                        if shape == "average" and (type(count) is not int or count < 0):
                            raise refusal(RefusalCode.MAP_INVALID)
                        if raw_total is not None:
                            bucket["_sum"] += Decimal(str(raw_total))
                            bucket["_seen"] = True
                        bucket["_count"] += count
                    elif shape in ("smallest", "largest"):
                        value = row["_value"]
                        old = bucket["_value"]
                        if value is not None and (old is None or (shape == "smallest" and value < old)
                                                  or (shape == "largest" and value > old)):
                            bucket["_value"] = value
                    else:
                        low, high = row["_minimum"], row["_maximum"]
                        if low is not None and (bucket["_minimum"] is None or low < bucket["_minimum"]):
                            bucket["_minimum"] = low
                        if high is not None and (bucket["_maximum"] is None or high > bucket["_maximum"]):
                            bucket["_maximum"] = high
                except (KeyError, TypeError, InvalidOperation, ValueError) as exc:
                    if isinstance(exc, LiveRefusal):
                        raise
                    raise refusal(RefusalCode.MAP_INVALID) from exc
        output = []
        for key, bucket in buckets.items():
            row = dict(zip(dimensions, key))
            if shape == "count":
                row["_value"] = bucket["_count"]
            elif shape == "sum":
                row["_value"] = bucket["_sum"] if bucket["_seen"] else None
            elif shape == "average":
                if result_scale is None or result_scale < 0:
                    raise refusal(RefusalCode.MAP_INVALID)
                if bucket["_count"]:
                    with localcontext() as context:
                        context.prec = len(bucket["_sum"].as_tuple().digits) + len(str(bucket["_count"])) + result_scale + 2
                        mean = (bucket["_sum"] / bucket["_count"]).quantize(Decimal(1).scaleb(-result_scale))
                    row["_value"] = format(mean, f".{result_scale}f")
                else:
                    row["_value"] = None
            elif shape in ("smallest", "largest"):
                row["_value"] = bucket["_value"]
            else:
                row["_minimum"], row["_maximum"] = bucket["_minimum"], bucket["_maximum"]
            output.append(row)
    if len(output) > result_row_limit:
        raise refusal(RefusalCode.LIMIT_EXCEEDED)
    return output


def execute_one(request: LiveRequest, connector: Any, server_id: str, compiled: Any, *,
                check_before: Callable[[LiveRequest], None], check_before_release: Callable[[LiveRequest], None],
                cancelled: Callable[[], bool], deadline_seconds: float,
                result_limit: int | None = None,
                result_limit_code: RefusalCode = RefusalCode.LIMIT_EXCEEDED) -> list[Mapping[str, Any]]:
    """Run one bounded statement; no raw values are written to logs here."""
    deadline = time.monotonic() + min(deadline_seconds, request.deadline_seconds)
    check_before(request)
    is_cancelled = lambda: cancelled() or bool(getattr(request.cancellation, "is_set", lambda: False)())
    if is_cancelled():
        raise refusal(RefusalCode.CANCELLED)
    gate = _GATE.acquire(server_id, deadline, request.cancellation_poll_seconds, is_cancelled)
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise refusal(RefusalCode.DEADLINE)
        rows = connector.execute_query(compiled.sql, compiled.parameters, deadline=deadline)
        if is_cancelled():
            raise refusal(RefusalCode.CANCELLED)
        diagnostic_columns = tuple(getattr(compiled, "diagnostics", ()))
        for row in rows:
            for column in diagnostic_columns:
                if column not in row:
                    raise refusal(RefusalCode.MAP_INVALID)
                value = row[column]
                if value is not None and value > 0:
                    raise refusal(RefusalCode.CONVERSION_FAILED)
        check_before_release(request)
        if time.monotonic() >= deadline:
            raise refusal(RefusalCode.DEADLINE)
        results = [row for row in rows if row.get("_result_present") is not None]
        if len(results) > (result_limit if result_limit is not None else request.result_rows):
            raise refusal(result_limit_code)
        internal = set(diagnostic_columns) | {"_result_present", "_issue_marker"}
        released = [{key: value for key, value in row.items() if key not in internal} for row in results]
        encoded_size = sum(len(json.dumps(row, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8"))
                           for row in released)
        if encoded_size > request.received_bytes:
            raise refusal(RefusalCode.LIMIT_EXCEEDED)
        return released
    finally:
        gate.release()


def execute_many(request: LiveRequest, sources: Sequence[tuple[str, Any, Any]], *,
                 check_before: Callable[[LiveRequest], None],
                 check_before_release: Callable[[LiveRequest], None],
                 cancelled: Callable[[], bool], deadline_seconds: float) -> list[dict[str, Any]]:
    """Execute one statement per source in sequence, then merge only complete partial results."""
    if not sources:
        raise refusal(RefusalCode.MAP_INVALID)
    overall_deadline = time.monotonic() + min(deadline_seconds, request.deadline_seconds)
    partials: list[list[Mapping[str, Any]]] = []
    for server_id, connector, compiled in sources:
        remaining = overall_deadline - time.monotonic()
        if remaining <= 0:
            raise refusal(RefusalCode.DEADLINE)
        result_limit = request.result_rows
        result_limit_code = RefusalCode.LIMIT_EXCEEDED
        if request.plan.shape == "distinct_count":
            keys_seen = sum(len(rows) for rows in partials)
            result_limit = max(1, request.distinct_keys - keys_seen)
            result_limit_code = RefusalCode.DISTINCT_KEYS_EXCEEDED
        source_rows = execute_one(request, connector, server_id, compiled,
                                  check_before=check_before,
                                  check_before_release=check_before_release,
                                  cancelled=cancelled, deadline_seconds=remaining,
                                  result_limit=result_limit, result_limit_code=result_limit_code)
        if request.plan.shape == "distinct_count" and len(source_rows) > request.distinct_keys - sum(len(rows) for rows in partials):
            raise refusal(RefusalCode.DISTINCT_KEYS_EXCEEDED)
        partials.append(source_rows)
        received_rows = sum(len(rows) for rows in partials)
        received_bytes = sum(len(json.dumps(row, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8"))
                             for rows in partials for row in rows)
        if received_rows > request.transferred_rows or received_bytes > request.received_bytes:
            raise refusal(RefusalCode.LIMIT_EXCEEDED)
    plan = request.plan
    merged = merge_partial_results(
        partials,
        shape=plan.shape,
        dimensions=tuple(getattr(plan, "dimensions", ())),
        result_row_limit=request.result_rows,
        distinct_key_limit=request.distinct_keys if plan.shape == "distinct_count" else None,
        result_scale=getattr(plan, "result_scale", None),
    )
    is_cancelled = lambda: cancelled() or bool(getattr(request.cancellation, "is_set", lambda: False)())
    if is_cancelled():
        raise refusal(RefusalCode.CANCELLED)
    check_before_release(request)
    if time.monotonic() >= overall_deadline:
        raise refusal(RefusalCode.DEADLINE)
    return merged

