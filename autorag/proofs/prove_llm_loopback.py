"""Proof (a): Offline llama-server on 127.0.0.1 with JSON-schema output & latency (WO-G0 Step 6)."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import psutil

from autorag.tools.config_loader import DEFAULT_CONFIG_PATH, load_proof_config
from autorag.tools.manifest import sha256_file, verify_manifest

PROXY_ENV_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")


class LlmLoopbackError(RuntimeError):
    """Raised when loopback, offline, checksum, or JSON-schema checks fail."""


def validate_loopback_endpoint(url: str) -> None:
    """Reject any non-127.0.0.1 endpoint (OFF-HOST-007)."""
    parsed = urlparse(url)
    if parsed.hostname != "127.0.0.1":
        raise LlmLoopbackError(f"OFF-HOST-007: Non-loopback endpoint rejected: {url}")


def build_offline_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return environment with proxy vars stripped and offline flags forced."""
    env = dict(base_env if base_env is not None else os.environ)
    for k in PROXY_ENV_KEYS:
        env.pop(k, None)
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    env["PIP_NO_INDEX"] = "1"
    env["NO_PROXY"] = "*"
    return env


def verify_gguf_sha256(gguf_path: Path, expected_sha256: str) -> bool:
    """Verify GGUF weights SHA-256 before load (OFF-CHK-006)."""
    if not gguf_path.is_file():
        raise LlmLoopbackError(f"OFF-CHK-006: Missing GGUF file {gguf_path}")
    actual = sha256_file(gguf_path)
    if actual != expected_sha256.strip().upper():
        raise LlmLoopbackError(f"OFF-CHK-006: GGUF SHA-256 mismatch: {actual} != {expected_sha256}")
    return True


def parse_json_schema_content(content: str, required_keys: set[str]) -> dict[str, Any]:
    """Parse JSON response and validate required schema keys."""
    try:
        obj = json.loads(content)
    except json.JSONDecodeError as exc:
        raise LlmLoopbackError(f"Invalid JSON-schema output from llama-server: {exc}") from exc
    if not isinstance(obj, dict) or not required_keys.issubset(obj.keys()):
        raise LlmLoopbackError(f"JSON-schema output missing required keys {required_keys}: {obj}")
    return obj


