"""Sequential resumable model runner for bounded Build units."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Callable, Protocol, Sequence

@dataclass(frozen=True)
class RunnerSetting:
    name: str
    default: int
    recommended: int
    allowed_range: str
    topic: str
    help_text: str

MAX_NO_PROGRESS = RunnerSetting("max_no_progress", 2, 2, "positive integer", "build_runner", "Repeated replies that make no continuation progress before the unit is refused.")

class ModelFailure(RuntimeError):
    def __init__(self, reason: str): self.reason = reason; super().__init__(reason)
class Model(Protocol):
    def complete(self, instruction: str, evidence: str, schema: object, limits: object) -> str | "ModelReply": ...
@dataclass(frozen=True)
class ModelReply:
    text: str
    usage: object | None = None
@dataclass(frozen=True)
class UnitPlan:
    id: str
    kind: str
    instruction: str
    evidence: str
    schema: object
    limits: object
@dataclass(frozen=True)
class UnitResult:
    value: object
    calls: int
    continuation: tuple[str, ...]

@dataclass(frozen=True)
class Progress:
    total: int
    pending: int
    running: int
    succeeded: int
    blocked: int
    failed: int
    cancelled: int

class HandlerRegistry:
    def __init__(self): self._handlers: dict[str, Callable[..., Any]] = {}
    def register(self, kind: str, handler: Callable[..., Any]) -> None:
        if kind in self._handlers: raise ValueError("handler_already_registered")
        self._handlers[kind] = handler
    def handler(self, kind: str) -> Callable[..., Any]:
        try: return self._handlers[kind]
        except KeyError as exc: raise ModelFailure("unit_handler_missing") from exc

def progress(units: Sequence[object]) -> Progress:
    states = tuple(getattr(unit, "state") for unit in units)
    return Progress(len(states), states.count("pending"), states.count("running"), states.count("succeeded"), states.count("blocked"), states.count("failed"), states.count("cancelled"))

def plan_units(packages: Sequence[object], scope: Sequence[str], run_id: str) -> tuple[object, ...]:
    from autorag.engine.build_contract import WorkUnit
    from autorag.engine.source_package import Envelope, package_hash
    allowed = set(scope)
    units = []
    for package in sorted(packages, key=lambda item: str(getattr(item, "package_id"))):
        if not isinstance(package, Envelope) or package_hash(package) != package.package_hash: raise ValueError("invalid_source_package")
        resource_id = str(getattr(package, "resource_id"))
        if allowed and resource_id not in allowed: continue
        kind = {"TABLE": "READ_TABLE", "TEXT": "READ_TEXT"}.get(str(getattr(package, "payload_kind")))
        if kind is None: continue
        part = getattr(package, "part")
        units.append(WorkUnit(id=f"{getattr(package, 'package_id')}:{kind}:{part.index}", run_id=run_id, kind=kind,
                              input_hash=getattr(package, "package_hash"), dependency_ids=(), subject_ids=(resource_id,),
                              slice_ids=(f"{part.assembly_id}:{part.index}",), state="pending", attempts=0,
                              output_hash=None, error_code=None, started_at=None, finished_at=None))
    return tuple(units)

class BuildRunner:
    def __init__(self, model: Model, parse: Callable[[str], Any], validator: Callable[[Any], Any], max_no_progress: int):
        if max_no_progress < 1: raise ValueError("max_no_progress_must_be_positive")
        self.model, self.parse, self.validator = model, parse, validator
        self.max_no_progress = max_no_progress
        self._no_progress: dict[str, int] = {}
        self._cancelled = False
    def cancel(self) -> None:
        self._cancelled = True
        cancel = getattr(self.model, "cancel", None)
        if callable(cancel): cancel()
    def _complete(self, unit: UnitPlan) -> str:
        response = self.model.complete(unit.instruction, unit.evidence, unit.schema, unit.limits)
        return response.text if isinstance(response, ModelReply) else response
    def run(self, unit: UnitPlan, retry_scheduled: bool = False, remaining: tuple[str, ...] = ()) -> UnitResult:
        if self._cancelled: raise ModelFailure("cancelled")
        calls = 0
        while True:
            if self._cancelled: raise ModelFailure("cancelled")
            try:
                text = self._complete(unit)
                calls += 1
            except ModelFailure:
                if not retry_scheduled: raise
                retry_scheduled = False
                continue
            try:
                value = self.validator(self.parse(text))
                break
            except (ValueError, TypeError, KeyError):
                if calls > 1: raise ModelFailure("malformed_reply_after_repair")
                repair = UnitPlan(unit.id, unit.kind, unit.instruction + "\nReturn a corrected response matching the schema.", unit.evidence, unit.schema, unit.limits)
                text = self._complete(repair)
                calls += 1
                try: value = self.validator(self.parse(text))
                except (ValueError, TypeError, KeyError) as exc: raise ModelFailure("malformed_reply_after_repair") from exc
                break
        next_remaining = tuple(getattr(value, "remaining", ()))
        if next_remaining and next_remaining == remaining:
            self._no_progress[unit.id] = self._no_progress.get(unit.id, 0) + 1
            if self._no_progress[unit.id] >= self.max_no_progress: raise ModelFailure("MODEL_INCOMPLETE")
        else:
            self._no_progress[unit.id] = 0
        return UnitResult(value, calls, next_remaining)

    def run_remaining(self, first: UnitPlan, make_slice: Callable[[tuple[str, ...]], UnitPlan], retry_scheduled: bool = False) -> tuple[UnitResult, ...]:
        results = []
        plan = first
        remaining: tuple[str, ...] = ()
        while True:
            result = self.run(plan, retry_scheduled=retry_scheduled, remaining=remaining)
            results.append(result)
            remaining = result.continuation
            if not remaining: return tuple(results)
            plan = make_slice(remaining)
