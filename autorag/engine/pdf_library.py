"""Offline PDF index build primitives for the isolated document worker."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import tempfile
import contextlib
import re
import shutil
import sqlite3
from dataclasses import dataclass
from types import SimpleNamespace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from autorag.engine import doc_index, doc_ingest
from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.sensitive import build_policy
from autorag.engine.doc_ingest import refuse

_WORD = re.compile(r"\w+")
_LOG = logging.getLogger("autorag.pdf")
_STAMPS = "pdf_file_stamps"  # in the index itself, so it is replaced together with the text it belongs to
STATE_KEYS = ("pdf_indexed", "pdf_warnings", "pdf_built_at", "pdf_update_failed")


_NO_TEXT = ("MSG-DOC-02", "UI-SOURCE-OCR-PAGE-UNREADABLE")  # no page of the file gave any text


@dataclass(frozen=True)
class PdfSelection:
    """The one PDF source the administrator saved: its right on the rights page and the ticked files."""

    resource: str
    label: str
    paths: frozenset[Path]
    problem: str = ""  # why there is nothing to search: CANNOT_READ, NOTHING_READ or ""


CANNOT_READ, NOTHING_READ = "UI-PDF-CANNOT-READ", "UI-PDF-NOTHING-READ"
_NO_READER = "No module named"  # Python's own words in the reader's report: a part of this installation is missing


def _problem(state: dict[str, Any]) -> str:
    """What the last reading left: no document at all, and whether because this installation cannot read PDF files."""
    if state.get("pdf_indexed"):
        return ""
    if _NO_READER in json.dumps([state.get("pdf_warnings"), state.get("reason")]):
        return CANNOT_READ
    return NOTHING_READ if "pdf_indexed" in state else ""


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
    return PdfSelection(pdf_resource(folder), svc.get_message("UI-PDF-RESOURCE", folder=Path(folder).name or folder),
                        frozenset((Path(folder) / name).resolve(strict=False) for name in names), _problem(state))


def only_pdf(names: Sequence[Any], svc: ConfigService) -> list[str]:
    """The PDF files among the chosen files: the others are read at Build, not by the PDF reading."""
    ending = str(svc.engine_setting("doc_ingest", "pdf_extension")).casefold()
    return [str(name) for name in names if Path(str(name)).suffix.casefold() == ending]


def pdf_resource(folder: str) -> str:
    return "pdf-files/" + hashlib.sha256(folder.casefold().encode("utf-8")).hexdigest()


def publish_documents(store: Any, svc: ConfigService, folder: str, names: Sequence[str],
                      read: Sequence[dict[str, Any]] = ()) -> bool:
    """Writes what the knowledge layer says about the selected PDF files into the active generation (True = written). `read`:
    what a reading just found; a file it did not reach keeps what was known of it in the same folder, else "not yet read".
    The caller holds the store's coordination lock. No generation (no database read yet) = nothing to write into."""
    from autorag.engine import knowledge_build, knowledge_layer

    generation = store.active_generation() if hasattr(store, "active_generation") else None
    if generation is None:
        return False
    path = store.gen_dir(generation) / knowledge_layer.DOCUMENTS_FILE
    before = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    resource = pdf_resource(folder) if folder and names else ""
    known = {d["name"]: d for d in before.get("files") or ()} if before.get("resource") == resource else {}
    known.update({d["name"]: d for d in read})
    files = [known.get(n) or {"name": n, "state": knowledge_layer.NOT_READ} for n in sorted(map(str, names), key=str.casefold)]
    now = {"resource": resource, "files": files if resource else [],
           "label": svc.get_message("UI-PDF-RESOURCE", folder=Path(folder).name or folder) if resource else ""}
    if now == before or (not before and not now["files"]):
        return False
    knowledge_build.republish(store, generation, add_files={
        knowledge_layer.DOCUMENTS_FILE: json.dumps(now, ensure_ascii=False, sort_keys=True).encode("utf-8")})
    return True


def _written_in(path: Path, svc: ConfigService, mask: Any) -> dict[str, Any]:
    """What the PDF says about itself: page count, its title and its bookmark headings (nothing from the running text)."""
    import pypdfium2

    try:
        pdf = pypdfium2.PdfDocument(path.read_bytes())
    except Exception:  # noqa: BLE001 - a broken file is named by the reading itself
        return {"pages": 0, "title": "", "headings": []}
    try:
        title = str(pdf.get_metadata_dict().get("Title") or "").strip()
        headings: list[str] = []
        with contextlib.suppress(Exception):
            limit = int(svc.engine_setting("sources_admin", "pdf_layer_headings"))
            for mark in pdf.get_toc():
                if len(headings) >= limit:
                    break
                headings.append(mask(str(mark.get_title()).strip()))
        return {"pages": len(pdf), "title": mask(title) if title else "", "headings": headings}
    finally:
        pdf.close()