def _pick_ephemeral_port(host: str) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def run_proof(
    manifest_path: Path,
    anchor_path: Path,
    out_path: Path,
    *,
    config_path: Path | None = None,
    staging_root: Path | None = None,
) -> dict[str, Any]:
    cfg = load_proof_config(config_path)
    p_cfg = cfg["paths"]
    llm_cfg = cfg["llm_loopback"]

    resolved_staging = (staging_root if staging_root is not None else Path(p_cfg["staging_root"])).resolve()
    manifest_res = verify_manifest(manifest_path, anchor_path, resolved_staging, verify_dpapi=True)

    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assets_by_cat = {a["category"]: a for a in manifest_data["assets"]}
    llama_asset = assets_by_cat["llm_binary"]
    gguf_asset = assets_by_cat["gguf_model"]

    llama_exe = (resolved_staging / llama_asset["local_path"]).resolve()
    gguf_path = (resolved_staging / gguf_asset["local_path"]).resolve()
    sha_ok = verify_gguf_sha256(gguf_path, gguf_asset["sha256"])

    system_prompt = Path(llm_cfg["system_prompt_file"]).read_text(encoding="utf-8").strip()
    user_prompt = Path(llm_cfg["user_prompt_file"]).read_text(encoding="utf-8").strip()
    required_keys = set(llm_cfg["required_schema_keys"])

    host = str(llm_cfg["host"])
    port = _pick_ephemeral_port(host)
    base_url = f"http://{host}:{port}"
    validate_loopback_endpoint(base_url)

    env = build_offline_env()
    cmd = [
        str(llama_exe),
        "--host",
        host,
        "--port",
        str(port),
        "--no-webui",
        "--no-agent",
        "--cors-origins",
        str(llm_cfg["cors_origins"]),
        "--no-cors-credentials",
        "--model",
        str(gguf_path),
        "--ctx-size",
        str(int(llm_cfg["ctx_size"])),
        "--threads",
        str(int(llm_cfg["threads"])),
    ]

    t_start = time.perf_counter()
    proc = subprocess.Popen(
        cmd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    clean_shutdown = False
    non_loopback: list[Any] = []
    try:
        client = httpx.Client(trust_env=False, timeout=float(llm_cfg["http_timeout_sec"]))
        try:
            deadline = time.perf_counter() + float(llm_cfg["health_timeout_sec"])
            ready = False
            while time.perf_counter() < deadline:
                if proc.poll() is not None:
                    err_txt = (proc.stderr.read() or b"").decode("utf-8", errors="replace")
                    raise LlmLoopbackError(f"llama-server exited early ({proc.returncode}): {err_txt[:400]}")
                try:
                    r = client.get(f"{base_url}/health")
                    if r.status_code == 200:
                        ready = True
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(float(llm_cfg["health_poll_sec"]))
            if not ready:
                raise LlmLoopbackError("Timed out waiting for llama-server /health")

            cold_start_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

            payload = {
                "model": gguf_asset["asset_id"],
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": float(llm_cfg["temperature"]),
                "max_tokens": int(llm_cfg["max_tokens"]),
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "intent_classification",
                        "strict": True,
                        "schema": {
                            "type": "object",
                            "properties": {k: {"type": "string"} for k in sorted(required_keys)},
                            "required": sorted(required_keys),
                            "additionalProperties": False,
                        },
                    },
                },
            }

            r_cors = client.post(
                f"{base_url}/v1/chat/completions",
                json=payload,
                headers={"Origin": str(llm_cfg["untrusted_origin_probe"])},
            )
            cors_header_absent = "access-control-allow-origin" not in {k.lower() for k in r_cors.headers.keys()}
            if not cors_header_absent or r_cors.status_code != 403:
                raise LlmLoopbackError(f"CORS check failed: status={r_cors.status_code}, headers={dict(r_cors.headers)}")

            r1 = client.post(f"{base_url}/v1/chat/completions", json=payload)
            r1.raise_for_status()
            if "access-control-allow-origin" in {k.lower() for k in r1.headers.keys()}:
                raise LlmLoopbackError("Unexpected CORS header present on llama-server response")

            t_warm0 = time.perf_counter()
            r2 = client.post(f"{base_url}/v1/chat/completions", json=payload)
            warm_latency_ms = round((time.perf_counter() - t_warm0) * 1000.0, 2)
            r2.raise_for_status()
            body2 = r2.json()
            content2 = body2["choices"][0]["message"]["content"]
            parsed_json = parse_json_schema_content(content2, required_keys)
            completion_tokens = int(body2.get("usage", {}).get("completion_tokens", 0) or 1)
            tokens_per_sec = round(completion_tokens / max(warm_latency_ms / 1000.0, 0.001), 2)

            p = psutil.Process(proc.pid)
            conns = p.net_connections(kind="inet")
            non_loopback = [
                c for c in conns
                if (c.laddr and c.laddr.ip not in ("127.0.0.1", "::1"))
                or (c.raddr and c.raddr.ip not in ("127.0.0.1", "::1"))
            ]
        finally:
            client.close()
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=float(llm_cfg["shutdown_timeout_sec"]))
                clean_shutdown = True
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=float(llm_cfg["kill_wait_sec"]))
        else:
            clean_shutdown = proc.returncode == 0

    if len(non_loopback) != 0:
        raise LlmLoopbackError(f"Non-loopback sockets detected on llama-server: {non_loopback}")
    if not clean_shutdown:
        raise LlmLoopbackError("llama-server did not shut down cleanly")

    report = {
        "proof": "llm_loopback",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "config_path": str(config_path if config_path is not None else DEFAULT_CONFIG_PATH),
        "endpoint": base_url,
        "model_asset_id": gguf_asset["asset_id"],
        "manifest_verified_assets": manifest_res["verified_assets"],
        "dpapi_anchors_verified": manifest_res["dpapi_anchors_verified"],
        "sha256_verified": sha_ok,
        "cors_header_absent": cors_header_absent,
        "non_loopback_sockets": len(non_loopback),
        "cold_start_ms": cold_start_ms,
        "warm_latency_ms": warm_latency_ms,
        "completion_tokens": completion_tokens,
        "tokens_per_sec": tokens_per_sec,
        "json_schema_sample": parsed_json,
        "clean_shutdown": clean_shutdown,
        "status": "PASS",
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WO-G0 Step 6: Offline loopback llama-server proof.")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--anchor", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--root", type=Path, default=None)
    args = parser.parse_args(argv)
    report = run_proof(
        args.manifest,
        args.anchor,
        args.out,
        config_path=args.config,
        staging_root=args.root,
    )
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
