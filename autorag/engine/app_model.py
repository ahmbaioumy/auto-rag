"""Application-owned lifecycle for the optional local or company model adapter."""

from __future__ import annotations

import ctypes
import json
import logging
import os
import threading
import time
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService, _resolve_repo_path
from autorag.engine.egress_guard import EgressBlockedError, EgressGuard
from autorag.engine.model_adapter import LlamaServerProcess, LocalModelAdapter, ModelSlotConfig
from autorag.tools.manifest import sha256_file, verify_manifest
from autorag.engine.stop_errors import ModelDeadlineError

_LOG = logging.getLogger(__name__)
# ids of the screen texts (strings file)
_NO_FILE = "UI-ADMIN-MODEL-NO-FILES"
_BAD_SOURCE = "UI-ADMIN-MODEL-SOURCE"
_CONTEXT_INVALID = "UI-ADMIN-MODEL-CONTEXT-INVALID"
_COMPANY_DISABLED = "UI-ADMIN-MODEL-COMPANY-DISABLED"
_COMPANY_ENDPOINT = "UI-ADMIN-MODEL-COMPANY-ENDPOINT"
_COMPANY_KEY = "UI-ADMIN-MODEL-COMPANY-KEY"
_TEST_FAILED = "UI-ADMIN-MODEL-TEST-FAILED"
_START_FAILED = "UI-ADMIN-MODEL-START-FAILED"
_TEST_TIMEOUT = "UI-ADMIN-MODEL-TIMEOUT"
_MISSING_FILE = "UI-ADMIN-MODEL-MISSING-FILE"
_MEMORY_LOW = "UI-ADMIN-MODEL-MEMORY-LOW"
_CRASHED = "UI-ADMIN-MODEL-CRASHED"
_BROKEN_FILE = "UI-ADMIN-MODEL-FILE-BROKEN"
_NOT_ANSWERING = "UI-ADMIN-MODEL-NOT-ANSWERING"
_RESTARTED = "UI-ADMIN-MODEL-RESTARTED"
_CHANGED_FILE = "UI-ADMIN-MODEL-FILE-CHANGED"


def available_memory_bytes() -> int:
    """Return available physical memory using the host OS API."""
    return _physical_memory_bytes(total=False)


def total_memory_bytes() -> int:
    """Return all physical memory of this PC using the host OS API."""
    return _physical_memory_bytes(total=True)


def _physical_memory_bytes(total: bool) -> int:
    if os.name == "nt":
        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        status = _MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            raise ctypes.WinError()
        return int(status.ullTotalPhys if total else status.ullAvailPhys)
    pages = int(os.sysconf("SC_PHYS_PAGES" if total else "SC_AVPHYS_PAGES"))
    page_size = int(os.sysconf("SC_PAGE_SIZE"))
    return pages * page_size


_ACTION_FOR_REASON = {
    _TEST_TIMEOUT: "w2.ai.test.action.timeout",
    _MISSING_FILE: "w2.ai.test.action.missing",
    _MEMORY_LOW: "w2.ai.test.action.memory",
    _BROKEN_FILE: "w2.ai.test.action.broken",
    _CHANGED_FILE: "w2.ai.test.action.changed",
}


def validate_model_folder(raw: str | Path) -> tuple[Path | None, str | None]:
    """Validate an administrator-chosen local model folder; returns (path, None) or (None, reason_id)."""
    text = str(raw or "").strip()
    if not text:
        return None, "w2.ai.folder.empty"
    if text.startswith(("\\\\", "//")) or text.casefold().startswith("\\\\?\\unc\\"):
        return None, "w2.ai.folder.network"
    path = Path(text)
    if not path.is_absolute() or (os.name == "nt" and not path.drive):
        return None, "w2.ai.folder.not_absolute"
    if not path.exists():
        return None, "w2.ai.folder.missing"
    if not path.is_dir():
        return None, "w2.ai.folder.not_dir"
    try:
        with os.scandir(path) as entries:
            next(iter(entries), None)
    except OSError:
        return None, "w2.ai.folder.unreadable"
    return path, None


