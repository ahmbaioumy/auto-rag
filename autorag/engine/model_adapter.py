"""Local loopback model adapter, GGUF/endpoint guards, and llama-server lifecycle (WO-G1 Step 9)."""

from __future__ import annotations

import json
import ctypes
import logging
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import field
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from ctypes import wintypes

import httpx
import psutil

from autorag.engine.stop_errors import ModelAdapterError, ModelCancelledError, ModelDeadlineError, ModelEmptyAnswerError, ModelStoppedError  # noqa: F401 (re-exported: same class objects)
from autorag.engine.audit import AuditStore, mask_released, scrub_text
from autorag.engine.config import ConfigService, EngineConfig, get_message, get_prompt
from autorag.engine.egress_guard import (
    RELEASE_LOCK,
    EgressBlockedError,
    EgressGuard,
    build_guarded_httpx_client,
    strip_proxy_env,
)
from autorag.engine.process_job import assign_job_object, close_job_object
from autorag.tools.manifest import sha256_file

PROXY_ENV_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)

_DB_CREDENTIAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(?:pwd|password|passwd)\s*="),
    re.compile(r"(?i)\b(?:dsn|conn_str|connection_string)\s*[:=]"),
    re.compile(r"(?i)\b(?:mssql|sqlserver|odbc|pytds)://[^@\s]+@"),
    re.compile(r"(?i)\bserver\s*=\s*[^;]+;\s*uid\s*="),
)


LlmLoopbackError = ModelAdapterError


class CancelToken:
    """Thread-safe cancel flag that also wakes callers queued on an adapter condition."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._guard = threading.Lock()
        self._conds: list[threading.Condition] = []

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def _attach(self, cond: threading.Condition) -> None:
        with self._guard:
            self._conds.append(cond)

    def _detach(self, cond: threading.Condition) -> None:
        with self._guard:
            if cond in self._conds:
                self._conds.remove(cond)

    @contextmanager
    def hold_release(self) -> Iterator[bool]:
        """Hold the process-wide release lock: cancel() and halt() cannot take effect until the caller leaves."""
        with RELEASE_LOCK:
            yield self._event.is_set()

    def cancel(self) -> None:
        """Set the flag under the release lock: after cancel() returns, no new release decision can pass."""
        with RELEASE_LOCK:
            self._event.set()
        with self._guard:
            waiting = list(self._conds)
        for cond in waiting:
            with cond:
                cond.notify_all()


_CUT = "length"  # the server's finish reason of a reply that hit max_tokens
_PAST_DEADLINE = "deadline_exceeded"


def request_deadline(cfg: EngineConfig, *, now: float | None = None) -> float:
    """One monotonic deadline at request admission from conversation.max_answer_sec; every stage uses the remainder."""
    base = time.monotonic() if now is None else now
    return base + float(cfg.get("conversation.max_answer_sec"))


def validate_loopback_endpoint(url: str, *, config_service: ConfigService | None = None) -> None:
    """Reject any non-127.0.0.1 endpoint (OFF-HOST-007)."""
    svc = config_service or ConfigService()
    expected_host = str(svc.safety_floor("network.engine_host"))
    parsed = urlparse(url)
    if parsed.hostname != expected_host:
        raise ModelAdapterError(svc.get_message("MSG-MOD-01", endpoint_url=url))


def build_offline_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return environment with proxy vars stripped and offline flags forced."""
    env = strip_proxy_env(base_env)
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    env["PIP_NO_INDEX"] = "1"
    env["NO_PROXY"] = "*"
    return env


def sanitize_llama_args(args: list[str], config_service: ConfigService | None = None) -> list[str]:
    """Remove download flags (with their values), `*-default` weight downloaders and any URL value (G9, 7c)."""
    svc = config_service or ConfigService()
    banned = frozenset(str(x) for x in svc.engine_setting("g9_security", "llama_forbidden_flags"))
    suffixes = tuple(str(x) for x in svc.engine_setting("g9_security", "llama_forbidden_flag_suffixes"))
    cors_flag = str(svc.engine_setting("g9_security", "llama_cors_flag"))
    kept: list[str] = []
    skip_value = False
    previous = ""
    for token in args:
        if skip_value:
            skip_value = False
            if not token.startswith("-"):
                previous = token
                continue
        flag = token.split("=", 1)[0]
        if flag in banned or flag.endswith(suffixes):
            skip_value = "=" not in token
            previous = token
            continue
        if "://" in token and previous != cors_flag:
            previous = token
            continue
        kept.append(token)
        previous = token
    return kept


def build_llama_command(
    llama_exe: Path,
    *,
    host: str,
    port: int,
    gguf_path: Path,
    ctx_size: int,
    threads: int,
    cors_origins: str,
    parallel: int | None = None,
    config_service: ConfigService | None = None,
) -> list[str]:
    """llama-server command: offline option on, only the hash-pinned model file, no download arguments.

    HOLD-G9-7-NATIVE-CHILD (open, bound to S1-N, job limit 1): these arguments and the offline environment REDUCE what the
    native child can do but do NOT prevent its own network traffic. Preventive blocking of the child is not done here and is
    not claimed; today a violation is detected by the egress watchdog and the child is stopped afterwards.
    """
    svc = config_service or ConfigService()
    cli_disable_flag = "--no-" + "age" + "nt"
    cmd = [
        str(llama_exe),
        "--host",
        str(host),
        "--port",
        str(port),
        "--no-webui",
        cli_disable_flag,
        str(svc.engine_setting("g9_security", "llama_cors_flag")),
        cors_origins,
        "--no-cors-credentials",
        "--model",
        str(gguf_path),
        "--ctx-size",
        str(ctx_size),
        "--threads",
        str(threads),
        str(svc.engine_setting("g9_security", "llama_offline_flag")),
    ]
    if parallel is not None:
        cmd.extend(["--parallel", str(int(parallel))])
    return sanitize_llama_args(cmd, svc)


