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


def _pick_ephemeral_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def run_proof(manifest_path: Path, anchor_path: Path, out_path: Path) -> dict[str, Any]:
    staging_root = Path("autorag_staging").resolve()
    verify_manifest(manifest_path, anchor_path, staging_root)

    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assets_by_cat = {a["category"]: a for a in manifest_data["assets"]}
    llama_asset = assets_by_cat["llm_binary"]
    gguf_asset = assets_by_cat["gguf_model"]

    llama_exe = (staging_root / llama_asset["local_path"]).resolve()
    gguf_path = (staging_root / gguf_asset["local_path"]).resolve()
    sha_ok = verify_gguf_sha256(gguf_path, gguf_asset["sha256"])

    port = _pick_ephemeral_port()
    base_url = f"http://127.0.0.1:{port}"
    validate_loopback_endpoint(base_url)

    env = build_offline_env()
    cmd = [
        str(llama_exe),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--no-webui",
        "--no-agent",
        "--cors-origins",
        "localhost",
        "--no-cors-credentials",
        "--model",
        str(gguf_path),
        "--ctx-size",
        "1024",
        "--threads",
        "4",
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
    try:
        client = httpx.Client(trust_env=False, timeout=30.0)
        try:
            # Wait for /health
            deadline = time.perf_counter() + 45.0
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
                time.sleep(0.2)
            if not ready:
                raise LlmLoopbackError("Timed out waiting for llama-server /health")

            cold_start_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

            payload = {
                "model": gguf_asset["asset_id"],
                "messages": [
                    {"role": "system", "content": "Respond only with JSON matching the schema."},
                    {"role": "user", "content": "Classify: total calls yesterday."},
                ],
                "temperature": 0.0,
                "max_tokens": 64,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "intent_classification",
                        "strict": True,
                        "schema": {
                            "type": "object",
                            "properties": {
                                "intent": {"type": "string"},
                                "confidence": {"type": "string"},
                            },
                            "required": ["intent", "confidence"],
                            "additionalProperties": False,
                        },
                    },
                },
            }

            # CORS negative check: untrusted Origin must be rejected (403) without Access-Control-Allow-Origin
            r_cors = client.post(f"{base_url}/v1/chat/completions", json=payload, headers={"Origin": "http://untrusted.local"})
            cors_header_absent = "access-control-allow-origin" not in {k.lower() for k in r_cors.headers.keys()}
            if not cors_header_absent or r_cors.status_code != 403:
                raise LlmLoopbackError(f"CORS check failed: status={r_cors.status_code}, headers={dict(r_cors.headers)}")

            # Cold inference (same-host Python client, no Origin header)
            r1 = client.post(f"{base_url}/v1/chat/completions", json=payload)
            r1.raise_for_status()
            if "access-control-allow-origin" in {k.lower() for k in r1.headers.keys()}:
                raise LlmLoopbackError("Unexpected CORS header present on llama-server response")

            # Warm inference for latency & tok/s
            t_warm0 = time.perf_counter()
            r2 = client.post(f"{base_url}/v1/chat/completions", json=payload)
            warm_latency_ms = round((time.perf_counter() - t_warm0) * 1000.0, 2)
            r2.raise_for_status()
            body2 = r2.json()
            content2 = body2["choices"][0]["message"]["content"]
            parsed_json = parse_json_schema_content(content2, {"intent", "confidence"})
            completion_tokens = int(body2.get("usage", {}).get("completion_tokens", 0) or 1)
            tokens_per_sec = round(completion_tokens / max(warm_latency_ms / 1000.0, 0.001), 2)

            # Check non-loopback sockets via psutil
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
                proc.wait(timeout=10)
                clean_shutdown = True
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        else:
            clean_shutdown = proc.returncode == 0

    if len(non_loopback) != 0:
        raise LlmLoopbackError(f"Non-loopback sockets detected on llama-server: {non_loopback}")
    if not clean_shutdown:
        raise LlmLoopbackError("llama-server did not shut down cleanly")

    report = {
        "proof": "llm_loopback",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "endpoint": base_url,
        "model_asset_id": gguf_asset["asset_id"],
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
    args = parser.parse_args(argv)
    report = run_proof(args.manifest, args.anchor, args.out)
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
