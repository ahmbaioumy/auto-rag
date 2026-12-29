"""Connect app update triggers to the production refresh and generation publisher."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Sequence


def update_layer(service: Any, *, trigger: str, cancelled: Callable[[], bool],
                 files: Sequence[str | Path] = ()) -> Any:
    """Run the app's real source capture, reconcile, and atomic generation publication path.

    Settings-page, daily, and startup runs all enter through AppUpdateService._run. The service's runner is the
    production reader; RefreshScheduler owns the active-generation transaction and leaves it live on failure/Stop.
    File ingestion remains owned by the app's configured file updater, which is called by AppUpdateService separately.
    """
    if files:
        raise ValueError()
    schedule = service.supervisor.schedule
    source = service.source
    if source is None or service.runner is None:
        return False
    if service.store.active_generation() is None:
        from autorag.engine import knowledge_build as kb

        if not kb.local_storage_consent_recorded(service.store):
            return False
    service._apply_pending()
    with source.network():
        return service.scheduler.run_refresh(
            source.source_id,
            service.runner,
            trigger=trigger,
            daily_time=schedule.daily_time,
            cancelled=cancelled,
            after_publish=service._offer_new_columns,
            schedule=schedule,
        )
