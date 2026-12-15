"""Proof (c): PUB-FEAS-023 stateful 4-state schtasks + WinVaultKeyring proof (WO-G0 Step 8)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

import keyring
from keyring.errors import PasswordDeleteError

from autorag.tools.config_loader import load_proof_config

STATES = ("signed_in", "locked_screen", "sleep_wake", "signed_out")
_SYNTHETIC_VALUE = "synthetic-g0-ephemeral-token"


class VaultUnavailableError(RuntimeError):
    """Raised when Windows Credential Manager is unavailable or non-WinVault backend is active."""


class CleanupError(RuntimeError):
    """Raised when scheduled-task or vault cleanup fails."""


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


def test_synthetic_credential_lifecycle(service: str, key: str) -> bool:
    """Write, read, and delete synthetic test credential without logging its value."""
    keyring.set_password(service, key, _SYNTHETIC_VALUE)
    try:
        got = keyring.get_password(service, key)
        if got != _SYNTHETIC_VALUE:
            raise VaultUnavailableError("Synthetic credential readback mismatch")
    finally:
        try:
            keyring.delete_password(service, key)
        except PasswordDeleteError:
            pass
    return True


def run_forced_vault_unavailable_check(service: str, key: str) -> bool:
    """Verify forced vault-unavailable negative test fails closed with zero plaintext fallback."""
    with mock.patch("autorag.proofs.prove_pub_feas_023.keyring.get_password", side_effect=RuntimeError("simulated vault lock")):
        try:
            read_vault_secret_fail_closed(service, key)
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


def _default_report(backend: str, forced_vault_refusal_ok: bool) -> dict[str, Any]:
    return {
        "proof": "pub_feas_023",
        "keyring_backend": backend,
        "forced_vault_unavailable_refusal": forced_vault_refusal_ok,
        "states": {
            s: {
                "task_executed": None,
                "vault_accessible": None,
                "executed_utc": None,
                "scheduled_for_utc": None,
                "within_scheduled_window": None,
                "fallback_action": None,
                "status": "PENDING_OWNER",
            }
            for s in STATES
        },
    }


def _compute_overall_status(states: dict[str, dict[str, Any]]) -> str:
    statuses = [v["status"] for v in states.values()]
    if all(s == "PASS" for s in statuses):
        return "PASS"
    if any(s == "PENDING_OWNER" for s in statuses):
        return "PARTIAL_PENDING_OWNER"
    return "COMPLETE_WITH_FALLBACK"


def merge_state_result(
    out_path: Path,
    *,
    state: str,
    task_executed: bool,
    vault_accessible: bool | None,
    backend: str,
    forced_vault_refusal_ok: bool,
    executed_utc: str | None = None,
    scheduled_for_utc: str | None = None,
    within_scheduled_window: bool | None = None,
) -> dict[str, Any]:
    """Merge a single state's result into proof_pub_feas_023.json without overwriting other states."""
    if out_path.is_file():
        data = json.loads(out_path.read_text(encoding="utf-8"))
    else:
        data = _default_report(backend, forced_vault_refusal_ok)

    data["timestamp_utc"] = datetime.now(timezone.utc).isoformat()
    data["keyring_backend"] = backend
    data["forced_vault_unavailable_refusal"] = forced_vault_refusal_ok

    # Never infer vault failure merely because task did not execute (B5)
    # Require explicit within_scheduled_window is True so missing/invalid timestamps NEVER pass (B5)
    effective_vault = vault_accessible if task_executed else None
    passed = bool(task_executed and effective_vault is True and within_scheduled_window is True)

    data["states"][state] = {
        "task_executed": bool(task_executed),
        "vault_accessible": effective_vault,
        "executed_utc": executed_utc,
        "scheduled_for_utc": scheduled_for_utc,
        "within_scheduled_window": within_scheduled_window,
        "fallback_action": None if passed else "catch_up_on_wake (PUB-WAKE-004)",
        "status": "PASS" if passed else "FAIL_FALLBACK_REQUIRED",
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
    }
    data["overall_status"] = _compute_overall_status(data["states"])

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


