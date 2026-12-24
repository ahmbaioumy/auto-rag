"""The app in one process (WO-APP3 point H). Start order: egress guard -> settings -> audit -> stores -> knowledge -> gate -> engine ->
web server on 127.0.0.1; stop in the reverse order.

The web server is made by a factory that is passed in (`ServerFactory`), so this file needs no web framework and is testable
without one. The server gets `AppParts`; its chat route calls `parts.answers.ask(principal_id, conversation_id, question)`.
A first start without any user issues the one-time first-admin token (owner-only file, `BootstrapManager`) and tells the server to
show the existing first-run page; the token, any password and the session key are never logged, printed or put on a command line
(the session key lives in the OS vault).
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import logging
import os
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

import yaml

from autorag.engine import answer_engine as ae
from autorag.engine.config import SETTINGS_LOCK
from autorag.engine import answer_factory as af
from autorag.engine import app_sources as src
from autorag.engine import discovery
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kref
from autorag.engine import pack_validator
from autorag.engine import source_review as src_review
from autorag.engine.audit import AuditStore
from autorag.engine.auth_session import SessionTokenCodec, generate_signing_key
from autorag.engine.auth_store import AuthStore, BootstrapManager, KeyringVault
from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreRefusedError, StoreSettings
from autorag.engine.rights import AuthAcl, AuthPolicySource

_LOG = logging.getLogger("autorag.app")
_SEC = "g9_security"
_APP = "app_main"
STEPS = ("egress", "settings", "audit", "stores", "knowledge", "gate", "engine", "server")


class Server(Protocol):
    def serve(self) -> None: ...  # blocks until the server is told to stop

    def shutdown(self) -> None: ...


@dataclasses.dataclass
class AppParts:
    config: EngineConfig
    config_service: ConfigService
    egress: EgressGuard
    audit: AuditStore
    auth: AuthStore
    store: KnowledgeStore
    answers: Answers
    bootstrap: BootstrapManager
    first_run: bool
    host: str
    port: int
    source: kb.KnowledgeSource | None = None


ServerFactory = Callable[[AppParts], Server]


class Answers:
    """The calls the web server makes. `conversation_id` is kept for the chat page; follow-up memory is a later step.
    `can_release` re-checks the rights of a stored answer before the chat page shows it again (the web layer keeps only the
    rendered fields, so the released resources are remembered here, per user and answer text; unknown = not shown)."""

    def __init__(self, engine: ae.AnswerEngine | None, refusal: str | None, gate: Any = None) -> None:
        self._engine, self._refusal, self._gate = engine, refusal, gate
        self._released: dict[tuple[str, str], set[tuple[str, ...]]] = {}
        self._lock = threading.Lock()

    def ask(self, principal_id: str, conversation_id: str, question: str) -> ae.Answer:
        if self._engine is None:  # no usable source in the settings: never a number
            out = ae.Answer("refused", message_id=self._refusal)
        else:
            out = self._engine.answer(question, principal_id)
        with self._lock:
            for text in _shown_texts(out):
                self._released.setdefault((principal_id, text), set()).add(tuple(out.resources))
        return out

    def can_release(self, principal_id: str, answer: Any) -> bool:
        text = str(answer.get("text", "") if isinstance(answer, Mapping) else getattr(answer, "text", ""))
        with self._lock:
            found = set(self._released.get((principal_id, text), ()))
        if not found:
            return False
        for resources in found:
            if resources and (self._gate is None or not self._gate.check(principal_id, resources).allowed):
                return False
        return True

    def rights_epoch(self) -> str | None:
        return self._gate.epoch() if self._gate is not None else None

    def coordination_lock(self) -> Any:
        return SETTINGS_LOCK


def _shown_texts(out: ae.Answer) -> tuple[str, ...]:
    """The texts the web layer may show for an answer: its text, else its message, else the catalogue text of its id."""
    texts = [t for t in (out.text, out.message) if t]
    if out.message_id:
        texts.append(out.message_id)
        with contextlib.suppress(Exception):
            texts.append(ConfigService().get_message(out.message_id))
    return tuple(dict.fromkeys(texts))


class AppStatus:
    """The status page: engine and answer service state, and per source the last reading time of the active generation."""

    def __init__(self, store: KnowledgeStore, source: kb.KnowledgeSource | None, text: Callable[[str], str]) -> None:
        self._store, self._source, self._text = store, source, text

    def get_status(self, principal_id: str) -> dict[str, Any]:
        generation = self._store.active_generation()
        read_times: dict[str, str] = {}
        if generation is not None and (self._store.gen_dir(generation) / kb.READ_TIMES_FILE).exists():
            with self._store.reader_for(generation) as reader:
                read_times = dict(json.loads(reader.read_file(kb.READ_TIMES_FILE).decode("utf-8")))
        unknown = self._text("UI-UNKNOWN")
        sources = []
        if self._source is not None:
            sid = self._source.source_id
            sources.append({"source": sid, "health": self._text("UI-ENGINE-READY") if sid in read_times else unknown,
                            "last_reading_time": read_times.get(sid, unknown)})
        return {"engine": self._text("UI-ENGINE-READY") if generation is not None else unknown,
                "model": self._text("UI-MODEL-READY"), "sources": sources}


class WebServer:
    """The FastAPI server of autorag/ui/server.py behind the `Server` protocol; imported only when used."""

    def __init__(self, parts: AppParts) -> None:
        from autorag.ui import server as web  # late import: app_main itself needs no web framework

        self._web, self._parts = web, parts
        status = AppStatus(parts.store, parts.source, lambda key: web._text(parts.config_service, key))  # noqa: SLF001
        self.app = web.create_app(parts.config_service, parts.auth, parts.auth.codec, parts.answers, status,
                                  bootstrap=parts.bootstrap if parts.first_run else None)
        # Bound here, exclusively, and known to the network guard: the watchdog accepts what this server accepts.
        self._listener = parts.egress.open_web_listener(parts.port)

    def serve(self) -> None:
        self._web.serve(self.app, self._parts.port, self._parts.host, listener=self._listener)

    def shutdown(self) -> None:
        self._listener.close()  # uvicorn stops on Ctrl+C and returns from serve()


def web_server_factory(parts: AppParts) -> Server:
    return WebServer(parts)


def load_pack(cfg: EngineConfig) -> tuple[Mapping[str, Any], Path | None]:
    """The active domain pack (`knowledge.active_domain_pack` in `knowledge.domain_packs_folder`); none or invalid = an empty pack
    (no measure, so every number is refused)."""
    name = str(cfg.get("knowledge.active_domain_pack") or "")
    if not name:
        return {}, None
    folder = Path(str(cfg.get("knowledge.domain_packs_folder"))) / name
    check = pack_validator.validate_pack(folder)
    if not check.valid:
        _LOG.error("pack_invalid pack=%s", check.pack_id or name)
        return {}, None
    manifest = yaml.safe_load((folder / "manifest.yaml").read_text(encoding="utf-8"))
    pack = dict(yaml.safe_load((folder / str(manifest["files"]["definitions"])).read_text(encoding="utf-8")) or {})
    pack.setdefault("pack", {"id": check.pack_id, "version": check.version})
    return pack, folder


def _codec(vault: Any, cfg: EngineConfig, svc: ConfigService) -> SessionTokenCodec:
    slot = str(svc.engine_setting(_SEC, "session_key_slot"))
    raw = vault.get(slot)
    if not raw:
        raw = generate_signing_key(svc).hex()
        vault.set(slot, raw)
    return SessionTokenCodec(bytes.fromhex(raw), cfg, config_service=svc)


def app_root(svc: ConfigService) -> Path:
    """%<discovery_report.default_base_env>%\\<app_main.app_folder> (the user's own app data folder; no admin rights needed)."""
    base = os.environ.get(str(svc.engine_setting("discovery_report", "default_base_env")))
    return (Path(base) if base else Path.home()) / str(svc.engine_setting(_APP, "app_folder"))


def _under(root: Path, value: Any) -> Path:
    path = Path(str(value))
    return path if path.is_absolute() else root / path


def confirm_source_review(config_service: ConfigService | None = None, *, data_dir: Path | None = None,
                          expected_fingerprint: str | None = None) -> str:
    """THE documented admin call for WO-APP5 point 2: accept the build's proposal (one review per source) for the configured source
    of this app, in the app's own store. Takes effect without a build (new generation) and survives every rebuild.
    Returns "confirmed" or a message id: MSG-SEC-13 when the knowledge changed meanwhile (read again and repeat; nothing is lost),
    `source_review.MSG_NO_REVIEW` when there is no proposal. A server route must call this same function."""
    svc = config_service or ConfigService()
    cfg = svc.load()
    root = Path(data_dir) if data_dir is not None else app_root(svc)
    settings = dataclasses.replace(StoreSettings.from_config(svc), store_folder=str(_under(root, cfg.get("knowledge.store_folder"))))
    store = KnowledgeStore(settings)
    entry = src.configured_entry(cfg)
    if entry is None:
        return src_review.MSG_NO_REVIEW
    try:
        src_review.confirm(store, src.source_id_of(entry), expected_fingerprint=expected_fingerprint)
    except src_review.ReviewMissing:
        return src_review.MSG_NO_REVIEW
    except StoreRefusedError as exc:
        return exc.message_id
    return "confirmed"


def run(server_factory: ServerFactory, *, config_service: ConfigService | None = None, config: EngineConfig | None = None,
        data_dir: Path | None = None, vault: Any | None = None, pack_loader: Callable[[EngineConfig], tuple[Mapping[str, Any], Path | None]]
        = load_pack, watchdog: bool = True, on_step: Callable[[str], None] | None = None) -> int:
    """Start, serve until the server stops, stop cleanly. 0 = stopped normally, 1 = a start step failed (message id logged)."""
    step_done = on_step or (lambda _name: None)
    svc = config_service or ConfigService()
    with contextlib.ExitStack() as stack:
        step = STEPS[0]
        try:
            cfg = config or svc.load()  # file read only: the guard needs the settings to know what is allowed
            root = Path(data_dir) if data_dir is not None else app_root(svc)
            logs = _under(root, cfg.get("logging.folder"))
            logs.mkdir(parents=True, exist_ok=True)
            egress = EgressGuard.from_config(cfg, config_service=svc, audit_db_path=logs / str(svc.engine_setting(_APP, "audit_file")),
                                             last_block_path=logs / str(svc.engine_setting(_APP, "egress_block_file")))
            stack.enter_context(egress.socket_guard.intercept_sockets())
            if watchdog:
                egress.start_watchdog()
                stack.callback(egress.stop_watchdog)
            step_done(step)
            step = STEPS[1]
            host, port = str(cfg.get("network.engine_host")), int(cfg.get("network.engine_port"))
            if host != str(svc.safety_floor("network.engine_host")):  # OWN-15: 127.0.0.1 only, no LAN hosting
                raise PermissionError("network.engine_host")
            step_done(step)
            step = STEPS[2]
            audit = AuditStore(logs / str(svc.engine_setting(_APP, "audit_file")))  # the file the egress guard writes too
            step_done(step)
            step = STEPS[3]
            keys = vault if vault is not None else KeyringVault(str(svc.engine_setting(_SEC, "keyring_service")))
            auth = AuthStore(root / str(svc.engine_setting(_APP, "auth_file")), cfg, config_service=svc, codec=_codec(keys, cfg, svc), audit_store=audit,
                             ledger_vault=keys)
            settings = dataclasses.replace(StoreSettings.from_config(svc), store_folder=str(_under(root, cfg.get("knowledge.store_folder"))))
            store = KnowledgeStore(settings)
            step_done(step)
            step = STEPS[4]
            pack, _pack_dir = pack_loader(cfg)
            source, refusal = None, None
            try:
                source = src.knowledge_source(cfg, svc, audit=audit, egress=egress)
            except src.SourceRefused as exc:
                refusal = exc.message_id
                _LOG.warning("source_refused message_id=%s", exc.message_id)
            if source is not None and store.active_generation() is None:  # first start: build once; a failure keeps nothing half-made
                try:
                    kb.build_knowledge(source, store=store, config_service=svc, config=cfg, audit_store=audit, pack=pack or None)
                except kb.BuildFailed as exc:
                    _LOG.error("build_failed step=%s error_type=%s", exc.step, exc.error_type)
            generation = store.active_generation()
            hidden = kb.read_hidden_names(store, generation) if generation is not None else ()
            snapshot = kb.read_structure(store, generation, source.source_id) if source is not None else None
            step_done(step)
            step = STEPS[5]
            gate = af.make_gate(svc, AuthPolicySource(auth))
            step_done(step)
            step = STEPS[6]
            engine = None
            if source is not None:
                connector = source.connect(list(src.answer_tables(cfg, snapshot, hidden)))
                stack.callback(connector.close)
                entrypoint = kref.AnswerOrchestrator(store, AuthAcl(auth, gate), config_service=svc)  # type: ignore[arg-type]
                engine = af.build_engine(config_service=svc, pack=pack, source_id=source.source_id, store=store, connector=connector,
                                         egress=egress, audit=audit, gate=gate, entrypoint=entrypoint, hidden_names=hidden)
            step_done(step)
            step = STEPS[7]
            bootstrap = BootstrapManager(auth, root / str(svc.engine_setting(_APP, "first_admin_token_file")), cfg, config_service=svc)
            first_run = bootstrap.required()
            if first_run:
                bootstrap.issue()  # owner-only file; the first-run page asks for it. Never logged.
                _LOG.warning("first_run message_id=MSG-ACC-05")
            parts = AppParts(cfg, svc, egress, audit, auth, store, Answers(engine, refusal, gate), bootstrap, first_run, host, port, source)
            server = server_factory(parts)
            stack.callback(server.shutdown)
            step_done(step)
        except Exception as exc:
            _LOG.error("start_failed step=%s error_type=%s", step, type(exc).__name__)
            return 1
        try:
            server.serve()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":  # python -m autorag.app_main [--confirm-review] ; no secret on the command line (settings file only)
    import sys

    logging.basicConfig(level=logging.INFO)
    if sys.argv[1:] == ["--confirm-review"]:  # the admin accepts the build's proposal for the configured source (WO-APP5 point 2)
        _LOG.info("confirm_review result=%s", confirm_source_review())
        raise SystemExit(0)
    raise SystemExit(run(web_server_factory))
