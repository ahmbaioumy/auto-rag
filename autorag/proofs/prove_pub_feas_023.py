"""Proof (c): PUB-FEAS-023 stateful 4-state schtasks + WinVaultKeyring proof (WO-G0 Step 8)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

import keyring

SERVICE_NAME = "autorag_g0_pub_feas_023"
KEY_NAME = "autorag_g0_synthetic_test_key"
STATES = ("signed_in", "locked_screen", "sleep_wake", "signed_out")


class VaultUnavailableError(RuntimeError):
    """Raised when Windows Credential Manager is unavailable or non-WinVault backend is active."""


def verify_winvault_backend() -> str:
    """Confirm active keyring backend is WinVaultKeyring; fail closed otherwise (MSG-ACC-04)."""
    backend = keyring.get_keyring()
    name = type(backend).__name__
    if name != "WinVaultKeyring":
        raise VaultUnavailableError(f"MSG-ACC-04: Expected WinVaultKeyring, got {name}")
    return name


def read_vault_secret_fail_closed(service: str, key: str) -> str:
    """Read secret from vault; fail closed with OFF-VAULT-008 / MSG-ACC-04 on failure."""
    try:
        val = keyring.get_password(service, key)
    except Exception as exc:
        raise VaultUnavailableError(f"OFF-VAULT-008 / MSG-ACC-04: Vault unavailable ({exc})") from exc
    if val is None:
        raise VaultUnavailableError("OFF-VAULT-008 / MSG-ACC-04: Vault entry missing")
    return val


def test_synthetic_credential_lifecycle(service: str = SERVICE_NAME, key: str = KEY_NAME) -> bool:
    """Write, read, and delete synthetic test credential without logging its value."""
    synthetic_val = "synthetic-g0-ephemeral-token"
    keyring.set_password(service, key, synthetic_val)
    try:
        got = keyring.get_password(service, key)
        if got != synthetic_val:
            raise VaultUnavailableError("Synthetic credential readback mismatch")
    finally:
        try:
            keyring.delete_password(service, key)
        except Exception:
            pass
    return True


def run_forced_vault_unavailable_check() -> bool:
    """Verify forced vault-unavailable negative test fails closed with zero plaintext fallback."""
    with mock.patch("autorag.proofs.prove_pub_feas_023.keyring.get_password", side_effect=RuntimeError("simulated vault lock")):
        try:
            read_vault_secret_fail_closed(SERVICE_NAME, KEY_NAME)
        except VaultUnavailableError as exc:
            return "OFF-VAULT-008" in str(exc) and "MSG-ACC-04" in str(exc)
    return False


def build_schtasks_create_cmd(task_name: str, task_run: str, start_time_hhmm: str) -> list[str]:
    """Build standard-user /RL LIMITED schtasks /Create command."""
    return [
        "schtasks",
        "/Create",
        "/F",
        "/RL",
        "LIMITED",
        "/SC",
        "ONCE",
        "/ST",
        start_time_hhmm,
        "/TN",
        task_name,
        "/TR",
        task_run,
    ]


def merge_state_result(
    out_path: Path,
    *,
    state: str,
    task_executed: bool,
    vault_accessible: bool,
    backend: str,
    forced_vault_refusal_ok: bool,
) -> dict[str, Any]:
    """Merge a single state's result into proof_pub_feas_023.json, preserving other states."""
    if out_path.is_file():
        data = json.loads(out_path.read_text(encoding="utf-8"))
    else:
        data = {
            "proof": "pub_feas_023",
            "keyring_backend": backend,
            "forced_vault_unavailable_refusal": forced_vault_refusal_ok,
            "states": {
                s: {
                    "task_executed": None,
                    "vault_accessible": None,
                    "fallback_action": None,
                    "status": "PENDING_OWNER",
                }
                for s in STATES
            },
        }

    data["timestamp_utc"] = datetime.now(timezone.utc).isoformat()
    data["keyring_backend"] = backend
    data["forced_vault_unavailable_refusal"] = forced_vault_refusal_ok
    passed = bool(task_executed and vault_accessible)
    data["states"][state] = {
        "task_executed": bool(task_executed),
        "vault_accessible": bool(vault_accessible),
        "fallback_action": None if passed else "catch_up_on_wake (PUB-WAKE-004)",
        "status": "PASS" if passed else "FAIL_FALLBACK_REQUIRED",
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
    }

    statuses = [v["status"] for v in data["states"].values()]
    if all(s == "PASS" for s in statuses):
        data["overall_status"] = "PASS"
    elif any(s == "PENDING_OWNER" for s in statuses):
        data["overall_status"] = "PARTIAL_PENDING_OWNER"
    else:
        data["overall_status"] = "COMPLETE_WITH_FALLBACK"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