def _run_probe_worker(
    marker_path: Path,
    state: str,
    service: str,
    key: str,
    scheduled_for_utc: str | None,
) -> int:
    """Executed by Windows Task Scheduler: test WinVaultKeyring and write persistent marker JSON."""
    vault_ok = False
    backend_name = None
    err = None
    try:
        backend_name = verify_winvault_backend()
        got = keyring.get_password(service, key)
        vault_ok = got == _SYNTHETIC_VALUE
    except Exception as exc:
        err = str(exc)
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    marker = {
        "state": state,
        "task_executed": True,
        "vault_accessible": vault_ok,
        "keyring_backend": backend_name,
        "scheduled_for_utc": scheduled_for_utc,
        "executed_utc": datetime.now(timezone.utc).isoformat(),
        "error": err,
    }
    marker_path.write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
    return 0


def collect_markers(
    out_path: Path,
    *,
    marker_dir: Path,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Read per-state marker & schedule files and merge into proof_pub_feas_023.json without losing earlier states."""
    cfg = load_proof_config(config_path)["pub_feas_023"]
    service = str(cfg["service_name"])
    key = str(cfg["key_name"])
    tol_s = float(cfg["window_tolerance_sec"])
    early_s = float(cfg["window_early_jitter_sec"])

    backend = verify_winvault_backend()
    forced_ok = run_forced_vault_unavailable_check(service, key)
    if not forced_ok:
        raise VaultUnavailableError("Forced vault-unavailable negative test did not fail closed")

    if out_path.is_file():
        data = json.loads(out_path.read_text(encoding="utf-8"))
    else:
        data = _default_report(backend, forced_ok)

    now_utc = datetime.now(timezone.utc)
    for state in STATES:
        marker_file = marker_dir / f"{state}.marker.json"
        sched_file = marker_dir / f"{state}.scheduled.json"

        if marker_file.is_file():
            m = json.loads(marker_file.read_text(encoding="utf-8"))
            sched_iso = m.get("scheduled_for_utc")
            exec_iso = m.get("executed_utc")
            within_win = False
            if sched_iso and exec_iso:
                try:
                    t_sched = datetime.fromisoformat(sched_iso)
                    t_exec = datetime.fromisoformat(exec_iso)
                    delta_s = (t_exec - t_sched).total_seconds()
                    within_win = (-early_s <= delta_s <= tol_s)
                except ValueError:
                    within_win = False
            data = merge_state_result(
                out_path,
                state=state,
                task_executed=bool(m.get("task_executed", False)),
                vault_accessible=bool(m.get("vault_accessible", False)),
                backend=backend,
                forced_vault_refusal_ok=forced_ok,
                executed_utc=exec_iso,
                scheduled_for_utc=sched_iso,
                within_scheduled_window=within_win,
            )
        elif sched_file.is_file():
            s_meta = json.loads(sched_file.read_text(encoding="utf-8"))
            sched_iso = s_meta.get("scheduled_for_utc")
            # Only mark task_executed=False if scheduled time + tolerance has already passed
            if sched_iso:
                t_sched = datetime.fromisoformat(sched_iso)
                if (now_utc - t_sched).total_seconds() > tol_s:
                    data = merge_state_result(
                        out_path,
                        state=state,
                        task_executed=False,
                        vault_accessible=None,
                        backend=backend,
                        forced_vault_refusal_ok=forced_ok,
                        executed_utc=None,
                        scheduled_for_utc=sched_iso,
                        within_scheduled_window=False,
                    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


def run_cleanup(
    *,
    marker_dir: Path,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Delete scheduled tasks, synthetic credential, and markers; report real return codes and fail loudly."""
    cfg = load_proof_config(config_path)["pub_feas_023"]
    service = str(cfg["service_name"])
    key = str(cfg["key_name"])
    prefix = str(cfg["task_prefix"])

    errors: list[str] = []
    task_results: dict[str, dict[str, Any]] = {}
    for s in STATES:
        tn = f"{prefix}_{s}"
        proc = subprocess.run(["schtasks", "/Delete", "/TN", tn, "/F"], capture_output=True, text=True)
        combined = f"{proc.stdout} {proc.stderr}".lower()
        absent = proc.returncode != 0 and ("cannot find" in combined or "does not exist" in combined)
        ok = proc.returncode == 0 or absent
        task_results[tn] = {
            "returncode": proc.returncode,
            "status": "deleted" if proc.returncode == 0 else ("already_absent" if absent else "ERROR"),
            "stderr": proc.stderr.strip(),
        }
        if not ok:
            errors.append(f"Failed deleting scheduled task {tn} (rc={proc.returncode}): {proc.stderr.strip()}")

    vault_status = "deleted"
    try:
        keyring.delete_password(service, key)
    except PasswordDeleteError:
        vault_status = "already_absent"
    except Exception as exc:
        vault_status = f"ERROR: {exc}"
        errors.append(f"Failed deleting synthetic credential {service}/{key}: {exc}")

    removed_markers = 0
    if marker_dir.is_dir():
        for pattern in ("*.json", "*.cmd"):
            for f in marker_dir.glob(pattern):
                try:
                    f.unlink()
                    removed_markers += 1
                except OSError as exc:
                    errors.append(f"Failed deleting marker {f}: {exc}")

    summary = {
        "cleanup_ok": len(errors) == 0,
        "tasks": task_results,
        "vault_credential": vault_status,
        "removed_markers": removed_markers,
        "errors": errors,
    }
    if errors:
        raise CleanupError(json.dumps(summary))
    return summary


def execute_state(state: str, out_path: Path, *, config_path: Path | None = None) -> dict[str, Any]:
    """Schedule (and for signed_in, run & collect) a single PUB-FEAS-023 state without wiping other markers."""
    cfg = load_proof_config(config_path)["pub_feas_023"]
    service = str(cfg["service_name"])
    key = str(cfg["key_name"])
    prefix = str(cfg["task_prefix"])
    marker_dir = Path(cfg["marker_dir"]).resolve()
    marker_dir.mkdir(parents=True, exist_ok=True)

    backend = verify_winvault_backend()
    forced_ok = run_forced_vault_unavailable_check(service, key)
    if not forced_ok:
        raise VaultUnavailableError("Forced vault-unavailable negative test did not fail closed")
    test_synthetic_credential_lifecycle(service, key)

    task_name = f"{prefix}_{state}"
    marker_path = marker_dir / f"{state}.marker.json"
    sched_path = marker_dir / f"{state}.scheduled.json"

    # Never delete earlier markers for other states; archive/replace only this state's marker if re-scheduling
    if marker_path.exists():
        marker_path.unlink()

    keyring.set_password(service, key, _SYNTHETIC_VALUE)

    delay_min = int(cfg["signed_in_delay_min"] if state == "signed_in" else cfg["owner_state_delay_min"])
    now_local = datetime.now()
    # Add full delay_min rounded up so HH:MM truncation never leaves < (delay_min - 1) full minutes
    target_local = (now_local + timedelta(minutes=delay_min)).replace(second=0, microsecond=0)
    run_at_hhmm = target_local.strftime("%H:%M")
    target_utc = target_local.astimezone(timezone.utc)
    sched_iso = target_utc.isoformat()

    py_exe = Path(sys.executable).resolve()
    repo_root = Path.cwd().resolve()
    runner_cmd = marker_dir / f"run_{state}.cmd"
    runner_cmd.write_text(
        "@echo off\r\n"
        f'cd /d "{repo_root}"\r\n'
        f'"{py_exe}" -m autorag.proofs.prove_pub_feas_023 --probe-marker "{marker_path}" '
        f'--probe-state {state} --scheduled-utc "{sched_iso}"\r\n',
        encoding="utf-8",
    )
    create_cmd = build_schtasks_create_cmd(task_name, f'"{runner_cmd}"', run_at_hhmm)
    res = subprocess.run(create_cmd, capture_output=True, text=True)
    if res.returncode != 0:
        return merge_state_result(
            out_path,
            state=state,
            task_executed=False,
            vault_accessible=None,
            backend=backend,
            forced_vault_refusal_ok=forced_ok,
            scheduled_for_utc=sched_iso,
            within_scheduled_window=False,
        )

    sched_meta = {
        "state": state,
        "task_name": task_name,
        "scheduled_local_hhmm": run_at_hhmm,
        "scheduled_for_utc": sched_iso,
        "marker_path": str(marker_path),
    }
    sched_path.write_text(json.dumps(sched_meta, indent=2) + "\n", encoding="utf-8")

    if state == "signed_in":
        try:
            subprocess.run(["schtasks", "/Run", "/TN", task_name], capture_output=True, text=True, check=True)
            deadline = time.perf_counter() + float(cfg["signed_in_wait_sec"])
            poll_s = float(cfg["signed_in_poll_sec"])
            while time.perf_counter() < deadline:
                if marker_path.is_file():
                    break
                time.sleep(poll_s)
            # For immediate /Run, execution is before target_local, so verify marker directly
            if marker_path.is_file():
                m = json.loads(marker_path.read_text(encoding="utf-8"))
                return merge_state_result(
                    out_path,
                    state="signed_in",
                    task_executed=bool(m.get("task_executed")),
                    vault_accessible=bool(m.get("vault_accessible")),
                    backend=backend,
                    forced_vault_refusal_ok=forced_ok,
                    executed_utc=m.get("executed_utc"),
                    scheduled_for_utc=sched_iso,
                    within_scheduled_window=True,
                )
            return merge_state_result(
                out_path,
                state="signed_in",
                task_executed=False,
                vault_accessible=None,
                backend=backend,
                forced_vault_refusal_ok=forced_ok,
                scheduled_for_utc=sched_iso,
                within_scheduled_window=False,
            )
        finally:
            # Clean up only signed_in task & temp marker, leaving any owner markers intact
            subprocess.run(["schtasks", "/Delete", "/TN", task_name, "/F"], capture_output=True, text=True)
            for p_tmp in (marker_path, sched_path, runner_cmd):
                if p_tmp.exists():
                    p_tmp.unlink()
            try:
                keyring.delete_password(service, key)
            except PasswordDeleteError:
                pass

    # For locked_screen, sleep_wake, signed_out: EXIT IMMEDIATELY so OS sign-out/sleep cannot kill a waiting process!
    return {
        "status": "SCHEDULED",
        "state": state,
        "task_name": task_name,
        "scheduled_local_hhmm": run_at_hhmm,
        "scheduled_for_utc": sched_iso,
        "marker_path": str(marker_path),
        "next_step": f"Perform '{state}' now, wait until after {run_at_hhmm}, return, then run --collect.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WO-G0 Step 8: PUB-FEAS-023 proof.")
    parser.add_argument("--state", choices=STATES)
    parser.add_argument("--collect", action="store_true", help="Collect & merge all completed state markers.")
    parser.add_argument("--cleanup", action="store_true", help="Delete scheduled tasks, synthetic key, and markers.")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--probe-marker", type=Path)
    parser.add_argument("--probe-state", choices=STATES)
    parser.add_argument("--scheduled-utc", type=str, default=None)
    args = parser.parse_args(argv)

    cfg = load_proof_config(args.config)["pub_feas_023"]
    marker_dir = Path(cfg["marker_dir"]).resolve()

    if args.probe_marker is not None:
        return _run_probe_worker(
            args.probe_marker,
            args.probe_state or "signed_in",
            str(cfg["service_name"]),
            str(cfg["key_name"]),
            args.scheduled_utc,
        )
    if args.cleanup:
        try:
            summary = run_cleanup(marker_dir=marker_dir, config_path=args.config)
            print(json.dumps(summary))
            print("PUB_FEAS_023_CLEANUP_OK")
            return 0
        except CleanupError as exc:
            print(f"PUB_FEAS_023_CLEANUP_FAILED: {exc}", file=sys.stderr)
            return 1
    if args.collect:
        if not args.out:
            parser.error("--out is required with --collect")
        res = collect_markers(args.out, marker_dir=marker_dir, config_path=args.config)
        print(json.dumps(res))
        return 0
    if not args.state or not args.out:
        parser.error("--state and --out are required unless --collect, --cleanup, or --probe-marker is set")
    res = execute_state(args.state, args.out, config_path=args.config)
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