def context_memory_bytes(total_context: int, bytes_per_token: int) -> int:
    """Estimated KV-cache memory bytes for the total server context window."""
    return max(0, int(total_context)) * max(0, int(bytes_per_token))


def memory_fit(file_size: int, free_bytes: int, reserve_bytes: int, tight_ratio: float,
               extra_bytes: int = 0) -> str:
    needed = int(file_size) + int(reserve_bytes) + int(extra_bytes)
    if needed > free_bytes:
        return "no"
    if needed >= int(free_bytes * tight_ratio):
        return "tight"
    return "yes"


class AppModelService:
    """Keep the last tested adapter available while a candidate is started and tested."""

    def __init__(self, *, config_service: ConfigService, egress_guard: EgressGuard, audit_store: AuditStore | None,
                 vault: Any, data_dir: Path, server_factory: Callable[..., Any] | None = None,
                 adapter_factory: Callable[..., Any] | None = None,
                 local_candidate_factory: Callable[..., tuple[Any, Any]] | None = None,
                 company_candidate_factory: Callable[..., tuple[Any, Any]] | None = None,
                 memory_probe: Callable[[], int] | None = None) -> None:
        self.config_service, self.egress_guard, self.audit_store = config_service, egress_guard, audit_store
        self.vault, self.data_dir = vault, Path(data_dir)
        self.server_factory = server_factory or LlamaServerProcess
        self.adapter_factory = adapter_factory or LocalModelAdapter
        self.local_candidate_factory, self.company_candidate_factory = local_candidate_factory, company_candidate_factory
        self.memory_probe = memory_probe or available_memory_bytes
        self._lock = threading.RLock()
        self._candidate_lock = threading.Lock()
        self._active_adapter: Any = None
        self._active_process: Any = None
        self._state = "not_chosen"
        self._reason_id: str | None = None
        self._reason_values: dict[str, int] = {}
        self._restart_count = 0
        self.server_starts = 0  # counts every model put in use: a new server has read no list
        self._monitor_stop = threading.Event()
        self._monitor: threading.Thread | None = None  # the first start
        self._watcher: threading.Thread | None = None  # one for the service's life
        self._choice: dict[str, Any] = {}
        self._healthy_at = 0.0
        self._unanswered = 0  # health checks in a row without an answer
        self._test_seconds: float | None = None
        self._test_words_per_second: float | None = None
        self._server_slots: int | None = None
        self._server_ctx_per_slot: int | None = None
        self._server_notice: str | None = None
        self._model_folder: Path | None = self._load_model_folder()
        if self._model_folder is None:
            self._default_model_folder().mkdir(parents=True, exist_ok=True)

    def _setting(self, key: str) -> Any:
        return self.config_service.engine_setting("app_model", key)

    def _w2_setting(self, key: str, default: Any = None) -> Any:
        value = self.config_service.engine_setting("w2.ai", key)
        return default if value is None else value

    def _parallel_slots(self) -> int:
        raw = int(self._w2_setting("parallel_slots", 2))
        return max(1, min(4, raw))

    def _folder_store_path(self) -> Path:
        name = str(self._w2_setting("folder_file_name", "model-folder.json"))
        reader = getattr(self.config_service, "settings_file", None)
        settings = reader() if callable(reader) else None
        return Path(settings).with_name(name) if settings is not None else self.data_dir / name

    def _default_model_folder(self) -> Path:
        return self.data_dir / str(self._setting("model_folder"))

    def _load_model_folder(self) -> Path | None:
        try:
            data = json.loads(self._folder_store_path().read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        folder, reason = validate_model_folder(data.get("model_folder", "") if isinstance(data, dict) else "")
        return folder if reason is None else None

    def model_folder(self) -> Path:
        return self._model_folder if self._model_folder is not None else self._default_model_folder()

    def set_model_folder(self, folder: str | Path) -> tuple[bool, str | None]:
        """Validate and persist an administrator-chosen local model folder without copying files."""
        valid, reason = validate_model_folder(folder)
        if reason is not None or valid is None:
            return False, reason
        target = self._folder_store_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False)
        temporary = Path(handle.name)
        try:
            with handle:
                json.dump({"model_folder": str(valid)}, handle, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        with self._lock:
            self._model_folder = valid
        return True, None

    def _context_memory_need(self) -> tuple[int, int, int]:
        cfg = self.config_service.load()
        parallel = self._parallel_slots()
        per_req = int(cfg.get("model.context_tokens") or 0)
        total_ctx = per_req * parallel
        bytes_per_tok = int(self._w2_setting("memory_bytes_per_ctx_token", 0))
        return per_req, total_ctx, context_memory_bytes(total_ctx, bytes_per_tok)

    @property
    def api_key_slot(self) -> str:
        return str(self._setting("api_key_slot"))

    def company_allowed(self) -> bool:
        return bool(self.config_service.load().get("model.company_api_enabled"))

    def _message(self, key: str, **values: Any) -> str:
        return str(self.config_service.get_message(key, **values))

    def _fixed_test_prompt(self) -> str:
        return self._message("UI-ADMIN-MODEL-TEST-PROMPT")

    def _fingerprint_path(self) -> Path:
        return self.data_dir / str(self._setting("fingerprint_file_name"))

    def _stored_fingerprint(self, model_file: Path) -> dict[str, Any] | None:
        try:
            value = json.loads(self._fingerprint_path().read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        if not isinstance(value, dict) or value.get("model_path") != str(model_file):
            return None
        return {key: value.get(key) for key in ("model_sha256", "model_size_bytes", "model_modified_ns")}

    def _check_tested_file(self, model_file: Path, fingerprint: dict[str, Any]) -> None:
        """An automatic start loads only the content that passed the last test (the date alone is not a change)."""
        stored = self._stored_fingerprint(model_file) or {}
        if any(stored.get(key) != fingerprint[key] for key in ("model_sha256", "model_size_bytes")):
            raise ValueError(_CHANGED_FILE)

    def _store_fingerprint(self, model_file: Path, fingerprint: dict[str, Any]) -> None:
        target = self._fingerprint_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False)
        temporary = Path(handle.name)
        try:
            with handle:
                json.dump({"model_path": str(model_file), **fingerprint}, handle, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise

    def _local_candidate(self, model_file: Path, verify_tested: bool = False) -> tuple[Any, Any, dict[str, Any] | None]:
        cfg = self.config_service.load()
        context = int(cfg.get("model.context_tokens"))
        if context <= 0:
            raise ValueError(_CONTEXT_INVALID)
        parallel = self._parallel_slots()
        total_context = context * parallel
        ctx_bytes = context_memory_bytes(total_context, int(self._w2_setting("memory_bytes_per_ctx_token", 0)))
        if self.local_candidate_factory is not None:
            return (*self.local_candidate_factory(config=cfg, model_file=model_file, service=self), None)
        stat = model_file.stat()
        size = stat.st_size
        if size < int(self._setting("min_model_bytes")):
            raise ValueError(_BROKEN_FILE)
        free = self.memory_probe()
        reserve = int(self._setting("memory_reserve_bytes"))
        if size + reserve + ctx_bytes > free:
            error = MemoryError(self._message(_MEMORY_LOW, required=size + reserve + ctx_bytes, available=free))
            error.required, error.available = size + reserve + ctx_bytes, free
            raise error
        fingerprint = {"model_sha256": sha256_file(model_file), "model_size_bytes": size,
                       "model_modified_ns": stat.st_mtime_ns}
        if verify_tested:
            self._check_tested_file(model_file, fingerprint)
        engine = self.config_service.engine_setting
        root = _resolve_repo_path(engine("paths", "staging_root"))
        manifest_path = _resolve_repo_path(engine("owner_sql_02", "offline_manifest_path"))
        anchor_path = _resolve_repo_path(engine("owner_sql_02", "manifest_anchor_path"))
        verify_manifest(manifest_path, anchor_path, root, categories=frozenset(self._setting("runtime_categories")))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        exe_rel = str(self._setting("llama_executable_relpath"))
        asset = next(item for item in manifest["assets"] if str(item.get("local_path")) == exe_rel)
        exe = root / exe_rel
        server = self.server_factory(
            llama_exe=exe, expected_llama_sha256=str(asset["sha256"]), gguf_path=model_file,
            expected_gguf_sha256=fingerprint["model_sha256"], host=str(self.config_service.safety_floor("network.engine_host")),
            ctx_size=total_context, parallel=parallel, threads=int(self._setting("cpu_threads")), cors_origins=str(self._setting("cors_origins")),
            health_timeout_sec=float(self._setting("health_timeout_sec")),
            health_poll_sec=float(self._setting("health_poll_sec")),
            shutdown_timeout_sec=float(self._setting("shutdown_timeout_sec")),
            kill_wait_sec=float(self._setting("kill_wait_sec")), config_service=self.config_service,
            egress_guard=self.egress_guard, log_path=self.data_dir / str(self._setting("log_file_name")),
            port_attempts=int(self._setting("port_attempts")),
        )
        try:
            self.egress_guard.ensure_healthy()
            endpoint = server.start()
            with self._lock:
                self._server_slots = getattr(server, "server_slots", None)
                self._server_ctx_per_slot = getattr(server, "server_ctx_per_slot", None)
                self._server_notice = getattr(server, "server_notice", None)
            slot = ModelSlotConfig.from_engine_config(cfg, slot_name=model_file.stem, endpoint_url=endpoint,
                                                      model_id=model_file.stem, ctx_size=context)
            return server, self.adapter_factory(slot, self.egress_guard, audit_store=self.audit_store,
                                                config_service=self.config_service), fingerprint
        except Exception:
            server.stop()
            raise

    def _company_candidate(self, endpoint: str, api_key: str) -> tuple[Any, Any]:
        cfg = self.config_service.load()
        if not bool(cfg.get("model.company_api_enabled")):
            raise PermissionError(_COMPANY_DISABLED)
        parsed = urlparse(endpoint)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError(_COMPANY_ENDPOINT)
        self.egress_guard.ensure_healthy()
        self.egress_guard.resolve_host_ipv4(parsed.hostname, int(parsed.port or 443))
        if self.company_candidate_factory is not None:
            return self.company_candidate_factory(config=cfg, endpoint=endpoint, api_key=api_key, service=self)
        slot = ModelSlotConfig.from_engine_config(cfg, slot_name="company", endpoint_url=endpoint,
                                                  model_id="company", ctx_size=int(cfg.get("model.context_tokens")))
        from dataclasses import replace

        slot = replace(slot, company_endpoint=True, api_key=api_key)
        return None, self.adapter_factory(slot, self.egress_guard, audit_store=self.audit_store,
                                          config_service=self.config_service)

    def _test_adapter(self, adapter: Any, process: Any = None) -> tuple[int, float]:
        owns_listener = getattr(process, "listener_is_ours", None)
        if callable(owns_listener) and not owns_listener():
            raise ValueError(_NOT_ANSWERING)
        # status: nothing but the word asked for (a small model sometimes wrote another one and failed the check).
        # text: one fixed sentence the reply must copy, so that the speed is measured over real words.
        sentence = self._message("UI-ADMIN-MODEL-TEST-SENTENCE")
        started = time.monotonic()
        result = adapter.complete_json(
            self._fixed_test_prompt() + "\n" + sentence, {"status"}, schema_name="connection_test", schema={
                "type": "object", "properties": {"status": {"type": "string", "enum": ["ready"]},
                                                 "text": {"type": "string", "enum": [sentence]}},
                "required": ["status", "text"], "additionalProperties": False},
            template_args={"enable_thinking": False})
        seconds = time.monotonic() - started
        if result.get("parsed", {}).get("status") != "ready":
            raise ValueError(_TEST_FAILED)
        words = sum(len(str(value).split()) for value in result.get("parsed", {}).values()
                    if isinstance(value, str))
        return words, seconds

    def test_running(self) -> bool | None:
        """The connection test on the model that is loaded now; None while none is loaded."""
        with self._lock:
            adapter, process = self._active_adapter, self._active_process
        if adapter is None:
            return None
        proc = getattr(process, "proc", None)
        if getattr(adapter, "busy", False) is True and proc is not None and proc.poll() is None:
            return True  # it is working on a call (the advance reading): a test beside it would only run out of time
        self._test_adapter(adapter, process)
        return True

    def test_choice(self, *, source: str, model_file: Path | None = None, endpoint: str | None = None,
                    api_key: str | None = None, reset_restart_count: bool = True,
                    verify_stored_fingerprint: bool = False) -> bool:
        if not self._candidate_lock.acquire(blocking=False):
            return False
        try:
            return self._test_choice(source=source, model_file=model_file, endpoint=endpoint,
                                     api_key=api_key, reset_restart_count=reset_restart_count,
                                     verify_stored_fingerprint=verify_stored_fingerprint)
        finally:
            self._candidate_lock.release()

    def _test_choice(self, *, source: str, model_file: Path | None, endpoint: str | None,
                     api_key: str | None, reset_restart_count: bool,
                     verify_stored_fingerprint: bool) -> bool:
        with self._lock:
            self._state, self._reason_id = "starting", None
            self._reason_values = {}
            self._test_seconds = self._test_words_per_second = None
        old_key = None
        candidate_process = None
        fingerprint = None
        try:
            if source == "local":
                if model_file is None or not Path(model_file).name:
                    raise ValueError(_NO_FILE)
                model_file = Path(model_file)
                candidate_process, candidate_adapter, fingerprint = self._local_candidate(
                    model_file, verify_stored_fingerprint)
                choice = {"source": source, "model_file": str(model_file)}
            elif source == "company":
                if not endpoint:
                    raise ValueError(_COMPANY_ENDPOINT)
                old_key = self.vault.get(self.api_key_slot)
                secret = api_key if api_key is not None else old_key
                if not secret:
                    raise ValueError(_COMPANY_KEY)
                if api_key is not None:
                    self.vault.set(self.api_key_slot, api_key)
                candidate_process, candidate_adapter = self._company_candidate(endpoint, secret)
                choice = {"source": source, "endpoint": endpoint}
            else:
                raise ValueError(_BAD_SOURCE)
            words, seconds = self._test_adapter(candidate_adapter, candidate_process)
            self._test_seconds = seconds
            self._test_words_per_second = words / seconds if seconds > 0 else float(words)
            if self._monitor_stop.is_set():
                raise RuntimeError  # the app is closing
            update = {"model": {"source": "company_model_api" if source == "company" else "local"}}
            if source == "local":
                update["model"]["model_file"] = str(model_file)
                update["model"]["engine_type"] = "bundled_llama_cpp"
            else:
                update["model"]["company_api_url"] = endpoint
                update["model"]["engine_type"] = "openai_compatible_local"
            self.config_service.save(update)
            if fingerprint:
                self._store_fingerprint(Path(model_file), fingerprint)
            with self._lock:
                old_process = self._active_process
                self._active_adapter, self._active_process = candidate_adapter, candidate_process
                self.server_starts += 1
                self._choice = choice
                if reset_restart_count:
                    self._restart_count = 0
                self._state, self._reason_id = "ready", None
                self._healthy_at = time.monotonic()
            if old_process is not None:
                try:
                    old_process.stop()
                except Exception as stop_exc:
                    _LOG.warning("old_model_stop_failed error_type=%s", type(stop_exc).__name__)
            try:
                self._start_monitor()
            except Exception as monitor_exc:
                _LOG.warning("model_monitor_start_failed error_type=%s", type(monitor_exc).__name__)
            return True
        except Exception as exc:
            self._test_seconds = self._test_words_per_second = None  # no figure for a test that failed
            if candidate_process is not None:
                candidate_process.stop()
            if source == "company" and api_key is not None:
                try:
                    if old_key:
                        self.vault.set(self.api_key_slot, old_key)
                    else:
                        self.vault.delete(self.api_key_slot)
                except Exception as rollback_exc:
                    _LOG.error("model_key_rollback_failed error_type=%s", type(rollback_exc).__name__)
            reason = (_MEMORY_LOW if isinstance(exc, MemoryError) else
                      _TEST_TIMEOUT if isinstance(exc, (TimeoutError, ModelDeadlineError)) else
                      _MISSING_FILE if source == "local" and isinstance(exc, FileNotFoundError)
                      and not Path(model_file).is_file() else
                      _COMPANY_DISABLED if isinstance(exc, PermissionError) else
                      str(exc) if isinstance(exc, ValueError) and str(exc).startswith("UI-ADMIN-MODEL-") else
                      getattr(exc, "message_id", None) or _START_FAILED)
            with self._lock:
                previous_adapter = self._active_adapter
                previous_process = self._active_process
            old_is_healthy = False
            if previous_adapter is not None:
                try:
                    self._test_adapter(previous_adapter, previous_process)
                    old_is_healthy = True
                    self._healthy_at = time.monotonic()
                except Exception:
                    old_is_healthy = False
            with self._lock:
                # a refused new choice leaves a running previous model in use; the reason is still shown
                self._state = "ready" if old_is_healthy else "failed"
                self._reason_id = str(reason)
                if isinstance(exc, MemoryError):
                    self._reason_values = {"required": int(getattr(exc, "required", 0)),
                                           "available": int(getattr(exc, "available", 0))}
                elif reason == _NOT_ANSWERING:
                    self._reason_values = {"checked_at": self._now()}
            _LOG.warning("model_choice_failed reason=%s", type(exc).__name__,
                         exc_info=type(exc).__name__ == "EgressBlockedError")
            return False

    def _start_monitor(self) -> None:
        if (self._active_adapter is None or (self._watcher is not None and self._watcher.is_alive())):
            return
        self._watcher = threading.Thread(target=self._monitor_process, daemon=True)
        self._watcher.start()

    def _monitor_process(self) -> None:
        while not self._monitor_stop.wait(float(self._setting("monitor_poll_seconds"))):
            with self._lock:
                process = self._active_process
                adapter = self._active_adapter
                proc = getattr(process, "proc", None)
                crashed = proc is not None and proc.poll() is not None
                # running but silent for check after check: dead all the same, stopped and started again
                crashed = crashed or (proc is not None and self._unanswered >= self._failures_allowed())
                if crashed:
                    self._unanswered = 0
                    _LOG.warning("model_not_answering where=process_ended code=%s", proc.poll())
                should_check = (adapter is not None and time.monotonic() - self._healthy_at >=
                                float(self._setting("health_check_every_sec")))
                if should_check and getattr(adapter, "busy", False):  # a request is running: working, not dead
                    should_check, self._healthy_at = False, time.monotonic()
                if crashed:
                    self._active_adapter = self._active_process = None
                    restart = self._restart_count < int(self._setting("restart_limit"))
                    if restart:
                        self._restart_count += 1
                    self._state, self._reason_id = ("starting" if restart else "failed"), _CRASHED
                    choice = dict(self._choice)
                else:
                    restart, choice = False, {}
            if crashed:
                process.stop()
                stopped_at = self._now()
                if restart:
                    started = self.test_choice(**choice, reset_restart_count=False, verify_stored_fingerprint=True)
                    with self._lock:  # the admin sees a real stop, started again or not
                        self._state, self._reason_id = ("ready", _RESTARTED) if started else ("failed", _CRASHED)
                        self._reason_values = {"checked_at": stopped_at}
            elif should_check:
                try:
                    self._test_adapter(adapter, process)
                    with self._lock:
                        if self._active_adapter is adapter:
                            self._healthy_at, self._unanswered = time.monotonic(), 0
                            self._state = "ready"
                            self._reason_id = _RESTARTED if self._reason_id == _RESTARTED else None
                except Exception as exc:
                    _LOG.warning("model_not_answering where=health_check error_type=%s", type(exc).__name__)
                    with self._lock:
                        if self._active_adapter is adapter:
                            self._not_answered(process)

    def start(self) -> None:
        try:
            cfg = self.config_service.load()
        except Exception as exc:
            with self._lock:
                self._state, self._reason_id = "failed", _START_FAILED
            _LOG.warning("model_settings_unavailable error_type=%s", type(exc).__name__)
            return
        source = str(cfg.get("model.source"))
        model_file, endpoint = cfg.get("model.model_file"), cfg.get("model.company_api_url")
        if (source == "local" and model_file) or (source == "company_model_api" and endpoint):
            self._state = "starting"
            self._choice = ({"source": "local", "model_file": str(model_file)} if source == "local" else
                            {"source": "company", "endpoint": str(endpoint)})
            self._monitor_stop.clear()
            self._monitor = threading.Thread(target=self._initialize, args=(source, model_file, endpoint), daemon=True)
            self._monitor.start()

    def _initialize(self, source: str, model_file: Any, endpoint: Any) -> None:
        if source == "local":
            self.test_choice(source="local", model_file=Path(str(model_file)), verify_stored_fingerprint=True)
        else:
            self.test_choice(source="company", endpoint=str(endpoint), verify_stored_fingerprint=True)

    def stop(self) -> None:
        self._monitor_stop.set()
        for thread in (self._monitor, self._watcher):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=float(self._setting("shutdown_timeout_sec")))
        process = self._active_process
        if process is not None:
            process.stop()
        self._active_adapter = self._active_process = None

    def get_adapter(self) -> Any:
        with self._lock:
            return self._active_adapter

    def answering_adapter(self) -> Any:
        """ai-wire W1: the tested adapter that may answer questions now, None while none is tested or the last one failed (a
        candidate being tested keeps the last tested one, as `get_adapter`). Never waits for a start."""
        with self._lock:
            adapter, process, healthy_at = self._active_adapter, self._active_process, self._healthy_at
            if self._state == "failed" or adapter is None:
                return None
            freshness = float(self._setting("health_freshness_sec"))
        owns_listener = getattr(process, "listener_is_ours", None)
        if callable(owns_listener) and not owns_listener():
            self._mark_not_answering()
            return None
        if time.monotonic() - healthy_at > freshness and not getattr(adapter, "busy", False):
            try:
                self._test_adapter(adapter, process)
                with self._lock:
                    if self._active_adapter is adapter:
                        self._healthy_at, self._unanswered = time.monotonic(), 0
                        self._state = "ready"
                        self._reason_id = _RESTARTED if self._reason_id == _RESTARTED else None
            except EgressBlockedError:
                raise
            except Exception:
                _LOG.warning("model_not_answering where=answer_path")
                with self._lock:
                    if self._active_adapter is adapter and self._not_answered(process):
                        return None
        return adapter

    def _failures_allowed(self) -> int:
        return int(self._setting("health_failures_before_dead"))

    def _not_answered(self, process: Any) -> bool:
        """(lock held) One health check without an answer. A running model process on a busy PC is busy, not dead: it keeps
        answering questions until the checks fail this often in a row. True: it counts as not answering now."""
        self._healthy_at = time.monotonic()
        self._unanswered += 1
        proc = getattr(process, "proc", None)
        if proc is not None and proc.poll() is None and self._unanswered < self._failures_allowed():
            return False
        self._state, self._reason_id = "failed", _NOT_ANSWERING
        self._reason_values = {"checked_at": self._now()}
        return True

    @staticmethod
    def _now() -> str:
        return datetime.now().astimezone().isoformat(sep=" ", timespec="seconds")

    def _mark_not_answering(self) -> None:
        _LOG.warning("model_not_answering where=answer_path")
        with self._lock:
            self._healthy_at = time.monotonic()
            self._state, self._reason_id = "failed", _NOT_ANSWERING
            self._reason_values = {"checked_at": self._now()}

    def state(self) -> tuple[str, str]:
        """(this module's state id, the chosen model file's name without ending; "" for a company server or no choice)."""
        self.answering_adapter()
        with self._lock:
            chosen = str(self._choice.get("model_file", ""))
            return self._state, Path(chosen).stem if chosen else ""

    def model_file_path(self, name: str) -> Path:
        clean_name = Path(name).name
        return self.model_folder() / clean_name

    def list_folder(self, folder: str | Path | None = None) -> dict[str, Any]:
        """List subfolders and *.gguf files of one folder with names, sizes, memory fit, and broken flag."""
        target = self.model_folder() if folder is None else Path(str(folder))
        if folder is not None:
            valid, reason = validate_model_folder(target)
            if reason is not None or valid is None:
                return {"path": str(folder), "folders": (), "files": (),
                        "error_id": reason, "error": self._message(reason)}
            target = valid
        folders: list[str] = []
        files: list[dict[str, Any]] = []
        free = self.memory_probe()
        reserve = int(self._setting("memory_reserve_bytes"))
        smallest = int(self._setting("min_model_bytes"))
        tight = float(self._setting("tight_memory_ratio"))
        _per_req, _total_ctx, ctx_bytes = self._context_memory_need()
        if target.is_dir():
            for entry in sorted(os.scandir(target), key=lambda item: item.name.casefold()):
                if entry.is_dir():
                    folders.append(entry.name)
                elif entry.is_file() and entry.name.casefold().endswith(".gguf"):
                    size = entry.stat().st_size
                    files.append({"name": entry.name, "size": size,
                                  "fits": memory_fit(size, free, reserve, tight, extra_bytes=ctx_bytes),
                                  "broken": size < smallest})
        return {"path": str(target), "folders": tuple(folders), "files": tuple(files),
                "error_id": None, "error": None}

    def _test_result_view(self, state: str, reason: str | None, reason_values: dict[str, Any],
                          selected: dict[str, Any], seconds: float | None,
                          words_per_second: float | None) -> dict[str, Any]:
        chosen = str(selected.get("model_file") or "")
        model_name = Path(chosen).stem if chosen else ("company" if selected.get("source") == "company" else "")
        if state == "ready" and seconds is not None:
            wps = round(words_per_second or 0.0, 2)
            return {"status": "working", "model_name": model_name, "seconds": seconds, "words_per_second": wps,
                    "reason_id": None, "reason": None, "action": None,
                    "text": self._message("w2.ai.test.working", model=model_name, seconds=round(seconds, 2),
                                          words_per_second=wps)}
        if state == "failed":
            msg = self._message(reason, **reason_values) if reason else self._message(_START_FAILED)
            action = self._message(_ACTION_FOR_REASON.get(reason or "", "w2.ai.test.action.default"))
            return {"status": "failed", "model_name": model_name, "seconds": None, "words_per_second": None,
                    "reason_id": reason, "reason": msg, "action": action,
                    "text": self._message("w2.ai.test.failed", reason=msg, action=action)}
        return {"status": "untested", "model_name": model_name, "seconds": None, "words_per_second": None,
                "reason_id": None, "reason": None, "action": None,
                "text": self._message("w2.ai.test.untested")}

    def snapshot(self) -> dict[str, Any]:
        self.answering_adapter()
        with self._lock:
            selected = dict(self._choice)
            state, reason = self._state, self._reason_id
            reason_values = dict(self._reason_values)
            test_seconds, test_words_per_second = self._test_seconds, self._test_words_per_second
            server_slots, server_ctx, server_notice = (
                self._server_slots, self._server_ctx_per_slot, self._server_notice)
        folder = self.model_folder()
        listing = self.list_folder(folder if folder.is_dir() else None)
        per_req, total_ctx, _ctx_bytes = self._context_memory_need()
        return {"state": state, "reason_id": reason, "reason_values": reason_values,
                "test_seconds": test_seconds, "test_words_per_second": test_words_per_second,
                "test_result": self._test_result_view(state, reason, reason_values, selected,
                                                      test_seconds, test_words_per_second),
                "selected": selected, "files": listing["files"],
                "free_memory": self.memory_probe(), "total_memory": total_memory_bytes(),
                "processors": os.cpu_count() or 1,
                "model_folder": str(folder), "model_folder_name": str(self._setting("model_folder")),
                "parallel_slots": self._parallel_slots(), "context_per_request": per_req,
                "total_context": total_ctx, "server_slots": server_slots,
                "server_ctx_per_slot": server_ctx, "server_notice": server_notice}
