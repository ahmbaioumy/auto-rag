"""Application-owned lifecycle for the optional local or company model adapter."""

from __future__ import annotations

import ctypes
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import yaml

from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.model_adapter import LlamaServerProcess, LocalModelAdapter, ModelSlotConfig
from autorag.tools.manifest import sha256_file, verify_manifest

_LOG = logging.getLogger(__name__)
# Reason ids (strings file) the admin page shows for a failed model test; onecore O6: ids, never texts, in the raises
_NO_FILE = "UI-ADMIN-MODEL-NO-FILE"
_START_FAILED = "UI-ADMIN-MODEL-START-FAILED"
_COMPANY_ENDPOINT = "UI-ADMIN-MODEL-COMPANY-ENDPOINT"
_COMPANY_KEY = "UI-ADMIN-MODEL-COMPANY-KEY"
_SOURCE = "UI-ADMIN-MODEL-SOURCE"
_CONTEXT_INVALID = "UI-ADMIN-MODEL-CONTEXT-INVALID"
_COMPANY_DISABLED = "UI-ADMIN-MODEL-COMPANY-DISABLED"
_TEST_FAILED = "UI-ADMIN-MODEL-TEST-FAILED"


def available_memory_bytes() -> int:
    """Return available physical memory using the host OS API."""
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
            raise ctypes.WinError(ctypes.get_last_error())
        return int(status.ullAvailPhys)
    pages = int(os.sysconf("SC_AVPHYS_PAGES"))
    page_size = int(os.sysconf("SC_PAGE_SIZE"))
    return pages * page_size