def _run_probe_worker(marker_path: Path) -> int:
    """Executed by schtasks: check vault accessibility and write marker JSON."""
    vault_ok = False
    err = None
    try:
        verify_winvault_backend()
        got = keyring.get_password(SERVICE_NAME, KEY_NAME)
        vault_ok = got == "synthetic-g0-ephemeral-token"
    except Exception as exc:
        err = str(exc)
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    marker_path.write_text(
        json.dumps({"task_executed": True, "vault_accessible": vault_ok, "error": err}),
        encoding="utf-8",
    )
    return 0


def _cleanup_tasks_and_secret() -> None:
    for s in STATES:
        subprocess.run(
            ["schtasks", "/Delete", "/TN", f"AutoRAG_G0_PubFeas_{s}", "/F"],
            capture_output=True,
            text=True,
        )
    try:
        keyring.delete_password(SERVICE_NAME, KEY_NAME)
    except Exception:
        pass


def execute_state(state: str, out_path: Path) -> dict[str, Any]:
    backend = verify_winvault_backend()
    forced_ok = run_forced_vault_unavailable_check()
    if not forced_ok:
        raise VaultUnavailableError("Forced vault-unavailable negative test did not fail closed")
    test_synthetic_credential_lifecycle(SERVICE_NAME, KEY_NAME)

    task_name = f"AutoRAG_G0_PubFeas_{state}"
    marker_path = Path(tempfile.gettempdir()) / f"autorag_pub_feas_{state}.json"
    if marker_path.exists():
        marker_path.unlink()

    # Stage synthetic secret for the scheduled task probe
    keyring.set_password(SERVICE_NAME, KEY_NAME, "synthetic-g0-ephemeral-token")
    try:
        delay_min = 1 if state == "signed_in" else 2
        run_at = (datetime.now() + timedelta(minutes=delay_min)).strftime("%H:%M")
        py_exe = Path(sys.executable).resolve()
        repo_root = Path.cwd().resolve()
        probe_cmd = f'cmd /c "cd /d "{repo_root}" && "{py_exe}" -m autorag.proofs.prove_pub_feas_023 --probe-marker "{marker_path}""'
        create_cmd = build_schtasks_create_cmd(task_name, probe_cmd, run_at)
        res = subprocess.run(create_cmd, capture_output=True, text=True)
        if res.returncode != 0:
            return merge_state_result(
                out_path,
                state=state,
                task_executed=False,
                vault_accessible=False,
                backend=backend,
                forced_vault_refusal_ok=forced_ok,
            )

        if state == "signed_in":
            subprocess.run(["schtasks", "/Run", "/TN", task_name], capture_output=True, text=True)
            deadline = time.perf_counter() + 20.0
            while time.perf_counter() < deadline:
                if marker_path.is_file():
                    break
                time.sleep(0.25)
        else:
            print(f"Scheduled {task_name} for {run_at}. Perform the '{state}' OS action now and wait ~2 min...")
            deadline = time.perf_counter() + 180.0
            while time.perf_counter() < deadline:
                if marker_path.is_file():
                    break
                time.sleep(1.0)

        if marker_path.is_file():
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
            task_exec = bool(marker.get("task_executed"))
            vault_ok = bool(marker.get("vault_accessible"))
        else:
            task_exec = False
            vault_ok = False

        return merge_state_result(
            out_path,
            state=state,
            task_executed=task_exec,
            vault_accessible=vault_ok,
            backend=backend,
            forced_vault_refusal_ok=forced_ok,
        )
    finally:
        if state == "signed_in":
            _cleanup_tasks_and_secret()
            if marker_path.exists():
                marker_path.unlink()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WO-G0 Step 8: PUB-FEAS-023 proof.")
    parser.add_argument("--state", choices=STATES)
    parser.add_argument("--cleanup", action="store_true")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--probe-marker", type=Path)
    args = parser.parse_args(argv)

    if args.probe_marker is not None:
        return _run_probe_worker(args.probe_marker)
    if args.cleanup:
        _cleanup_tasks_and_secret()
        print("PUB_FEAS_023_CLEANUP_OK")
        return 0
    if not args.state or not args.out:
        parser.error("--state and --out are required unless --cleanup or --probe-marker is set")
    res = execute_state(args.state, args.out)
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
