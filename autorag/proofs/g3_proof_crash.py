"""WO-G3-KNOW S6 (amendment 1): the six-process crash matrix.

For each A3 step a separate publisher PROCESS is stopped right after that step, terminated from outside by the parent (after a ready
handshake and a check that it is really gone), and a FRESH process recovers without any hand edit of a lock or of the metadata. A
reader thread reads the store concurrently the whole time and must only ever see one complete generation. Simulated in-process
exceptions are supplemental only (test_g3_store.py) and are not used here.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import psutil

from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_resolve as kr
from autorag.engine import knowledge_store as ks
from autorag.proofs import g3_proof_common as common


class ReaderWatch(threading.Thread):
    """Reads the store in a loop through the public reader (its own store object) and records what generation it saw."""

    def __init__(self, root: Path, poll_ms: int) -> None:
        super().__init__(daemon=True)
        self.store = ks.KnowledgeStore(common.store_settings(root))
        self.poll = poll_ms / 1000.0
        self.stop_flag = threading.Event()
        self.seen: list[dict[str, Any]] = []
        self.errors: list[str] = []

    def run(self) -> None:
        while not self.stop_flag.is_set():
            try:
                with self.store.reader() as reader:
                    manifest = json.loads(reader.read_file(ks.MANIFEST_NAME).decode("utf-8"))
                    complete = all(common.sha256_bytes(reader.read_file(name)) == digest for name, digest in manifest["files"].items())
                    items = reader.read_items()
                    self.seen.append({"gen": reader.gen_id, "complete": complete, "one_generation": all(i.version == reader.gen_id for i in items), "items": len(items)})
            except Exception as exc:  # noqa: BLE001 - recorded by class and message id only, never the text
                self.errors.append(f"{type(exc).__name__}:{getattr(exc, 'message_id', '')}")
            time.sleep(self.poll)


def _child(mode: str, root: Path, extra: list[str], log: Path) -> subprocess.Popen[bytes]:
    env = {**os.environ, "PYTHONPATH": str(common.REPO_ROOT)}
    command = [sys.executable, "-B", "-m", "autorag.proofs.g3_proof_child", mode, "--root", str(root), *extra]
    return subprocess.Popen(command, cwd=common.REPO_ROOT, env=env, stdout=log.open("wb"), stderr=subprocess.STDOUT)


def _wait_file(path: Path, process: subprocess.Popen[bytes], timeout: float) -> bool:
    nap = float(common.settings()["crash"]["ready_poll_sec"])
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and path.stat().st_size:
            return True
        if process.poll() is not None:
            return False
        time.sleep(nap)
    return False


def run_case(base: Path, expectation: dict[str, Any], gen1: list[km.KnowledgeItem], gen2: list[km.KnowledgeItem], hidden: Any,
             want: dict[int, bytes], resolve_settings: kr.ResolveSettings) -> dict[str, Any]:
    cfg = common.settings()["crash"]
    step = int(expectation["step"])
    root = base / f"crash{step}"
    store = ks.KnowledgeStore(common.store_settings(root))
    store.publish_items(gen1, hidden_names=hidden)
    gen2_file = base / f"gen2_{step}.json"
    gen2_file.write_bytes(ks.items_to_bytes(gen2))
    watch = ReaderWatch(root, int(cfg["reader_poll_ms"]))
    watch.start()
    ready = base / f"ready{step}.json"
    publisher = _child("publish", root, ["--items", str(gen2_file), "--step", str(step), "--ready", str(ready)], base / f"pub{step}.log")
    handshake = _wait_file(ready, publisher, float(cfg["ready_timeout_sec"]))
    pid = publisher.pid
    publisher.kill()  # forcible termination from outside (TerminateProcess on Windows)
    try:
        publisher.wait(timeout=float(cfg["terminate_timeout_sec"]))
    except subprocess.TimeoutExpired:
        pass
    gone = publisher.poll() is not None and not psutil.pid_exists(pid)
    killed_by_parent = handshake and gone and publisher.returncode not in (0, None)
    out_file = base / f"recover{step}.json"
    recovery = _child("recover", root, ["--out", str(out_file)], base / f"rec{step}.log")
    recovery.wait(timeout=float(cfg["recover_timeout_sec"]))
    time.sleep(float(cfg["settle_sec"]))
    watch.stop_flag.set()
    watch.join(timeout=float(cfg["terminate_timeout_sec"]))
    report = json.loads(out_file.read_text(encoding="utf-8")) if out_file.exists() else {"report": {}, "active": None, "guard": {}}
    fresh = ks.KnowledgeStore(common.store_settings(root))
    active = fresh.active_generation()
    verified = {g: fresh.verify_generation(g).ok for g in fresh.generation_ids()}
    with fresh.reader() as reader:
        got = common.answers_bytes(common.answers(reader, hidden, resolve_settings))
    rep = report["report"]
    observed_gens = sorted({row["gen"] for row in watch.seen})
    return {
        "step": step, "name": expectation["name"], "handshake": handshake, "publisher_terminated_by_parent": bool(killed_by_parent),
        "recovery_process_exit": recovery.returncode, "recovery_guard_active": bool(report["guard"].get("active")),
        "active_generation": active, "expected_active": expectation["active"],
        "recovery": {"staging_deleted": rep.get("staging_deleted"), "orphans_deleted": rep.get("orphans_deleted"), "lock_takeovers": rep.get("lock_takeovers")},
        "expected_recovery": {k: expectation[k] for k in ("staging_deleted", "orphans_deleted", "lock_takeovers")},
        "manifests_verify": verified, "audit_chain_valid": fresh.verify_audit_chain(),
        "staging_left": len(fresh.staging_dirs()), "folders_on_disk": sorted(p.name for p in root.glob("v*")),
        "answers_equal_expected_generation": got == want[int(expectation["active"])],
        "readers": {"observations": len(watch.seen), "generations_seen": observed_gens, "all_complete": all(r["complete"] for r in watch.seen),
                    "never_mixed": all(r["one_generation"] for r in watch.seen), "errors": sorted(set(watch.errors)), "error_count": len(watch.errors)},
    }


def case_ok(row: dict[str, Any]) -> dict[str, bool]:
    return {
        "terminated": row["handshake"] and row["publisher_terminated_by_parent"] and row["recovery_process_exit"] == 0 and row["recovery_guard_active"],
        "active": row["active_generation"] == row["expected_active"] and row["answers_equal_expected_generation"],
        "readers": row["readers"]["observations"] > 0 and row["readers"]["all_complete"] and row["readers"]["never_mixed"] and row["readers"]["error_count"] == 0
        and set(row["readers"]["generations_seen"]) <= {1, 2},
        "cleanup": row["recovery"] == row["expected_recovery"] and row["staging_left"] == 0 and all(row["manifests_verify"].values()) and row["audit_chain_valid"],
    }