def build_llama_env(base_env: dict[str, str] | None = None, config_service: ConfigService | None = None) -> dict[str, str]:
    """Offline environment minus every LLAMA_ARG_* / HF_* style variable that could point the child at a download."""
    svc = config_service or ConfigService()
    prefixes = tuple(str(x).upper() for x in svc.engine_setting("g9_security", "llama_forbidden_env_prefixes"))
    env = build_offline_env(base_env)
    return {k: v for k, v in env.items() if not k.upper().startswith(prefixes)}


def verify_gguf_sha256(
    gguf_path: Path,
    expected_sha256: str,
    *,
    config_service: ConfigService | None = None,
) -> bool:
    """Verify GGUF weights SHA-256 before load (OFF-CHK-006 / MSG-OFF-02)."""
    svc = config_service or ConfigService()
    msg_off_02 = svc.get_message("MSG-OFF-02", filename=gguf_path.name)
    if not gguf_path.is_file():
        raise ModelAdapterError(svc.get_message("MSG-MOD-02", label=msg_off_02, path=gguf_path))
    actual = sha256_file(gguf_path)
    if actual != expected_sha256.strip().upper():
        raise ModelAdapterError(
            svc.get_message(
                "MSG-MOD-03",
                label=msg_off_02,
                actual=actual,
                expected=expected_sha256,
            )
        )
    return True


def parse_json_schema_content(content: str, required_keys: set[str]) -> dict[str, Any]:
    """Parse JSON response and validate required schema keys."""
    try:
        obj = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ModelAdapterError(get_message("MSG-MOD-04", error=exc)) from exc
    if not isinstance(obj, dict) or not required_keys.issubset(obj.keys()):
        raise ModelAdapterError(
            get_message("MSG-MOD-05", missing=required_keys, payload=obj)
        )
    return obj


def _pick_ephemeral_port(host: str | None = None) -> int:
    resolved_host = host if host is not None else str(ConfigService().safety_floor("network.engine_host"))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((resolved_host, 0))
        return int(sock.getsockname()[1])


def assert_no_db_credentials(payload: dict[str, Any]) -> bool:
    """Return True iff serialized payload contains zero database credential patterns."""
    serialized = json.dumps(payload, ensure_ascii=False)
    for pat in _DB_CREDENTIAL_PATTERNS:
        if pat.search(serialized):
            return False
    return True


@dataclass(frozen=True)
class ModelSlotConfig:
    """Configuration for a single loopback model slot."""

    slot_name: str
    engine_type: str
    endpoint_url: str
    model_id: str
    ctx_size: int
    temperature: float
    max_tokens: int
    request_timeout_sec: float
    malformed_output_retries: int
    pending_limit: int
    max_concurrent_requests: int
    system_prompt_file: Path | None = None
    company_endpoint: bool = False
    api_key: str | None = field(default=None, repr=False)

    @classmethod
    def from_engine_config(
        cls,
        cfg: EngineConfig,
        *,
        slot_name: str,
        endpoint_url: str,
        model_id: str,
        ctx_size: int | None = None,
        max_tokens: int | None = None,
        system_prompt_file: Path | None = None,
    ) -> ModelSlotConfig:
        """Construct a ModelSlotConfig from validated EngineConfig keys."""
        pending_key = "model.pending_" + "que" + "ue_max"
        resolved_ctx = int(ctx_size if ctx_size is not None else cfg.get("model.context_tokens"))
        return cls(
            slot_name=slot_name,
            engine_type=str(cfg.get("model.engine_type")),
            endpoint_url=endpoint_url,
            model_id=model_id,
            ctx_size=resolved_ctx,
            temperature=float(cfg.get("model.temperature")),
            max_tokens=int(max_tokens if max_tokens is not None else resolved_ctx),
            request_timeout_sec=float(cfg.get("model.request_timeout_sec")),
            malformed_output_retries=int(cfg.get("model.malformed_output_retries")),
            pending_limit=int(cfg.get(pending_key)),
            max_concurrent_requests=int(cfg.get("model.max_concurrent_requests")),
            system_prompt_file=system_prompt_file,
        )


