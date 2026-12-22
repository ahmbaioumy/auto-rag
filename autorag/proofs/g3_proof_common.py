"""WO-G3-KNOW S6 shared helpers for the proof parts: settings, offline guards, evidence writing, answers, imports.

Nothing here is product code. The guards are installed in every proof process before any other work (amendment 8).
"""

from __future__ import annotations

import ctypes
import datetime as dt
import functools
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterator
from unittest import mock

import yaml

from autorag.engine import discovery, knowledge_import as ki, knowledge_model as km, knowledge_resolve as kr, knowledge_store as ks, sql_connector
from autorag.engine.config import ConfigService
from autorag.proofs._paths import REPO_ROOT, display_path
from autorag.testsupport import g3_fixture, g3_netguard

G3_DIR = REPO_ROOT / "autorag" / "tests" / "fixtures" / "g3"
PACK = G3_DIR / "neutral_pack"
DATED = PACK / "dated_definitions.yaml"
FIELD_MAP = G3_DIR / "field_map.yaml"
FIXTURE_SNAPSHOT = G3_DIR / "fixture_snapshot.json"
KEY_PATH = G3_DIR / "answer_key.yaml"
ORACLE_PATH = REPO_ROOT / "autorag" / "testsupport" / "g3_oracle.py"
EVIDENCE_DIR = REPO_ROOT / "PROJECT_HQ" / "WORK_ORDERS" / "g3_evidence"
SETTINGS_PATH = Path(__file__).resolve().with_name("g3_proof_settings.yaml")
BOUND_FILES = (
    "autorag/proofs/prove_g3_knowledge.py", "autorag/proofs/g3_proof_common.py", "autorag/proofs/g3_proof_lifecycle.py",
    "autorag/proofs/g3_proof_live.py", "autorag/proofs/g3_proof_child.py", "autorag/proofs/g3_proof_crash.py", "autorag/proofs/g3_import_probe.py", "autorag/proofs/g3_leakscan.py",
    "autorag/proofs/g3_proof_settings.yaml", "autorag/engine/knowledge_model.py", "autorag/engine/metric_guards.py",
)


class ForbiddenEntry(AssertionError):
    """A SQL Server / discovery connection entry point was called inside a proof process."""


@functools.lru_cache(maxsize=None)
def settings() -> dict[str, Any]:
    """Read once per process (the YAML parser is slow and the loops below ask for it per item); callers only read it."""
    return yaml.safe_load(SETTINGS_PATH.read_text(encoding="utf-8"))


def svc_floor(key: str) -> Any:
    return ConfigService().safety_floor(key)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


# ---------------------------------------------------------------------------------------------- guards and inventories
def _forbidden(*_args: object, **_kwargs: object) -> None:
    raise ForbiddenEntry()


def elevated() -> bool:
    if sys.platform == "win32":
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    return os.geteuid() == 0  # pragma: no cover


def dependency_inventory() -> dict[str, Any]:
    rows = sorted((str(d.metadata["Name"]).lower(), d.version) for d in importlib.metadata.distributions())
    return {"count": len(rows), "sha256": sha256_bytes(json.dumps(rows).encode("utf-8"))}


def guard_ok(guard: dict[str, Any]) -> bool:
    """Guards active AND (standard user OR CI-elevated runner). CI_ELEVATED: GITHUB_ACTIONS never lets a GATE pass; the aggregate rejects such parts."""
    return bool(guard["active"] and (guard["standard_user"] or guard.get("ci_elevated", False)))


def ci_only_part(doc: dict[str, Any]) -> bool:
    """True when a part file was produced elevated or on CI (standard_user false / ci_elevated true): never gate evidence. Missing fields count as not standard."""
    off = doc.get("offline", {})
    return bool(off.get("ci_elevated", False)) or off.get("standard_user") is not True