def memory_fit(file_size: int, free_bytes: int, reserve_bytes: int, tight_ratio: float) -> str:
    needed = int(file_size) + int(reserve_bytes)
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
        self._monitor_stop = threading.Event()
        self._monitor: threading.Thread | None = None
        self._choice: dict[str, Any] = {}

    def _setting(self, key: str) -> Any:
        return self.config_service.engine_setting("app_model", key)

    @property
    def api_key_slot(self) -> str:
        return str(self._setting("api_key_slot"))

    def _message(self, key: str, **values: Any) -> str:
        try:
            return str(self.config_service.get_message(key, **values))
        except Exception:
            catalog = Path(__file__).resolve().parents[1] / "ui" / "strings.proposal.yaml"
            messages = yaml.safe_load(catalog.read_text(encoding="utf-8")) or {}
            return str(messages.get(key, key)).format(**values)

    def _fixed_test_prompt(self) -> str:
        return self._message("UI-ADMIN-MODEL-TEST-PROMPT")

    def _local_candidate(self, model_file: Path) -> tuple[Any, Any]:
        cfg = self.config_service.load()
        context = int(cfg.get("model.context_tokens"))
        if context <= 0:
            raise ValueError(_CONTEXT_INVALID)
        if self.local_candidate_factory is not None:
            return self.local_candidate_factory(config=cfg, model_file=model_file, service=self)
        size = model_file.stat().st_size
        free = self.memory_probe()
        reserve = int(self._setting("memory_reserve_bytes"))
        if size + reserve > free:
            error = MemoryError(self._message("UI-ADMIN-MODEL-MEMORY-LOW", required=size + reserve, available=free))
            error.required, error.available = size + reserve, free
            raise error
        paths = self.config_service.engine_setting("paths", "staging_root")
        root = (Path(__file__).resolve().parents[2] / str(paths["default"])).resolve()
        g0 = self.config_service.engine_setting("paths", "manifest_path")
        manifest_path = (Path(__file__).resolve().parents[2] / str(g0["default"])).resolve()
        anchor_spec = self.config_service.engine_setting("paths", "manifest_anchor_path")
        anchor_path = (Path(__file__).resolve().parents[2] / str(anchor_spec["default"])).resolve()
        verify_manifest(manifest_path, anchor_path, root)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        exe_rel = str(self._setting("llama_executable_relpath"))
        asset = next(item for item in manifest["assets"] if str(item.get("local_path")) == exe_rel)
        exe = root / exe_rel
        server = self.server_factory(
            llama_exe=exe, expected_llama_sha256=str(asset["sha256"]), gguf_path=model_file,
            expected_gguf_sha256=sha256_file(model_file), host=str(self.config_service.safety_floor("network.engine_host")),
            ctx_size=context, threads=int(self._setting("cpu_threads")), cors_origins=str(self._setting("cors_origins")),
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
            slot = ModelSlotConfig.from_engine_config(cfg, slot_name=model_file.stem, endpoint_url=endpoint,
                                                      model_id=model_file.stem, ctx_size=context)
            return server, self.adapter_factory(slot, self.egress_guard, audit_store=self.audit_store,
                                                config_service=self.config_service)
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

    def _test_adapter(self, adapter: Any) -> None:
        result = adapter.complete_json(self._fixed_test_prompt(), {"status"}, schema_name="connection_test")
        if result.get("parsed", {}).get("status") != "ready":
            raise ValueError(_TEST_FAILED)

    def test_choice(self, *, source: str, model_file: Path | None = None, endpoint: str | None = None,
                    api_key: str | None = None, reset_restart_count: bool = True) -> bool:
        if not self._candidate_lock.acquire(blocking=False):
            return False
        try:
            return self._test_choice(source=source, model_file=model_file, endpoint=endpoint,
                                     api_key=api_key, reset_restart_count=reset_restart_count)
        finally:
            self._candidate_lock.release()

    def _test_choice(self, *, source: str, model_file: Path | None, endpoint: str | None,
                     api_key: str | None, reset_restart_count: bool) -> bool:
        with self._lock:
            self._state, self._reason_id = "starting", None
            self._reason_values = {}
        old_key = self.vault.get(self.api_key_slot)
        candidate_process = None
        try:
            if source == "local":
                if model_file is None:
                    raise ValueError(_NO_FILE)
                attempts = int(self._setting("port_attempts"))
                for attempt in range(attempts):
                    try:
                        candidate_process, candidate_adapter = self._local_candidate(Path(model_file))
                        break
                    except OSError as exc:
                        if "address already in use" not in str(exc).casefold() or attempt + 1 >= attempts:
                            raise
                else:
                    raise RuntimeError(_START_FAILED)
                choice = {"source": source, "model_file": str(model_file)}
            elif source == "company":
                if not endpoint:
                    raise ValueError(_COMPANY_ENDPOINT)
                secret = api_key if api_key is not None else old_key
                if not secret:
                    raise ValueError(_COMPANY_KEY)
                if api_key is not None:
                    self.vault.set(self.api_key_slot, api_key)
                candidate_process, candidate_adapter = self._company_candidate(endpoint, secret)
                choice = {"source": source, "endpoint": endpoint}
            else:
                raise ValueError(_SOURCE)
            self._test_adapter(candidate_adapter)
            if self._monitor_stop.is_set():
                raise RuntimeError(_START_FAILED)  # the service stops: the test is not finished
            update = {"model": {"source": "company_model_api" if source == "company" else "local"}}
            if source == "local":
                update["model"]["model_file"] = str(model_file)
                update["model"]["engine_type"] = "bundled_llama_cpp"
            else:
                update["model"]["company_api_url"] = endpoint
                update["model"]["engine_type"] = "openai_compatible_local"
            self.config_service.save(update)
            with self._lock:
                old_process = self._active_process
                self._active_adapter, self._active_process = candidate_adapter, candidate_process
                self._choice = choice
                if reset_restart_count:
                    self._restart_count = 0
                self._state, self._reason_id = "ready", None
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
            reason = ("UI-ADMIN-MODEL-MEMORY-LOW" if isinstance(exc, MemoryError) else
                      "UI-ADMIN-MODEL-COMPANY-DISABLED" if isinstance(exc, PermissionError) else
                      str(exc) if isinstance(exc, ValueError) and str(exc).startswith("UI-ADMIN-MODEL-") else
                      getattr(exc, "message_id", None) or "UI-ADMIN-MODEL-START-FAILED")
            with self._lock:
                self._state, self._reason_id = "failed", str(reason)
                if isinstance(exc, MemoryError):
                    self._reason_values = {"required": int(getattr(exc, "required", 0)),
                                           "available": int(getattr(exc, "available", 0))}
            _LOG.warning("model_choice_failed reason=%s", type(exc).__name__)
            return False

    def _start_monitor(self) -> None:
        if self._active_process is None:
            return
        self._monitor_stop.clear()
        self._monitor = threading.Thread(target=self._monitor_process, daemon=True)
        self._monitor.start()

    def _monitor_process(self) -> None:
        while not self._monitor_stop.wait(float(self._setting("monitor_poll_seconds"))):
            process = self._active_process
            proc = getattr(process, "proc", None)
            if proc is None or proc.poll() is None:
                continue
            with self._lock:
                if self._restart_count >= int(self._setting("restart_limit")):
                    self._state, self._reason_id = "failed", "UI-ADMIN-MODEL-CRASHED"
                    self._active_adapter = None
                    process.stop()
                    return
                self._restart_count += 1
                choice = dict(self._choice)
            if not self.test_choice(**choice, reset_restart_count=False):
                process.stop()
                with self._lock:
                    self._active_adapter = self._active_process = None
                    self._state, self._reason_id = "failed", "UI-ADMIN-MODEL-CRASHED"
            return

    def start(self) -> None:
        try:
            cfg = self.config_service.load()
        except Exception as exc:
            with self._lock:
                self._state, self._reason_id = "failed", "UI-ADMIN-MODEL-START-FAILED"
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
            self.test_choice(source="local", model_file=Path(str(model_file)))
        else:
            self.test_choice(source="company", endpoint=str(endpoint))

    def stop(self) -> None:
        self._monitor_stop.set()
        monitor = self._monitor
        if monitor is not None and monitor is not threading.current_thread():
            monitor.join(timeout=float(self._setting("shutdown_timeout_sec")))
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
            return None if self._state == "failed" else self._active_adapter  # "failed": this module's own state id, a technical constant

    def state(self) -> tuple[str, str]:
        """(this module's state id, the chosen model file's name without ending; "" for a company server or no choice)."""
        with self._lock:
            chosen = str(self._choice.get("model_file", ""))
            return self._state, Path(chosen).stem if chosen else ""

    def model_file_path(self, name: str) -> Path:
        clean_name = Path(name).name
        return self.data_dir / str(self._setting("model_folder")) / clean_name

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            selected = dict(self._choice)
            state, reason = self._state, self._reason_id
        folder = self.data_dir / str(self._setting("model_folder"))
        files = []
        free = self.memory_probe()
        reserve = int(self._setting("memory_reserve_bytes"))
        if folder.is_dir():
            for path in sorted(folder.glob("*.gguf"), key=lambda item: item.name.casefold()):
                size = path.stat().st_size
                files.append({"name": path.name, "size": size,
                              "fits": memory_fit(size, free, reserve, float(self._setting("tight_memory_ratio")))})
        return {"state": state, "reason_id": reason, "reason_values": dict(self._reason_values),
                "selected": selected, "files": tuple(files),
                "free_memory": free, "model_folder_name": str(self._setting("model_folder"))}