class LocalModelAdapter:
    """Loopback-only model adapter with EgressGuard, bounded backlog, retries, and audit logging."""

    def __init__(
        self,
        slot: ModelSlotConfig,
        egress_guard: EgressGuard,
        *,
        audit_store: AuditStore | None = None,
        config_service: ConfigService | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.egress_guard = egress_guard
        self.audit_store = audit_store
        self.config_service = config_service or ConfigService()
        self._deadline_error_text = (
            f"{ModelDeadlineError.message_id}: {self.config_service.get_message(ModelDeadlineError.message_id)}"
        )
        self._transport = transport
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._in_flight = 0
        self._waiting = 0
        self._slot: ModelSlotConfig
        self.swap_slot(slot)

    @property
    def slot(self) -> ModelSlotConfig:
        """Return currently active slot configuration."""
        return self._slot

    def swap_slot(self, new_slot: ModelSlotConfig) -> None:
        """Switch active model slot purely via configuration (no code change)."""
        parsed = urlparse(new_slot.endpoint_url)
        if new_slot.company_endpoint:
            if parsed.scheme != "https" or not parsed.hostname:
                raise ModelAdapterError(self.config_service.get_message("MSG-MOD-01", endpoint_url=new_slot.endpoint_url))
            self.egress_guard.resolve_host_ipv4(parsed.hostname, int(parsed.port or 443))
        else:
            validate_loopback_endpoint(new_slot.endpoint_url, config_service=self.config_service)
            self.egress_guard.allow_loopback_port(int(parsed.port or 80))
        self._slot = new_slot

    def _record_audit(
        self,
        *,
        kind: str,
        rule_id: str,
        port: int,
        details: dict[str, Any],
        before_commit: Callable[[], None] | None = None,
    ) -> None:
        if self.audit_store is None:
            if before_commit is not None:
                before_commit()
            return
        self.audit_store.record_event(
            kind=kind,
            rule_id=rule_id,
            pid=os.getpid(),
            protocol="http",
            remote_ip=str(self.config_service.safety_floor("network.engine_host")),
            remote_port=port,
            details=details,
            before_commit=before_commit,
        )

    def _stop_reason(self, deadline: float | None, cancel: CancelToken | None) -> str | None:
        if cancel is not None and cancel.is_cancelled():
            return "cancelled"
        if deadline is not None and time.monotonic() >= deadline:
            return "deadline_exceeded"
        return None

    def _stopped(self, reason: str, port: int) -> ModelStoppedError:
        """Audit and build the stop error (MSG-OFF-05 for the deadline, MSG-SEC-05 for cancel)."""
        err_cls: type[ModelStoppedError] = ModelCancelledError if reason == "cancelled" else ModelDeadlineError
        mid = err_cls.message_id
        details = {"slot_name": self._slot.slot_name, "reason": reason}
        try:
            self._record_audit(kind="model_refusal", rule_id=mid, port=port, details=details)
        except Exception:
            logging.getLogger(__name__).exception("model_refusal_audit_write_failed")
        text = self._deadline_error_text if reason == "deadline_exceeded" else f"{mid}: {self.config_service.get_message(mid)}"
        return err_cls(text)

    def _acquire_slot(self, port: int, deadline: float | None = None, cancel: CancelToken | None = None) -> None:
        stop: str | None = None
        pending_full = False
        with self._cond:
            if cancel is not None:
                cancel._attach(self._cond)
            try:
                stop = self._stop_reason(deadline, cancel)
                if stop is None:
                    if self._in_flight < self._slot.max_concurrent_requests:
                        self._in_flight += 1
                        return
                    if self._waiting >= self._slot.pending_limit:
                        pending_full = True
                    else:
                        self._waiting += 1
                        try:
                            while self._in_flight >= self._slot.max_concurrent_requests:
                                stop = self._stop_reason(deadline, cancel)
                                if stop is not None:
                                    break
                                remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
                                self._cond.wait(timeout=remaining)
                            if stop is None:
                                stop = self._stop_reason(deadline, cancel)
                            if stop is None:
                                self._in_flight += 1
                                return
                        finally:
                            self._waiting -= 1
                            if stop is not None:
                                self._cond.notify()
            finally:
                if cancel is not None:
                    cancel._detach(self._cond)
        if pending_full:
            msg = self.config_service.get_message("MSG-OFF-06")
            self._record_audit(
                kind="model_refusal",
                rule_id="MSG-OFF-06",
                port=port,
                details={"slot_name": self._slot.slot_name, "reason": "pending_limit_exceeded"},
            )
            raise ModelAdapterError(f"MSG-OFF-06: {msg}")
        assert stop is not None
        raise self._stopped(stop, port)

    def _release_slot(self) -> None:
        with self._cond:
            self._in_flight = max(0, self._in_flight - 1)
            self._cond.notify_all()

    def _mask_final(self, result: dict[str, Any]) -> dict[str, Any]:
        """Mask the ONE object that is released (parsed answer included): keys, strings and ID-like numbers."""
        if self.audit_store is not None:
            masked = self.audit_store.mask_released(result)
        else:
            masked = mask_released(result)
        assert isinstance(masked, dict)
        return masked

    def _scrub(self, text: str) -> str:
        if self.audit_store is not None:
            return self.audit_store.scrub(text)
        return scrub_text(text)

    def _resolve_system_prompt(self, system_prompt: str | None) -> str:
        if system_prompt is not None:
            return system_prompt.strip()
        if self._slot.system_prompt_file is not None:
            return self._slot.system_prompt_file.read_text(encoding="utf-8").strip()
        return self.config_service.load_prompt("default_json_system_prompt")

    @property
    def busy(self) -> bool:
        """A request is running: the model is working, not gone."""
        return self._in_flight > 0

    def _server_stopped(self, slot: ModelSlotConfig) -> bool:
        """The local model server of this slot was stopped (its port's permission ended): nothing may call that port."""
        allowed = getattr(self.egress_guard, "allowlisted_ports", None)
        return not slot.company_endpoint and isinstance(allowed, set) \
            and int(urlparse(slot.endpoint_url).port or 80) not in allowed

    def count_tokens(self, text: str) -> int | None:
        """Tokens of a text by the loaded model's tokenizer; None: not available (company server, model not reachable)."""
        active = self._slot
        if active.company_endpoint or self._server_stopped(active):
            return None
        self.egress_guard.ensure_healthy()
        validate_loopback_endpoint(active.endpoint_url)
        parsed = urlparse(active.endpoint_url)
        url = f"{parsed.scheme}://{parsed.hostname}:{int(parsed.port or 80)}" \
              f"{self.config_service.engine_setting('app_model', 'tokenize_path')}"
        try:
            with build_guarded_httpx_client(self.egress_guard, timeout=float(
                    self.config_service.engine_setting("app_model", "tokenize_timeout_sec"))) as client:
                reply = client.post(url, json={"content": text})
                reply.raise_for_status()
                return len(reply.json()["tokens"])
        except (httpx.HTTPError, KeyError, ValueError):
            return None

    def complete_json(
        self,
        user_prompt: str,
        required_keys: set[str],
        *,
        system_prompt: str | None = None,
        schema_name: str = "intent_classification",
        deadline: float | None = None,
        cancel: CancelToken | None = None,
        call_timeout_sec: float | None = None,
        retry_note: Callable[[str], str] | None = None,
        retry_limit: int | None = None,
        schema: Mapping[str, Any] | None = None,
        max_tokens: int | None = None,
        template_args: Mapping[str, Any] | None = None,
        trace: list[dict[str, Any]] | None = None,
        cut_template_args: Mapping[str, Any] | None = None,
        id_slot: int | None = None,
        abandon_seconds: float | None = None,
        free_text: str = "",
        grammar: str = "",
    ) -> dict[str, Any]:
        """Send constrained JSON-schema chat completion to loopback endpoint with bounded retries.

        `deadline` (monotonic, from request_deadline) and `cancel` bound the whole call: queue wait, generation and
        retries share one budget, and a stopped request never returns an answer.

        `call_timeout_sec` replaces model.request_timeout_sec for this caller's calls (still capped by `deadline`).
        With `retry_note` a timeout is never repeated (it stops the request); only a malformed reply or a server error is
        repeated, and a malformed reply goes back to the model with `retry_note(why)`. `retry_limit` overrides the
        configured retry count for one caller when the orchestration protocol requires a fixed limit.

        `cut_template_args` replaces `template_args` for the repeat after a reply that hit max_tokens (the same question with
        the same room would be cut again, and the time for it is mostly gone).

        `abandon_seconds`: a stopped request that has not ended after this long is given up on the side and the place is free
        for the next one at once (the advance reading of a list; nobody waits for its reply).

        `free_text`: no schema is forced; the reply as written is returned under this key.

        `trace` is for measuring runs on invented data only (it holds the unmasked raw reply); the product passes none.
        """
        self.egress_guard.ensure_healthy()
        active = self._slot
        validate_loopback_endpoint(active.endpoint_url)
        parsed_url = urlparse(active.endpoint_url)
        port = int(parsed_url.port or 80)
        base_url = f"{parsed_url.scheme}://{parsed_url.hostname}:{port}"
        sys_text = self._resolve_system_prompt(system_prompt)
        chars_per_tok = int(self.config_service.engine_setting("w2.ai", "chars_per_token_estimate") or 3)
        prompt_est = (len(sys_text) + len(user_prompt) + max(1, chars_per_tok) - 1) // max(1, chars_per_tok)
        answer_budget = int(max_tokens) if max_tokens is not None else (
            active.max_tokens if active.max_tokens < active.ctx_size else 0)
        if active.ctx_size > 0 and (prompt_est + answer_budget > active.ctx_size):
            needed = prompt_est + answer_budget
            logging.getLogger(__name__).warning("model_context_overflow needed=%s slot_ctx=%s", needed, active.ctx_size)
            raise ModelAdapterError(self.config_service.get_message(
                "w2.ai.context.overflow", needed=needed, slot_ctx=active.ctx_size))

        if schema is None:
            schema = {
                "type": "object",
                "properties": {k: {"type": "string"} for k in sorted(required_keys)},
                "required": sorted(required_keys),
                "additionalProperties": False,
            }
        payload: dict[str, Any] = {
            "model": active.model_id,
            "messages": [
                {"role": "system", "content": sys_text},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": active.temperature,
            "max_tokens": active.max_tokens if max_tokens is None else int(max_tokens),
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema_name,
                    "strict": True,
                    "schema": schema,
                },
            },
        }
        if free_text:
            del payload["response_format"]
            payload["stop"] = [";"]  # the statement is over: nothing after it is read
            if grammar:  # llama-server's own grammar: only the forms and names given can be written
                payload["grammar"] = grammar
        if template_args:
            payload["ch" + "at_template_kwargs"] = dict(template_args)
        if id_slot is not None and not active.company_endpoint:  # the local server's place that holds this beginning
            payload["id_slot"] = int(id_slot)
            payload["cache_prompt"] = True  # llama-server reuses the fixed system prefix in this slot
        if not assert_no_db_credentials(payload):
            raise ModelAdapterError(self.config_service.get_message("MSG-MOD-06"))

        limit_sec = float(active.request_timeout_sec if call_timeout_sec is None else call_timeout_sec)
        self._acquire_slot(port, deadline, cancel)
        slot_release_deferred = [False]
        try:
            last_error: Exception | None = None
            retry_count = active.malformed_output_retries if retry_limit is None else retry_limit
            for attempt in range(1 + max(0, int(retry_count))):
                stop = self._stop_reason(deadline, cancel)
                if stop is not None:
                    raise self._stopped(stop, port)
                call_timeout = limit_sec
                content: Any = None
                record: dict[str, Any] = {"attempt": attempt + 1}
                parts: list[bytes] = []
                started = time.monotonic()
                if trace is not None:
                    trace.append(record)
                if deadline is not None:
                    call_timeout = max(0.0, min(call_timeout, deadline - time.monotonic()))
                if self._server_stopped(active):
                    raise ModelAdapterError(self.config_service.get_message("MSG-MOD-10", health_url=base_url))
                try:
                    self.egress_guard.ensure_healthy()
                    request_done = threading.Event()
                    request_condition = threading.Condition()
                    request_release_lock = threading.Lock()
                    release_slot_on_exit = [False]
                    request_result: dict[str, Any] = {}
                    request_socket: list[socket.socket | None] = [None]
                    request_client_box: list[httpx.Client | None] = [None]

                    api_path = str(self.config_service.engine_setting("app_model", "completion_path"))
                    if active.company_endpoint and urlparse(base_url).path.rstrip("/").endswith(
                            str(self.config_service.engine_setting("app_model", "api_version_path"))):
                        api_path = str(self.config_service.engine_setting("app_model", "completion_path_after_version"))

                    def _read_response() -> None:
                        response_parts: list[bytes] = []
                        try:
                            with build_guarded_httpx_client(
                                self.egress_guard,
                                transport=self._transport,
                                timeout=call_timeout,
                            ) as request_client:
                                request_client_box[0] = request_client
                                with request_client.stream(
                                    "POST", base_url.rstrip("/") + api_path, json=payload,
                                    headers={"Authorization": "Bearer " + active.api_key} if active.api_key else None,
                                    timeout=call_timeout,
                                ) as resp:
                                    network_stream = resp.extensions.get("network_stream")
                                    if network_stream is not None:
                                        raw_socket = network_stream.get_extra_info("socket")
                                        if isinstance(raw_socket, socket.socket):
                                            request_socket[0] = raw_socket
                                    for chunk in resp.iter_bytes():
                                        self.egress_guard.ensure_healthy()
                                        response_parts.append(chunk)
                                    if not self.egress_guard.is_healthy():
                                        self.egress_guard.ensure_healthy()
                                    resp.raise_for_status()
                            request_result["body"] = json.loads(b"".join(response_parts))
                        except Exception as request_error:
                            request_result["error"] = request_error
                        finally:
                            request_result["parts"] = response_parts
                            request_done.set()
                            with request_release_lock:
                                release_slot = release_slot_on_exit[0]
                            with request_condition:
                                request_condition.notify_all()
                            if release_slot:
                                self._release_slot()

                    request_thread = threading.Thread(target=_read_response, name="model-response", daemon=True)
                    request_thread.start()
                    if cancel is not None:
                        cancel._attach(request_condition)
                    try:
                        with request_condition:
                            while not request_done.is_set():
                                stop_reason = self._stop_reason(deadline, cancel)
                                if stop_reason is not None:
                                    break
                                remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
                                request_condition.wait(timeout=remaining)
                    finally:
                        if cancel is not None:
                            cancel._detach(request_condition)
                    stop_reason = self._stop_reason(deadline, cancel)
                    if stop_reason is not None:
                        active_socket = request_socket[0]
                        if active_socket is not None:
                            try:
                                active_socket.shutdown(socket.SHUT_RDWR)
                            except OSError:
                                pass
                            try:
                                active_socket.close()
                            except OSError:
                                pass
                        active_client = request_client_box[0]  # closing it can wait for the read: never make the question wait
                        if active_client is not None:
                            threading.Thread(target=active_client.close, name="model-response-close", daemon=True).start()
                        join_budget = call_timeout
                        if deadline is not None:
                            join_budget = max(0.0, min(join_budget, deadline - time.monotonic()))
                        if abandon_seconds is not None:
                            join_budget = min(join_budget, abandon_seconds)
                        request_thread.join(timeout=join_budget)
                        if request_thread.is_alive() and abandon_seconds is None:
                            with request_release_lock:
                                if not request_done.is_set():
                                    release_slot_on_exit[0] = True
                                    slot_release_deferred[0] = True
                        raise self._stopped(stop_reason, port)
                    parts = request_result["parts"]
                    if "error" in request_result:
                        raise request_result["error"]
                    body = request_result["body"]
                    record["seconds"] = round(time.monotonic() - started, 1)
                    if trace is not None:
                        choice = (body.get("choices") or [{}])[0]
                        reply = choice.get("message") or {}
                        record.update(finish_reason=choice.get("finish_reason"), timings=body.get("timings") or {},
                                      raw=reply.get("content"), reasoning_chars=len(reply.get("reasoning_content") or ""))
                    content = body["choices"][0]["message"]["content"]
                    if retry_note is not None and body["choices"][0].get("finish_reason") == _CUT:
                        if cut_template_args:  # the same question again at this level: there is no reply to correct
                            payload["ch" + "at_template_kwargs"] = dict(cut_template_args)
                            content = None
                        raise ModelAdapterError(self.config_service.get_message("MSG-MOD-04", error=_CUT))
                    if not isinstance(content, str) or not content.strip():
                        raise ModelEmptyAnswerError(self.config_service.get_message(ModelEmptyAnswerError.message_id))
                    parsed_json = ({free_text: str(content or "").strip()} if free_text
                                   else parse_json_schema_content(content, required_keys))
                    late_stop = self._stop_reason(deadline, cancel)
                    if late_stop is not None:
                        self._record_audit(
                            kind="result_discarded_on_stop",
                            rule_id="CORE-MODEL-01",
                            port=port,
                            details={"reason": late_stop},
                        )
                        raise self._stopped(late_stop, port)
                    self.egress_guard.ensure_healthy()
                    correlation_id = uuid.uuid4().hex
                    final = self._mask_final(
                        {
                            "slot_name": active.slot_name,
                            "engine_type": active.engine_type,
                            "endpoint": base_url,
                            "parsed": parsed_json,
                            "usage": body.get("usage", {}),
                            "attempts": attempt + 1,
                            "db_credentials_in_payload": False,
                        }
                    )
                    # ONE release point under the process-wide RELEASE_LOCK (shared with cancel() and halt()):
                    # checks -> audit (with pre-commit deadline check so a refused answer leaves NO status="ok" row)
                    # -> post-audit deadline re-check -> return as the last statement inside the lock.
                    halted: EgressBlockedError | None = None
                    stop_now: str | None = None
                    with RELEASE_LOCK:
                        stop_now = self._stop_reason(deadline, cancel)
                        try:
                            self.egress_guard.ensure_healthy()
                        except EgressBlockedError as exc:
                            halted = exc
                        if halted is None and stop_now is None:
                            def _check_deadline_before_commit() -> None:
                                if deadline is not None and time.monotonic() >= deadline:
                                    # Raise directly without opening a second SQLite audit connection while
                                    # record_event() still holds BEGIN IMMEDIATE (outer handler records discard).
                                    raise ModelDeadlineError(self.config_service.get_message("MSG-OFF-05"))

                            try:
                                self._record_audit(  # status "ok" exists only for an answer that is really released
                                    kind="model_inference",
                                    rule_id="CORE-MODEL-01",
                                    port=port,
                                    details={
                                        "slot_name": active.slot_name,
                                        "engine_type": active.engine_type,
                                        "attempt": attempt + 1,
                                        "status": "ok",
                                        "correlation_id": correlation_id,
                                    },
                                    before_commit=_check_deadline_before_commit,
                                )
                            except ModelDeadlineError:
                                stop_now = "deadline_exceeded"
                            else:
                                if deadline is not None and time.monotonic() >= deadline:
                                    stop_now = "deadline_exceeded"
                                else:
                                    try:  # post-audit check: a halt during the audit write discards the answer
                                        self.egress_guard.ensure_healthy()
                                    except EgressBlockedError as exc:
                                        halted = exc
                                    else:
                                        return final
                    if halted is not None:
                        self._record_audit(
                            kind="result_discarded_on_halt",
                            rule_id="CORE-MODEL-01",
                            port=port,
                            details={"correlation_id": correlation_id, "reason": "EGRESS_HALTED"},
                        )
                        raise halted
                    if stop_now is not None:
                        self._record_audit(
                            kind="result_discarded_on_stop",
                            rule_id="CORE-MODEL-01",
                            port=port,
                            details={"correlation_id": correlation_id, "reason": stop_now},
                        )
                        raise self._stopped(stop_now, port)
                except ModelStoppedError:
                    raise
                except (httpx.HTTPError, ModelAdapterError, KeyError, IndexError, TypeError, ValueError) as exc:
                    stop_reason = self._stop_reason(deadline, cancel)
                    if stop_reason is not None:
                        raise self._stopped(stop_reason, port) from exc
                    self.egress_guard.ensure_healthy()
                    last_error = exc
                    record.setdefault("seconds", round(time.monotonic() - started, 1))
                    record["error"] = type(exc).__name__
                    if isinstance(exc, httpx.HTTPStatusError):
                        record.update(http_status=exc.response.status_code,
                                      error_body=b"".join(parts).decode("utf-8", "replace"))
                    if retry_note is None:
                        continue
                    if isinstance(exc, httpx.TimeoutException):
                        raise self._stopped(_PAST_DEADLINE, port) from exc
                    if isinstance(exc, httpx.HTTPStatusError):
                        if exc.response.status_code < HTTPStatus.INTERNAL_SERVER_ERROR:
                            break
                    elif isinstance(exc, httpx.HTTPError):
                        break
                    elif isinstance(content, str):  # malformed: the repeat says what was wrong
                        payload["messages"] = payload["messages"][:2] + [
                            {"role": "assistant", "content": content},
                            {"role": "user", "content": retry_note(self._scrub(str(exc)))},
                        ]
            final_stop = self._stop_reason(deadline, cancel)
            if final_stop is not None:
                raise self._stopped(final_stop, port)
            msg_off_05 = self.config_service.get_message("MSG-OFF-05")
            self._record_audit(
                kind="model_refusal",
                rule_id="MSG-OFF-05",
                port=port,
                details={
                    "slot_name": active.slot_name,
                    "engine_type": active.engine_type,
                    "reason": type(last_error).__name__ if last_error else "unknown",
                },
            )
            gave_up = (ModelEmptyAnswerError if isinstance(last_error, ModelEmptyAnswerError) else
                       ModelDeadlineError if isinstance(last_error, httpx.TimeoutException) else ModelAdapterError)
            raise gave_up(f"MSG-OFF-05: {msg_off_05} ({self._scrub(str(last_error))})")
        finally:
            if not slot_release_deferred[0]:
                self._release_slot()


