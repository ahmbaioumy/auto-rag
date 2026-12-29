"""Single refresh coordinator with serialized runs and explicit phase/checkpoint boundaries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, ContextManager, Iterable


PHASES = ("inventory", "capture", "compare", "reconcile", "index")


class IncompleteSourceError(RuntimeError):
    def __init__(self, source_id: str) -> None:
        self.source_id = source_id
        super().__init__("incomplete_refresh_source")


def require_complete_capture(capture: Any) -> Any:
    """Reject incomplete captures before comparison so an unavailable source cannot become mass deletions."""
    completeness = getattr(capture, "completeness", None)
    if getattr(completeness, "value", completeness) != "complete":
        raise IncompleteSourceError(str(getattr(capture, "source_id", "unknown_source")))
    return capture


@dataclass(frozen=True)
class RunResult:
    run_id: str
    trigger: str
    source_id: str
    completed: tuple[str, ...]
    failed_phase: str | None
    message_id: str
    failure_reason: str | None
    valid_data_time: datetime | None
    next_attempt: datetime | None
    rows_read: int
    bytes_read: int
    published: bool


def journal_checkpoint(journal: Any, run_id: str, input_hash: str,
                       encode: Callable[[Any], str]) -> Callable[[str, Any], str]:
    """Persist each completed phase and encoded candidate through BuildJournal's transactional unit checkpoint."""
    journal.create_run(run_id, input_hash)

    def save(phase: str, state: Any) -> str:
        return journal.checkpoint_unit(f"{run_id}:{phase}", run_id, "refresh", input_hash, encode(state))

    return save


def latest_checkpoint(journal: Any, run_id: str, input_hash: str,
                      decode: Callable[[str], Any]) -> tuple[str, Any] | None:
    """Load the last completed phase only when its source/dependency input hash still matches."""
    for phase in reversed(PHASES):
        output = journal.unit_output(f"{run_id}:{phase}", input_hash)
        if output is not None:
            return phase, decode(output)
    return None


class UpdateCoordinator:
    """Calls phases in order, records row progress, checkpoints valid work, then commits publication once."""

    def __init__(self, phases: Iterable[tuple[str, Callable[[Any, Callable[[int, int], None]], Any]]],
                 publish: Callable[[Any], Any], checkpoint: Callable[[str, Any], Any],
                 run_guard: Callable[[], ContextManager[Any]]) -> None:
        self.phases = tuple(phases)
        if tuple(name for name, _ in self.phases) != PHASES:
            raise ValueError("refresh_phase_contract")
        self.publish = publish
        self.checkpoint = checkpoint
        self._run_guard = run_guard

    def run(self, trigger: str, state: Any, *, source_id: str, last_valid_time: datetime | None,
            run_id: str, stop: Callable[[], bool] | None = None,
            last_completed_phase: str | None = None, next_attempt: datetime | None = None,
            progress: Callable[[str, int, int], Any] | None = None) -> RunResult:
        if last_completed_phase is not None and last_completed_phase not in PHASES:
            raise ValueError("unknown_refresh_checkpoint")
        completed = list(PHASES[:PHASES.index(last_completed_phase) + 1]) if last_completed_phase else []
        rows_read = bytes_read = 0
        with self._run_guard():
            resume = last_completed_phase is None
            for name, phase in self.phases:
                if not resume:
                    if name == last_completed_phase:
                        resume = True
                    continue
                if stop is not None and stop():
                    return RunResult(run_id, trigger, source_id, tuple(completed), name,
                                     "UI-SOURCE-BUILD-STOPPED", None, last_valid_time, next_attempt,
                                     rows_read, bytes_read, False)

                def report_progress(row_delta: int, byte_delta: int) -> None:
                    nonlocal rows_read, bytes_read
                    if row_delta < 0 or byte_delta < 0:
                        raise ValueError("negative_refresh_progress")
                    rows_read += row_delta
                    bytes_read += byte_delta
                    if progress is not None:
                        progress(name, rows_read, bytes_read)

                try:
                    state = phase(state, report_progress)
                    self.checkpoint(name, state)
                    completed.append(name)
                except Exception as exc:
                    return RunResult(run_id, trigger, source_id, tuple(completed), name,
                                     "UI-ADMIN-UPDATE-ERROR", _failure_reason(exc), last_valid_time,
                                     next_attempt, rows_read, bytes_read, False)
            if stop is not None and stop():
                return RunResult(run_id, trigger, source_id, tuple(completed), "publish",
                                 "UI-SOURCE-BUILD-STOPPED", "stopped", last_valid_time,
                                 next_attempt, rows_read, bytes_read, False)
            try:
                self.publish(state)
            except Exception as exc:
                return RunResult(run_id, trigger, source_id, tuple(completed), "publish",
                                 "UI-ADMIN-UPDATE-ERROR", _failure_reason(exc), last_valid_time,
                                 next_attempt, rows_read, bytes_read, False)
            return RunResult(run_id, trigger, source_id, tuple(completed), None, "UI-ADMIN-UPDATE-OK", None,
                             last_valid_time, next_attempt, rows_read, bytes_read, True)


def _failure_reason(error: Exception) -> str:
    """Return a stable reason code without exposing exception class names to the user."""
    import errno

    if isinstance(error, IncompleteSourceError):
        return "source_unavailable"
    if isinstance(error, OSError) and error.errno == errno.ENOSPC:
        return "disk_full"
    if isinstance(error, (ConnectionError, TimeoutError)):
        return "source_unavailable"
    return "update_failed"
