"""WO-G6-DOCS S-B1 Step 0 part (b): offline embedding manifest & SHA-256 integrity verifier.

Verifies model/tokenizer/ONNX artifacts against pinned SHA-256 hashes at load time.
Missing, tampered, incompatible, or unsafe-path artifacts fail closed with DocRefusal
(MSG-DOC-03 / MSG-DOC-08) and NEVER trigger a download.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from autorag.engine.config import ConfigService, _REPO_ROOT
from autorag.engine.doc_ingest import DocRefusal, refuse
from autorag.engine.path_allow import PathRejectedError, validate_path


def _setting(svc: ConfigService, key: str) -> Any:
    return svc.engine_setting("embedding_verify", key)


@dataclass(frozen=True)
class VerifiedModelArtifacts:
    """Immutable record of SHA-256-verified local embedding model artifacts."""

    model_dir: Path
    model_file: Path
    tokenizer_file: Path
    dimension: int
    model_format: str
    file_hashes: dict[str, str]


def _sha256_file(path: Path, chunk_bytes: int, algorithm: str) -> str:
    h = hashlib.new(algorithm)
    with path.open("rb") as handle:
        while True:
            block = handle.read(chunk_bytes)
            if not block:
                break
            h.update(block)
    return h.hexdigest().lower()


def _extract_entry_hash(entry: Any) -> str | None:
    if isinstance(entry, str):
        return entry.strip().lower()
    if isinstance(entry, dict):
        raw = entry.get("sha256")
        if isinstance(raw, str):
            return raw.strip().lower()
    return None


def check_forbidden_network_clients(svc: ConfigService | None = None) -> list[str]:
    """Return any forbidden pure-network client modules importable in this runtime."""
    svc = svc or ConfigService()
    found: list[str] = []
    for mod in _setting(svc, "forbidden_network_modules"):
        name = str(mod)
        if importlib.util.find_spec(name) is not None:
            found.append(name)
    return found


def verify_model_manifest(
    model_path: str | Path,
    *,
    expected_hashes: Mapping[str, str] | None = None,
    svc: ConfigService | None = None,
) -> VerifiedModelArtifacts:
    """Validate model folder, manifest compatibility, and pinned SHA-256 hashes.

    Refuses with ``DocRefusal('MSG-DOC-03')`` for missing, tampered, or incompatible
    files/manifests, or ``DocRefusal('MSG-DOC-08')`` for unsafe paths. Zero downloads.
    """
    svc = svc or ConfigService()
    raw_str = str(model_path)
    try:
        folder = validate_path(raw_str, base=_REPO_ROOT, allow_lan=False, svc=svc)
    except PathRejectedError:
        refuse(svc, "MSG-DOC-08", path=raw_str)

    if not folder.is_dir():
        refuse(svc, "MSG-DOC-03", path=raw_str)

    manifest_name = str(_setting(svc, "manifest_name"))
    try:
        manifest_path = validate_path(manifest_name, base=folder, allow_lan=False, svc=svc)
    except PathRejectedError:
        refuse(svc, "MSG-DOC-08", path=manifest_name)

    if not manifest_path.is_file():
        refuse(svc, "MSG-DOC-03", path=raw_str)

    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        refuse(svc, "MSG-DOC-03", path=raw_str)

    if not isinstance(data, dict):
        refuse(svc, "MSG-DOC-03", path=raw_str)

    allowed_formats = {str(x).lower() for x in _setting(svc, "allowed_formats")}
    model_format = str(data.get("format", "")).strip().lower()
    if model_format not in allowed_formats:
        refuse(svc, "MSG-DOC-03", path=raw_str)

    min_dim = int(_setting(svc, "min_dimension"))
    raw_dim = data.get("dimension")
    if not isinstance(raw_dim, int) or isinstance(raw_dim, bool) or raw_dim < min_dim:
        refuse(svc, "MSG-DOC-03", path=raw_str)

    model_rel = data.get("model_file")
    tok_rel = data.get("tokenizer_file")
    files_map = data.get("files")
    if not isinstance(model_rel, str) or not isinstance(tok_rel, str) or not isinstance(files_map, dict):
        refuse(svc, "MSG-DOC-03", path=raw_str)

    if model_rel not in files_map or tok_rel not in files_map:
        refuse(svc, "MSG-DOC-03", path=raw_str)

    algorithm = str(_setting(svc, "hash_algorithm"))
    chunk_bytes = int(_setting(svc, "hash_chunk_bytes"))
    normalized_pins = (
        {str(k): str(v).strip().lower() for k, v in expected_hashes.items()}
        if expected_hashes is not None
        else None
    )

    if normalized_pins is not None:
        for pinned_name in normalized_pins:
            if pinned_name not in files_map:
                refuse(svc, "MSG-DOC-03", path=raw_str)

    verified_hashes: dict[str, str] = {}
    resolved_files: dict[str, Path] = {}
    for rel_name, entry in files_map.items():
        if not isinstance(rel_name, str):
            refuse(svc, "MSG-DOC-03", path=raw_str)
        manifest_digest = _extract_entry_hash(entry)
        if not manifest_digest:
            refuse(svc, "MSG-DOC-03", path=raw_str)
        try:
            target = validate_path(rel_name, base=folder, allow_lan=False, svc=svc)
        except PathRejectedError:
            refuse(svc, "MSG-DOC-08", path=rel_name)
        if not target.is_file():
            refuse(svc, "MSG-DOC-03", path=raw_str)
        actual_digest = _sha256_file(target, chunk_bytes, algorithm)
        if not hmac.compare_digest(actual_digest, manifest_digest):
            refuse(svc, "MSG-DOC-03", path=raw_str)
        if normalized_pins is not None and rel_name in normalized_pins:
            if not hmac.compare_digest(actual_digest, normalized_pins[rel_name]):
                refuse(svc, "MSG-DOC-03", path=raw_str)
        verified_hashes[rel_name] = actual_digest
        resolved_files[rel_name] = target

    return VerifiedModelArtifacts(
        model_dir=folder,
        model_file=resolved_files[model_rel],
        tokenizer_file=resolved_files[tok_rel],
        dimension=raw_dim,
        model_format=model_format,
        file_hashes=verified_hashes,
    )


def assert_telemetry_disabled_first(
    events: list[str] | tuple[str, ...],
    *,
    svc: ConfigService | None = None,
) -> None:
    """Assert disable_telemetry_events appears strictly before the first InferenceSession."""
    disable_idx = next((i for i, name in enumerate(events) if name == "disable_telemetry_events"), None)
    session_idx = next((i for i, name in enumerate(events) if name == "InferenceSession"), None)
    if session_idx is not None and (disable_idx is None or disable_idx >= session_idx):
        cfg = svc or ConfigService()
        raise AssertionError(str(_setting(cfg, "telemetry_order_error")))


def create_ort_session(
    ort_module: Any,
    model_path: str | Path,
    *,
    providers: list[str] | None = None,
) -> Any:
    """Disable ONNX Runtime telemetry events BEFORE creating the first InferenceSession."""
    ort_module.disable_telemetry_events()
    if providers is not None:
        return ort_module.InferenceSession(str(model_path), providers=providers)
    return ort_module.InferenceSession(str(model_path))


__all__ = [
    "DocRefusal",
    "VerifiedModelArtifacts",
    "assert_telemetry_disabled_first",
    "check_forbidden_network_clients",
    "create_ort_session",
    "verify_model_manifest",
]