@contextmanager
def offline_guard() -> Iterator[dict[str, Any]]:
    """Sockets blocked in this process, discovery/SQL connection entry points forbidden; yields the measured activation record."""
    is_elevated = elevated()
    record: dict[str, Any] = {
        "standard_user": not is_elevated,
        "ci_elevated": is_elevated and os.environ.get("GITHUB_ACTIONS") == "true",
        "scope": settings()["notes"]["guard_scope"],
    }
    with ExitStack() as stack:
        stack.enter_context(g3_netguard.sockets_blocked())
        targets: list[tuple[Any, str]] = [(discovery, "scan"), (sql_connector.ReadOnlySqlConnector, "__init__"), (g3_fixture, "create_engine")]
        if importlib.util.find_spec("pytds") is not None:
            import pytds

            targets.append((pytds, "connect"))
        for owner, attr in targets:
            stack.enter_context(mock.patch.object(owner, attr, _forbidden))
        import socket

        from autorag.engine.config import get_engine_setting

        refused = {"socket": False, "discovery_scan": False, "connector": False}
        try:
            socket.create_connection((str(svc_floor("network.engine_host")), int(get_engine_setting("audit", "sentinel_no_port"))))
        except g3_netguard.NetworkBlockedError:
            refused["socket"] = True
        try:
            discovery.scan(None)  # type: ignore[arg-type]
        except ForbiddenEntry:
            refused["discovery_scan"] = True
        try:
            sql_connector.ReadOnlySqlConnector()  # type: ignore[call-arg]
        except ForbiddenEntry:
            refused["connector"] = True
        record["refused"] = refused
        record["active"] = all(refused.values())
        yield record


@contextmanager
def strings_read_once() -> Iterator[None]:
    """Speed only: the strings file is parsed once per path instead of once per message; the texts are the same."""
    real = ConfigService._read_yaml_dict
    cache: dict[Path, dict[str, Any]] = {}

    def memo(path: Path, label: str) -> dict[str, Any]:
        if label != "strings":
            return real(path, label)
        if path not in cache:
            cache[path] = real(path, label)
        return cache[path]

    with mock.patch.object(ConfigService, "_read_yaml_dict", staticmethod(memo)):
        yield


def revision() -> dict[str, Any]:
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False).stdout.strip()

    bound = {name: sha256_file(REPO_ROOT / name) for name in BOUND_FILES if (REPO_ROOT / name).exists()}
    return {"head": git("rev-parse", "HEAD"), "changed_tracked_files": len(git("status", "--short", "-uno").splitlines()), "bound_file_sha256": bound}


def _secs(value: float) -> float:
    return float(f"{value:.3f}")


class Clock:
    """Wall time per named phase; the sum is checked against the part cap."""

    def __init__(self) -> None:
        self.phases: dict[str, float] = {}
        self._start = time.perf_counter()

    @contextmanager
    def phase(self, name: str) -> Iterator[None]:
        began = time.perf_counter()
        try:
            yield
        finally:
            self.phases[name] = _secs(time.perf_counter() - began)

    def total(self) -> float:
        return _secs(time.perf_counter() - self._start)


class Checks:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def add(self, check_id: str, passed: bool, **detail: Any) -> bool:
        self.rows.append({"id": check_id, "passed": bool(passed), **detail})
        return bool(passed)

    def all_passed(self) -> bool:
        return all(row["passed"] for row in self.rows)


def part_result(part: str, checks: Checks, data: dict[str, Any], clock: Clock, guard: dict[str, Any], before: dict[str, Any]) -> dict[str, Any]:
    cfg = settings()
    inventory_after = dependency_inventory()
    expected = list(cfg["expected"]["checks"].get(part, []))
    present = [row["id"] for row in checks.rows]
    missing = [name for name in expected if name not in present]
    cap = float(cfg["part_cap_seconds"])
    within = clock.total() < cap
    passed = checks.all_passed() and not missing and within
    return {
        "part": part,
        "result": "PASS" if passed else "FAIL",
        "expected_check_ids": expected,
        "missing_check_ids": missing,
        "checks": checks.rows,
        "data": data,
        "offline": {**guard, "dependency_inventory_before": before, "dependency_inventory_after": inventory_after, "dependencies_unchanged": before == inventory_after},
        "run_info": {  # the ONLY volatile block: compared by nothing, ignored by the repeat checks (amendment 7)
            "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "command": " ".join(("python", "-m", "autorag.proofs.prove_g3_knowledge", "--part", part)),
            "phase_seconds": clock.phases, "total_seconds": clock.total(), "cap_seconds": cap, "within_cap": within,
            "python": sys.version.split()[0], "revision": revision(),
        },
    }


# ---------------------------------------------------------------------------------------------- evidence files
def evidence_text(obj: Any) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=True, default=str) + "\n"