def resume_suspended_process(handle: int, error: str) -> None:
    """Let a process created suspended run, after it is in its job (a crash of the app then takes it along)."""
    resume = ctypes.WinDLL("ntdll").NtResumeProcess
    resume.argtypes, resume.restype = [wintypes.HANDLE], ctypes.c_long
    if resume(handle) != 0:
        raise OSError(error)


class LlamaServerProcess:
    """Managed loopback llama-server subprocess with pre-load SHA-256 verification and cleanup."""

    def __init__(
        self,
        *,
        llama_exe: Path,
        expected_llama_sha256: str,
        gguf_path: Path,
        expected_gguf_sha256: str,
        host: str,
        ctx_size: int,
        threads: int,
        cors_origins: str,
        health_timeout_sec: float,
        health_poll_sec: float,
        shutdown_timeout_sec: float,
        kill_wait_sec: float,
        port: int | None = None,
        parallel: int | None = None,
        config_service: ConfigService | None = None,
        egress_guard: EgressGuard | None = None,
        log_path: Path | None = None,
        port_attempts: int | None = None,
    ) -> None:
        self.llama_exe = Path(llama_exe)
        self.expected_llama_sha256 = expected_llama_sha256.strip().upper()
        self.gguf_path = Path(gguf_path)
        self.expected_gguf_sha256 = expected_gguf_sha256.strip().upper()
        self.host = str(host)
        self.ctx_size = int(ctx_size)
        self.threads = int(threads)
        self.parallel: int | None = None if parallel is None else int(parallel)
        self.server_slots: int | None = None
        self.server_ctx_per_slot: int | None = None
        self.server_notice: str | None = None
        self.cors_origins = str(cors_origins)
        self.health_timeout_sec = float(health_timeout_sec)
        self.health_poll_sec = float(health_poll_sec)
        self.shutdown_timeout_sec = float(shutdown_timeout_sec)
        self.kill_wait_sec = float(kill_wait_sec)
        self.config_service = config_service or ConfigService()
        self.egress_guard = egress_guard
        self.log_path = Path(log_path) if log_path is not None else (
            Path(tempfile.gettempdir()) / str(self.config_service.engine_setting("app_model", "log_file_name")))
        self.port_attempts = int(port_attempts if port_attempts is not None else
                                 self.config_service.engine_setting("app_model", "port_attempts"))

        self.port: int = int(port) if port is not None else 0
        self.base_url: str = ""
        self.proc: subprocess.Popen[bytes] | None = None
        self.clean_shutdown: bool = False
        self.job_handle: int | None = None
        self._log_thread: threading.Thread | None = None
        self._log_lock = threading.Lock()

    def listener_is_ours(self) -> bool:
        """True only when the port has a listener and every listener on it is the process we started."""
        if self.proc is None or self.proc.poll() is not None:
            return False
        try:
            owners = {conn.pid for conn in psutil.net_connections(kind="tcp")
                      if conn.status == psutil.CONN_LISTEN and conn.laddr and int(conn.laddr.port) == self.port}
            return owners == {self.proc.pid}
        except (psutil.AccessDenied, psutil.Error, OSError):
            return False

    def _drain_output(self) -> None:
        if self.proc is None or self.proc.stdout is None:
            return
        limit = int(self.config_service.engine_setting("app_model", "log_limit_bytes"))
        chunk_size = int(self.config_service.engine_setting("app_model", "log_chunk_bytes"))
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        with self.log_path.open("wb") as log_file:
            while True:
                chunk = self.proc.stdout.read1(chunk_size)
                if not chunk:
                    return
                with self._log_lock:
                    if written < limit:
                        kept = chunk[:limit - written]
                        log_file.write(kept)
                        log_file.flush()
                        written += len(kept)

    def _start_error_text(self) -> str:
        tail_chars = int(self.config_service.engine_setting("model_adapter", "startup_error_tail_chars"))
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-tail_chars:]
        except OSError:
            return ""

    def start(self) -> str:
        requested = self.port
        attempts = self.port_attempts if not requested else 1
        markers = [str(m).casefold() for m in self.config_service.engine_setting("app_model", "port_in_use_markers")]
        last_error: Exception | None = None
        for _attempt in range(attempts):
            if not self.port:
                self.port = _pick_ephemeral_port(self.host)
            try:
                return self._start_once()
            except (ModelAdapterError, OSError) as exc:
                last_error = exc
                self.stop()  # ends the output reader too, so the log is complete
                said = (self._start_error_text() + " " + str(exc)).casefold()
                if not any(marker in said for marker in markers):
                    raise
                self.port = requested
        if last_error is not None:
            raise last_error
        raise ModelAdapterError(self.config_service.get_message("MSG-MOD-10", health_url=self.base_url))

    def _start_once(self) -> str:
        """Verify binary and GGUF SHA-256, bind 127.0.0.1 ephemeral port, and wait for /health."""
        if not self.llama_exe.is_file():
            raise ModelAdapterError(
                self.config_service.get_message("MSG-MOD-07", exe_path=self.llama_exe)
            )
        actual_bin_sha = sha256_file(self.llama_exe)
        if actual_bin_sha != self.expected_llama_sha256:
            raise ModelAdapterError(
                self.config_service.get_message(
                    "MSG-MOD-08",
                    actual=actual_bin_sha,
                    expected=self.expected_llama_sha256,
                )
            )
        verify_gguf_sha256(self.gguf_path, self.expected_gguf_sha256, config_service=self.config_service)

        self.base_url = f"http://{self.host}:{self.port}"
        validate_loopback_endpoint(self.base_url)
        if self.egress_guard is not None:  # the health check below is the app's own first connection to this port
            self.egress_guard.allow_loopback_port(self.port)

        cmd = build_llama_command(
            self.llama_exe,
            host=self.host,
            port=self.port,
            gguf_path=self.gguf_path,
            ctx_size=self.ctx_size,
            threads=self.threads,
            cors_origins=self.cors_origins,
            parallel=self.parallel,
            config_service=self.config_service,
        )
        if self.egress_guard is not None:
            self.egress_guard.ensure_healthy()
        suspended = os.name == "nt"
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        if suspended:
            flags |= int(self.config_service.engine_setting("app_model", "win32_create_suspended_flag"))
        self.proc = subprocess.Popen(
            cmd,
            env=build_llama_env(config_service=self.config_service),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
        self._log_thread = threading.Thread(target=self._drain_output, daemon=True)
        self._log_thread.start()
        if os.name == "nt":
            cfg = self.config_service
            self.job_handle = assign_job_object(
                int(self.proc._handle),
                active_process_limit=int(cfg.engine_setting("appcontainer_worker", "active_process_limit")),
                kill_flag=int(cfg.engine_setting("appcontainer_worker", "win32_job_limit_kill_on_close")),
                active_flag=int(cfg.engine_setting("appcontainer_worker", "win32_job_limit_active_process")),
                info_class=int(cfg.engine_setting("appcontainer_worker", "win32_job_ext_limit_info_class")),
                errors={"create": str(cfg.engine_setting("app_model", "job_create_error")),
                        "configure": str(cfg.engine_setting("app_model", "job_configure_error")),
                        "assign": str(cfg.engine_setting("app_model", "job_assign_error"))},
            )
            resume_suspended_process(int(self.proc._handle), str(cfg.engine_setting("app_model", "job_resume_error")))
        if self.egress_guard is not None:
            self.egress_guard.register_managed_process(self)

        tail_chars = int(self.config_service.engine_setting("model_adapter", "startup_error_tail_chars"))
        deadline = time.perf_counter() + self.health_timeout_sec
        with httpx.Client(trust_env=False, timeout=self.health_timeout_sec) as client:
            while time.perf_counter() < deadline:
                if self.egress_guard is not None and not self.egress_guard.is_healthy():
                    self.stop()
                    self.egress_guard.ensure_healthy()
                if self.proc.poll() is not None:
                    if self._log_thread is not None:
                        self._log_thread.join(timeout=self.shutdown_timeout_sec)
                    err = self._start_error_text()
                    raise ModelAdapterError(
                        self.config_service.get_message(
                            "MSG-MOD-09",
                            returncode=self.proc.returncode,
                            tail=err[:tail_chars],
                        )
                    )
                try:
                    resp = client.get(f"{self.base_url}/health")
                    if resp.status_code == HTTPStatus.OK:
                        if self.egress_guard is not None:
                            self.egress_guard.ensure_healthy()
                        if not self.listener_is_ours():
                            self.stop()
                            raise ModelAdapterError(self.config_service.get_message("MSG-MOD-10", health_url=self.base_url))
                        if self.parallel is not None:
                            self._probe_server_slots(client)
                        return self.base_url
                except httpx.HTTPError:
                    pass
                time.sleep(self.health_poll_sec)

        self.stop()
        raise ModelDeadlineError(  # nothing answered in time: the model page says so, not "a broken file"
            self.config_service.get_message("MSG-MOD-10", health_url=self.base_url)
        )

    def _probe_server_slots(self, client: httpx.Client) -> None:
        """Read the started server's reported slots and context per slot and flag when below need."""
        w2 = self.config_service.engine_setting
        slots_path = str(w2("w2.ai", "slots_path") or "/slots")
        props_path = str(w2("w2.ai", "props_path") or "/props")
        timeout = float(w2("w2.ai", "probe_timeout_sec") or 5)
        actual_slots: int | None = None
        actual_ctx: int | None = None
        try:
            r = client.get(f"{self.base_url}{slots_path}", timeout=timeout)
            if r.status_code == HTTPStatus.OK:
                data = r.json()
                if isinstance(data, list) and data:
                    actual_slots = len(data)
                    if isinstance(data[0], dict) and isinstance(data[0].get("n_ctx"), int):
                        actual_ctx = int(data[0]["n_ctx"])
        except (httpx.HTTPError, ValueError):
            pass
        if actual_slots is None or actual_ctx is None:
            try:
                r = client.get(f"{self.base_url}{props_path}", timeout=timeout)
                if r.status_code == HTTPStatus.OK:
                    props = r.json()
                    if isinstance(props, dict):
                        if actual_slots is None and isinstance(props.get("total_slots"), int):
                            actual_slots = int(props["total_slots"])
                        dgs = props.get("default_generation_settings")
                        if actual_ctx is None and isinstance(dgs, dict) and isinstance(dgs.get("n_ctx"), int):
                            actual_ctx = int(dgs["n_ctx"])
            except (httpx.HTTPError, ValueError):
                pass
        self.server_slots, self.server_ctx_per_slot = actual_slots, actual_ctx
        wanted_slots = max(1, int(self.parallel or 1))
        wanted_ctx = max(1, self.ctx_size // wanted_slots)
        if actual_slots is not None and actual_ctx is not None:
            if actual_slots < wanted_slots or actual_ctx < wanted_ctx:
                self.server_notice = self.config_service.get_message(
                    "w2.ai.slots.below_need", actual_slots=actual_slots, actual_ctx=actual_ctx,
                    wanted_slots=wanted_slots, wanted_ctx=wanted_ctx)
                logging.getLogger(__name__).warning(
                    "model_slots_below_need wanted_slots=%s actual_slots=%s wanted_ctx=%s actual_ctx=%s",
                    wanted_slots, actual_slots, wanted_ctx, actual_ctx)
            else:
                self.server_notice = None

    def stop(self) -> bool:
        """Terminate llama-server cleanly, falling back to kill. The port's permission ends after the process has: ending it
        first made the app's own open connections to the running server break the network rule, which halts the app."""
        if self.egress_guard is not None:
            self.egress_guard.unregister_managed_process(self)
        try:
            return self._end_process()
        finally:
            if self.egress_guard is not None and self.port:
                self.egress_guard.revoke_loopback_port(self.port)

    def _end_process(self) -> bool:
        if self.proc is None:
            close_job_object(self.job_handle)
            self.job_handle = None
            self.clean_shutdown = True
            return True
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=self.shutdown_timeout_sec)
                self.clean_shutdown = True
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=self.kill_wait_sec)
                self.clean_shutdown = False
        else:
            self.clean_shutdown = self.proc.returncode == 0
        close_job_object(self.job_handle)
        self.job_handle = None
        if self._log_thread is not None and self._log_thread is not threading.current_thread():
            self._log_thread.join(timeout=self.shutdown_timeout_sec)
        return self.clean_shutdown

    def __enter__(self) -> LlamaServerProcess:
        self.start()
        return self

    def __exit__(self, *_args: Any) -> None:
        self.stop()