def pdf_index_path(data_root: Path, svc: ConfigService) -> Path:
    """<app data>/<folder>/<file>. The index has its own folder: it is the only place the PDF worker may write."""
    parts = [str(svc.engine_setting("sources_admin", key)) for key in ("pdf_index_folder_name", "pdf_index_file_name")]
    if any(Path(part).name != part for part in parts):
        refuse(svc, "MSG-DOC-12", reason="pdf_index_path")
    return Path(data_root) / parts[0] / parts[1]


def _file_hash(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def read_stamps(conn: sqlite3.Connection) -> dict[str, tuple[Any, ...]]:
    """{path: (size, change time, content hash, read at)} of an open index; {} for an index without them."""
    try:
        return {row[0]: tuple(row[1:])
                for row in conn.execute(f"SELECT path, size, mtime_ns, sha256, read_at FROM {_STAMPS}")}
    except sqlite3.Error:
        return {}


def still_read(path: Path, stamp: Sequence[Any] | None) -> bool:
    """Whether the file is there and is what was read. Size and change time are compared first; the content is hashed only
    when they differ. No stored reading = no (never quoted on trust)."""
    if stamp is None:
        return False
    try:
        now = Path(path).stat()
        return ((now.st_size, now.st_mtime_ns) == tuple(stamp[:2])
                or (now.st_size == stamp[0] and _file_hash(Path(path)) == stamp[2]))
    except OSError:
        return False


def changed_files(index_path: Path, paths: Sequence[Path]) -> list[Path]:
    """The files that exist but are no longer what was read into the index."""
    try:
        with contextlib.closing(sqlite3.connect(f"{Path(index_path).resolve().as_uri()}?mode=ro", uri=True)) as conn:
            stamps = read_stamps(conn)
    except (sqlite3.Error, OSError):
        stamps = {}
    # a file that is gone is not "changed": the sources page and the next Build name it
    return [Path(path) for path in paths
            if Path(path).exists() and not still_read(path, stamps.get(str(Path(path).resolve(strict=False))))]


def is_linked(path: Path, svc: ConfigService) -> bool:
    """True when the path has a link or junction on the way, or is not on a local disk: the full check of the settings paths."""
    from autorag.engine.path_allow import PathRejectedError, validate_path

    try:
        validate_path(os.path.normpath(str(path)), base=Path.cwd(), allow_lan=False, svc=svc)
    except PathRejectedError:
        return True
    return False


def date_time_text(raw: str, message: Any) -> str:
    """A stored time the way the update page writes it."""
    value = datetime.fromisoformat(raw).astimezone()
    return message("UI-ADMIN-UPDATE-DATETIME", day=value.day, month=value.strftime("%b"), year=value.year,
                   hour=value.strftime("%H"), minute=value.strftime("%M"))


def update_notice(state: Any, message: Any) -> str:
    """The sentence for the admin after a failed reading of the PDF files; "" when the last one worked."""
    failed = str(state.get("pdf_update_failed") or "")
    if not failed:
        return ""

    good = str(state.get("pdf_built_at") or "")
    if good:
        return message("UI-PDF-UPDATE-FAILED", at=date_time_text(failed, message), good=date_time_text(good, message))
    return message("UI-PDF-UPDATE-FAILED-NONE", at=date_time_text(failed, message))


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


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
    stamps: list[tuple[str, int, int, str, str]] = []
    policy = build_policy(config, svc)
    documents: list[dict[str, Any]] = []
    try:
        index = doc_index.DocIndex(temp_path, svc=svc)
        for raw_path in sorted((Path(path) for path in paths), key=lambda item: item.name.casefold()):
            path = raw_path.resolve(strict=False)
            if not path.is_file():
                warnings.append(svc.get_message("MSG-DOC-18", name=path.name))
                documents.append({"name": path.name, "state": "not_read"})
                continue
            about = {"name": path.name, "sha256": _file_hash(path), "read_at": now_text(),
                     **_written_in(path, svc, policy.mask_text)}
            try:
                seen = path.stat()  # before reading: a change made while reading shows as changed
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
                documents.append({**about, "state": "used", "unread": list(doc.unread_pages)})
                stamps.append((str(path), seen.st_size, seen.st_mtime_ns, doc.raw_sha256, now_text()))
                pages = [str(number) for number in doc.unread_pages]
                if len(pages) == 1:
                    warnings.append(svc.get_message("MSG-PDF-PAGE-UNREAD", pages=pages[0], name=path.name))
                elif pages:
                    listed = ", ".join(pages[:-1]) + svc.get_message("UI-PDF-AND") + pages[-1]
                    warnings.append(svc.get_message("MSG-PDF-PAGES-UNREAD", pages=listed, name=path.name))
            except doc_ingest.DocRefusal as exc:
                documents.append({**about, "state": "unreadable",
                                  "unread": list(range(1, about["pages"] + 1)) if exc.message_id in _NO_TEXT else []})
                warnings.append(svc.get_message("MSG-PDF-NO-TEXT", name=path.name)
                                if exc.message_id in _NO_TEXT else str(exc))
        index.close()
        index = None
        with contextlib.closing(sqlite3.connect(temp_path)) as conn, conn:
            conn.execute(f"CREATE TABLE {_STAMPS} (path TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER, sha256 TEXT, read_at TEXT)")
            conn.executemany(f"INSERT OR REPLACE INTO {_STAMPS} VALUES (?, ?, ?, ?, ?)", stamps)
        os.replace(temp_path, target)
        return {"indexed": indexed, "warnings": warnings, "documents": documents}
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
    """Run the PDF index builder under the existing zero-capability AppContainer.

    Every path really handed over gets the full check here, including "no link on the way": each file, its folder and the
    index folder. A linked folder refuses the run; a linked file is left out and named. The caller holds the store's
    coordination lock (a Build and the update both do), so two readings never cross."""
    from autorag.engine.appcontainer_worker import launch_worker

    target = Path(index_path)
    for place in {target.parent, *(Path(path).parent for path in paths)}:
        if is_linked(place, svc):
            refuse(svc, "MSG-PDF-LINKED", name=place.name)
    linked = [Path(path) for path in paths if is_linked(Path(path), svc)]
    paths = [path for path in paths if Path(path) not in linked]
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
                "warnings": [svc.get_message("MSG-PDF-LINKED", name=path.name) for path in linked]
                + [str(warning) for warning in response.get("warnings", [])],
                "documents": [*response.get("documents", []), *({"name": path.name, "state": "not_read"} for path in linked)]}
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
    keep: Any = None,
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
        stamps = read_stamps(index._conn)  # noqa: SLF001 - the same open index: never the stamps of a newer one
    finally:
        index.close()
    ranked = sorted(((len(asked & words(hit.text)) / len(asked), hit) for hit in found), key=lambda item: -item[0])
    return [hit for value, hit in ranked if value >= share and (keep is None or keep(hit, stamps))][:limit]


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

    def request(self) -> bool:
        """A question met a changed file: read it in the background, within the scheduler's waits and daily limit of tries.
        False = not now, it is read at the next update."""
        return self._supervisor.request_within_limits("by_hand")

    def request_now(self) -> bool:
        """The administrator's "Update now"."""
        return self._supervisor.request_update("by_hand")

    def set_schedule(self, schedule: Any) -> None:
        self._supervisor.set_schedule(schedule)

    def update_once(self) -> bool:
        return self._run("by_hand", lambda: False).result == "ok"

    def _state_path(self) -> Path:
        from autorag.engine import knowledge_build

        return Path(self.store.root) / knowledge_build.BUILD_STATE_FILE

    def _read(self) -> dict[str, Any]:
        try:
            state = json.loads(self._state_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return state if isinstance(state, dict) else {}

    def _record(self, values: dict[str, Any], drop: Sequence[str] = ()) -> None:
        with self.store.coordination_lock():
            state = self._read()  # read again: the run took a while
            state.update(values)
            for key in drop:
                state.pop(key, None)
            state_path = self._state_path()
            fd, temp_name = tempfile.mkstemp(prefix=state_path.name, suffix=".tmp", dir=str(state_path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(state, handle, ensure_ascii=False)
                os.replace(temp_name, state_path)
            except Exception:
                with contextlib.suppress(OSError):
                    os.unlink(temp_name)
                raise

    def _run(self, _trigger: str, cancelled: Any) -> Any:
        """One reading from start to saved result under the store's coordination lock, the one a Build holds: an older run can
        never write over a newer one. Questions do not take this lock."""
        ok, failed = SimpleNamespace(result="ok"), SimpleNamespace(result="failed", retryable=True)
        if cancelled():
            return failed
        with self.store.coordination_lock():
            state = self._read()
            folder = str(state.get("pdf_folder") or "")
            names = state.get("pdf_files", [])
            names = only_pdf(names, self.config_service) if isinstance(names, list) else names
            if not folder or not isinstance(names, list) or not names:
                return ok
            try:
                if any(Path(str(name)).name != str(name) for name in names):
                    raise ValueError("pdf_file_name")
                result = run_pdf_worker(
                    [Path(folder) / str(name) for name in names],
                    index_path=pdf_index_path(self.data_root, self.config_service),
                    svc=self.config_service,
                    folder=Path(folder).name,
                )
            except Exception as exc:  # noqa: BLE001 - crash, time limit or refusal: said on the pages, the old index stays
                _LOG.warning("pdf_update_failed error_type=%s", type(exc).__name__)
                self._record({"pdf_update_failed": now_text()})
                return failed
            self._record({"pdf_indexed": result["indexed"], "pdf_warnings": result["warnings"], "pdf_built_at": now_text()},
                         drop=("pdf_update_failed",))
            try:
                publish_documents(self.store, self.config_service, folder, names, result.get("documents", ()))
            except Exception as exc:  # noqa: BLE001 - the text is read; the layer keeps its older list until the next one
                _LOG.warning("pdf_layer_not_written error_type=%s", type(exc).__name__)
        return ok


__all__ = ["PdfDailyUpdater", "PdfSelection", "build_pdf_index", "changed_files", "date_time_text", "is_linked", "read_stamps", "still_read", "update_notice", "pdf_index_path", "pdf_selection", "run_pdf_worker", "search_pdf_passages"]