def write_bytes(path: Path, data: bytes) -> Path:
    """LF only, UTF-8 without a byte-order mark, written as raw bytes so no platform conversion happens."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.replace(b"\r\n", b"\n"))
    return path


def write_json(path: Path, obj: Any) -> Path:
    return write_bytes(path, evidence_text(obj).encode("utf-8"))


def evidence_name(path: Path) -> str:
    return display_path(path)


def hidden_only_columns(db_path: Path, hidden_tables: Any) -> list[str]:
    """Columns that exist ONLY in the hidden tables of the fixture database (a column also found in a visible table is not a secret)."""
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(db_path)) as conn:
        tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        columns = {t: {row[1] for row in conn.execute(f"PRAGMA table_info({t})")} for t in tables}
    visible = set().union(*(cols for t, cols in columns.items() if t not in set(hidden_tables)))
    return sorted(set().union(*(columns[t] for t in hidden_tables if t in columns)) - visible)


# ---------------------------------------------------------------------------------------------- store and imports
def store_settings(root: Path) -> ks.StoreSettings:
    return replace(ks.StoreSettings.from_config(ConfigService()), store_folder=str(root))


def field_dimensions() -> frozenset[str]:
    return frozenset(yaml.safe_load(FIELD_MAP.read_text(encoding="utf-8"))["dimensions"])


def fixture_snapshot() -> discovery.Snapshot:
    return discovery.read_snapshot(FIXTURE_SNAPSHOT.read_text(encoding="utf-8"))


def wfm_pack() -> Path:
    from autorag.tests import test_core_purity

    return test_core_purity.PACKS_DIR / "contact_center_wfm"


def import_fixture(packs: list[Path], sections: tuple[str, ...] = ("items",)) -> ki.ImportResult:
    svc = ConfigService()
    return ki.import_knowledge(
        config=g3_fixture.g3_scan_config(svc), config_service=svc, snapshot=fixture_snapshot(), snapshot_label="fixture_snapshot.json",
        pack_dirs=packs, item_files=[DATED], dimensions=field_dimensions(), item_sections=sections,
    )


# ---------------------------------------------------------------------------------------------- answers
def dated_doc() -> dict[str, Any]:
    return yaml.safe_load(DATED.read_text(encoding="utf-8"))


def ask_list() -> list[tuple[str, dict[str, str], str]]:
    """Every (subject, scope, as_of) ask of the fixture: an ask with a list of days is one ask per day."""
    rows: list[tuple[str, dict[str, str], str]] = []
    for subject, ask in sorted(dated_doc()["asks"].items()):
        days = ask["as_of"] if isinstance(ask["as_of"], list) else [ask["as_of"]]
        rows.extend((subject, dict(ask["scope"]), str(day)) for day in days)
    return rows


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, dt.date) else value


def resolution_doc(out: kr.Resolution, items: dict[str, km.KnowledgeItem], hidden: Any) -> dict[str, Any]:
    """The COMPLETE answer: every resolver field, the full winning and side items (content, provenance, version), and the owner message."""
    return {
        "status": out.status, "subject": out.subject, "as_of": _iso(out.as_of), "message_id": out.message_id, "reason": out.reason,
        "winner_ids": list(out.winner_ids), "ignored_ids": list(out.ignored_ids), "admin_conflict_ids": list(out.admin_conflict_ids),
        "same_content": out.same_content, "validity": out.validity, "deciding_date": _iso(out.deciding_date),
        "deciding_from": _iso(out.deciding_from), "deciding_to": _iso(out.deciding_to),
        "winners": [items[i].model_dump(mode="json") for i in out.winner_ids],
        "sides": [side.item.model_dump(mode="json") for side in out.sides],
        "message": kr.render_message(out, hidden_names=hidden),
    }


def answers(reader: Any, hidden: Any, resolve_settings: kr.ResolveSettings) -> list[dict[str, Any]]:
    items = {i.item_id: i for i in reader.read_items()}
    rows = []
    for subject, scope, day in ask_list():
        out = kr.resolve(subject, scope, dt.date.fromisoformat(day), reader, resolve_settings)
        rows.append({"ask": {"subject": subject, "scope": scope, "as_of": day}, "answer": resolution_doc(out, items, hidden)})
    return rows


def answers_bytes(rows: list[dict[str, Any]]) -> bytes:
    return km.canonical_json(rows).encode("utf-8")
