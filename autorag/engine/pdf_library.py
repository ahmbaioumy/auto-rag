"""Offline PDF index build primitives for the isolated document worker."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import contextlib
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from autorag.engine import doc_index, doc_ingest
from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.sensitive import build_policy
from autorag.engine.doc_ingest import refuse

_WORD = re.compile(r"\w+")


@dataclass(frozen=True)
class PdfSelection:
    """The one PDF source the administrator saved: its right on the rights page and the ticked files."""

    resource: str
    label: str
    paths: frozenset[Path]


def pdf_selection(store_root: Path, svc: ConfigService) -> PdfSelection | None:
    """The saved folder and files (the build state the sources page writes), or None. The resource id is bound to the folder:
    another folder is another right, denied until the administrator ticks it."""
    from autorag.engine import knowledge_build

    try:
        state = json.loads((Path(store_root) / knowledge_build.BUILD_STATE_FILE).read_text(encoding="utf-8"))
        folder = str(state.get("pdf_folder") or "")
        names = [str(name) for name in state.get("pdf_files") or []]
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    if not folder or not names:
        return None
    mark = hashlib.sha256(folder.casefold().encode("utf-8")).hexdigest()
    return PdfSelection("pdf-files/" + mark, svc.get_message("UI-PDF-RESOURCE", folder=Path(folder).name or folder),
                        frozenset((Path(folder) / name).resolve(strict=False) for name in names))


def pdf_index_path(data_root: Path, svc: ConfigService) -> Path:
    """<app data>/<folder>/<file>. The index has its own folder: it is the only place the PDF worker may write."""
    parts = [str(svc.engine_setting("sources_admin", key)) for key in ("pdf_index_folder_name", "pdf_index_file_name")]
    if any(Path(part).name != part for part in parts):
        refuse(svc, "MSG-DOC-12", reason="pdf_index_path")
    return Path(data_root) / parts[0] / parts[1]


def build_pdf_index(
    paths: Sequence[Path],
    *,
    index_path: Path,
    config: EngineConfig,
    svc: ConfigService,
    folder: str,
) -> dict[str, list[str]]:
    """Build a complete replacement index; the caller is the AppContainer worker.

    The published database changes only after every readable selected PDF has been
    extracted, gated, cut and indexed. Missing or unreadable files are reported and
    omitted, so a deleted selection cannot remain searchable after the next build.
    """
    target = Path(index_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=target.name, suffix=".tmp", dir=str(target.parent))
    os.close(fd)
    temp_path = Path(temp_name)
    index: doc_index.DocIndex | None = None
    indexed: list[str] = []
    warnings: list[str] = []
    policy = build_policy(config, svc)
    try:
        index = doc_index.DocIndex(temp_path, svc=svc)
        for raw_path in sorted((Path(path) for path in paths), key=lambda item: item.name.casefold()):
            path = raw_path.resolve(strict=False)
            if not path.is_file():
                warnings.append(svc.get_message("MSG-DOC-18", name=path.name))
                continue
            try:
                doc = doc_ingest.extract_document(path, config=config, svc=svc)
                gated = doc_ingest.gate_extracted_document(
                    doc, gate=policy.mask_text, policy=policy, svc=svc
                )
                doc_id = hashlib.sha256(str(path).casefold().encode("utf-8")).hexdigest()
                cut = doc_ingest.cut_passages_and_pieces(
                    gated, doc_id=doc_id, folder=folder, config=config, svc=svc
                )
                index.add_passages_and_pieces(
                    cut, config=config, source_path=str(path), content_hash=doc.raw_sha256
                )
                indexed.append(path.name)
            except doc_ingest.DocRefusal as exc:
                warnings.append(svc.get_message("MSG-PDF-NO-TEXT", name=path.name)
                                if exc.message_id == "MSG-DOC-02" else str(exc))
        index.close()
        index = None
        os.replace(temp_path, target)
        return {"indexed": indexed, "warnings": warnings}
    finally:
        if index is not None:
            index.close()
        if temp_path.exists():
            temp_path.unlink()


def run_pdf_worker(
    paths: Sequence[Path],
    *,
    index_path: Path,
    svc: ConfigService,
    folder: str,
) -> dict[str, list[str]]:
    """Run the PDF index builder under the existing zero-capability AppContainer."""
    from autorag.engine.appcontainer_worker import launch_worker

    target = Path(index_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    svc.load()  # the full check of the settings, here: the worker cannot repeat its folder part
    child = Path(__file__).resolve().parents[1] / "pdf_worker_child.py"
    package_root = child.resolve().parents[1]
    input_dirs = {Path(path).resolve(strict=False).parent for path in paths}
    settings_path = svc.user_config_path
    if settings_path is not None and Path(settings_path).is_file():
        # a copy in the worker's own folder: the worker never gets a right on the app data folder (accounts, keys, audit)
        settings_path = Path(shutil.copyfile(settings_path, target.parent / "worker-settings.yaml"))
    else:
        settings_path = None
    worker = launch_worker(
        executable=Path(sys.executable),
        args=["-B", "-u", str(child)],
        runtime_dirs=[Path(sys.executable).resolve().parent, package_root],
        model_dirs=[],
        input_dirs=sorted(input_dirs, key=lambda path: str(path).casefold()),
        work_dir=target.parent,
        svc=svc,
    )
    try:
        worker.write_line(json.dumps({
            "files": [str(Path(path).resolve(strict=False)) for path in paths],
            "index_path": str(target),
            "settings_path": str(settings_path) if settings_path is not None else None,
            "folder": folder,
        }, ensure_ascii=False))
        response = json.loads(worker.read_line(timeout_sec=float(svc.engine_setting("sources_admin", "pdf_worker_timeout_sec"))))
        exit_code = worker.wait(timeout_sec=float(svc.engine_setting("sources_admin", "pdf_worker_timeout_sec")))
        if exit_code != 0 or not isinstance(response, dict) or response.get("ok") is not True:
            refuse(svc, "MSG-DOC-12", reason=str(response.get("reason", "pdf_worker_failed")) if isinstance(response, dict) else "pdf_worker_failed")
        return {"indexed": [str(name) for name in response.get("indexed", [])],
                "warnings": [str(warning) for warning in response.get("warnings", [])]}
    finally:
        report = worker.teardown()
        if report.get("relaunch_blocked") or report.get("remaining_acl_sids") or report.get("cleanup_errors"):
            refuse(svc, "MSG-DOC-12", reason="pdf_worker_cleanup_failed")


def search_pdf_passages(
    index_path: Path,
    query: str,
    *,
    svc: ConfigService,
    principal: doc_index.Principal,
) -> list[doc_index.ParentHit]:
    """Readable PDF passages that hold enough of the question's meaningful words, the fullest match first (ties: index order).
    The share is what "good enough" means: a passage that only shares words like "the" or "is" is never shown."""
    target = Path(index_path)
    if not target.is_file():
        return []
    limit = int(svc.engine_setting("sources_admin", "pdf_passage_limit"))
    share = float(svc.engine_setting("doc_retrieval", "pdf_search_min_word_share"))
    ignored = {str(word).casefold() for word in svc.engine_setting("doc_retrieval", "pdf_search_ignore_words")}

    def words(text: str) -> set[str]:
        found = (word.casefold() for word in _WORD.findall(text))
        return {word[:-1] if len(word) > 3 and word.endswith("s") else word for word in found if word not in ignored}

    asked = words(query)
    if not asked:
        return []
    index = doc_index.DocIndex(target, svc=svc)
    try:
        pool = int(svc.engine_setting("doc_retrieval", "pdf_search_pool"))
        found = index.grouped_search(query, principal, limit=pool)
    finally:
        index.close()
    ranked = sorted(((len(asked & words(hit.text)) / len(asked), hit) for hit in found), key=lambda item: -item[0])
    return [hit for value, hit in ranked if value >= share][:limit]


class PdfDailyUpdater:
    """Use the app's configured refresh schedule to rebuild the saved PDF selection."""

    def __init__(self, *, store: Any, config_service: ConfigService, data_root: Path) -> None:
        from datetime import timedelta
        from autorag.engine.app_update import UpdateSupervisor
        from autorag.engine.refresh_scheduler import Schedule

        self.store = store
        self.config_service = config_service
        self.data_root = Path(data_root)
        schedule = Schedule.from_config(config_service.load())
        self._supervisor = UpdateSupervisor(
            self._run,
            daily_time=schedule.daily_time,
            schedule=schedule,
            poll_seconds=float(config_service.engine_setting("update", "poll_wait_seconds")),
            stop_join_seconds=float(config_service.engine_setting("update", "stop_join_seconds")),
            retry_base_seconds=int(timedelta(minutes=int(config_service.engine_setting(
                "update", "retry_base_wait_minutes"))).total_seconds()),
            max_attempts_per_day=int(config_service.engine_setting("update", "retry_max_tries_per_day")),
        )

    def start(self) -> None:
        self._supervisor.start(startup_due=True)

    def stop(self) -> None:
        self._supervisor.stop()

    def update_once(self) -> bool:
        return bool(self._run("by_hand", lambda: False))

    def _run(self, _trigger: str, cancelled: Any) -> bool:
        from autorag.engine import knowledge_build

        if cancelled():
            return False
        with self.store.coordination_lock():
            state_path = Path(self.store.root) / knowledge_build.BUILD_STATE_FILE
            try:
                state = json.loads(state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return True
            folder = str(state.get("pdf_folder") or "") if isinstance(state, dict) else ""
            names = state.get("pdf_files", []) if isinstance(state, dict) else []
            if not folder or not isinstance(names, list) or not names:
                return True
            if any(Path(str(name)).name != str(name) for name in names):
                return False
            result = run_pdf_worker(
                [Path(folder) / str(name) for name in names],
                index_path=pdf_index_path(self.data_root, self.config_service),
                svc=self.config_service,
                folder=Path(folder).name,
            )
            state["pdf_indexed"] = result["indexed"]
            state["pdf_warnings"] = result["warnings"]
            fd, temp_name = tempfile.mkstemp(prefix=state_path.name, suffix=".tmp", dir=str(state_path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(state, handle, ensure_ascii=False)
                os.replace(temp_name, state_path)
            except Exception:
                with contextlib.suppress(OSError):
                    os.unlink(temp_name)
                raise
            return True


__all__ = ["PdfDailyUpdater", "PdfSelection", "build_pdf_index", "pdf_index_path", "pdf_selection", "run_pdf_worker", "search_pdf_passages"]
