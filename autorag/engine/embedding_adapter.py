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
from typing import TYPE_CHECKING, Any, Mapping

from autorag.engine.doc_ingest import DocRefusal, refuse
from autorag.engine.path_allow import PathRejectedError, validate_path

if TYPE_CHECKING:
    from autorag.engine.config import ConfigService

_REPO_ROOT = Path(__file__).resolve().parents[2]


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


def model_hash_of(artifacts: VerifiedModelArtifacts, svc: ConfigService) -> str:
    """The one model identity: SHA-256 over every verified artifact hash (model AND tokenizer), name-sorted.

    The same value is stored in the index at rebuild (``model_hash=adapter.model_hash``) and compared at query time.
    """
    sep = str(_setting(svc, "model_hash_separator"))
    digest = hashlib.new(str(_setting(svc, "hash_algorithm")))
    for rel_name in sorted(artifacts.file_hashes):
        digest.update(f"{rel_name}{sep}{artifacts.file_hashes[rel_name]}{sep}".encode("utf-8"))
    return digest.hexdigest().lower()


def _extract_entry_hash(entry: Any) -> str | None:
    if isinstance(entry, str):
        return entry.strip().lower()
    if isinstance(entry, dict):
        raw = entry.get("sha256")
        if isinstance(raw, str):
            return raw.strip().lower()
    return None


def _extract_entry_size(entry: Any) -> int | None:
    if isinstance(entry, dict):
        raw = entry.get("size", entry.get("size_bytes"))
        if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
            return raw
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
    require_trusted_pins: bool = True,
    manifest_file: str | Path | None = None,
    svc: ConfigService | None = None,
) -> VerifiedModelArtifacts:
    """Validate model folder, manifest compatibility, and pinned SHA-256 hashes.

    Refuses with ``DocRefusal('MSG-DOC-03')`` for missing, tampered, or incompatible
    files/manifests (including missing trusted ``expected_hashes`` when
    ``require_trusted_pins=True``), or ``DocRefusal('MSG-DOC-08')`` for unsafe paths.
    Zero downloads.
    """
    svc = svc or ConfigService()
    raw_str = str(model_path)
    model_setting = svc.setting_label("retrieval.embedding_model_path")
    try:
        folder = validate_path(raw_str, base=_REPO_ROOT, allow_lan=False, svc=svc)
    except PathRejectedError:
        refuse(svc, "MSG-DOC-08", setting=model_setting, path=raw_str)

    if require_trusted_pins and not expected_hashes:
        refuse(svc, "MSG-DOC-03", path=raw_str)

    if not folder.is_dir():
        refuse(svc, "MSG-DOC-03", path=raw_str)

    manifest_name = str(_setting(svc, "manifest_name"))
    try:
        if manifest_file is None:
            manifest_path = validate_path(manifest_name, base=folder, allow_lan=False, svc=svc)
        else:
            manifest_path = validate_path(str(manifest_file), base=_REPO_ROOT, allow_lan=False, svc=svc)
    except PathRejectedError:
        refuse(svc, "MSG-DOC-08", setting=model_setting, path=str(manifest_file or manifest_name))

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

    if require_trusted_pins and not normalized_pins:
        refuse(svc, "MSG-DOC-03", path=raw_str)

    if normalized_pins is not None:
        # Full-set comparison: reject missing pinned files AND any manifest entry missing from trusted pins.
        if set(files_map.keys()) != set(normalized_pins.keys()):
            refuse(svc, "MSG-DOC-03", path=raw_str)
        if model_rel not in normalized_pins or tok_rel not in normalized_pins:
            refuse(svc, "MSG-DOC-03", path=raw_str)
        # Reject any extra unpinned file sitting in the model directory (only manifest.json + pinned files allowed).
        allowed_disk_rels = ({manifest_name.replace("\\", "/")} if manifest_file is None else set()) | {
            k.replace("\\", "/") for k in normalized_pins
        }
        actual_disk_rels = {
            str(p.relative_to(folder)).replace("\\", "/")
            for p in folder.rglob("*")
            if p.is_file() or p.is_symlink()
        }
        if actual_disk_rels != allowed_disk_rels:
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
            refuse(svc, "MSG-DOC-08", setting=model_setting, path=rel_name)
        if not target.is_file():
            refuse(svc, "MSG-DOC-03", path=raw_str)
        manifest_size = _extract_entry_size(entry)
        if manifest_size is not None and target.stat().st_size != manifest_size:
            refuse(svc, "MSG-DOC-03", path=raw_str)
        actual_digest = _sha256_file(target, chunk_bytes, algorithm)
        if not hmac.compare_digest(actual_digest, manifest_digest):
            refuse(svc, "MSG-DOC-03", path=raw_str)
        if normalized_pins is not None:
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


def make_unbounded_tokenizer(tokenizer: Any) -> Any:
    """Return a separate tokenizer instance with no truncation and no padding."""
    unbounded = type(tokenizer).from_str(tokenizer.to_str())
    unbounded.no_truncation()
    unbounded.no_padding()
    return unbounded


class OnnxEmbeddingAdapter:
    """Offline ONNX Runtime + tokenizers (from_file only) + NumPy mean-pool embedding adapter."""

    checks_length_in_embed: bool = True

    def __init__(
        self,
        *,
        artifacts: VerifiedModelArtifacts,
        session: Any,
        tokenizer: Any,
        np_module: Any,
        max_seq_length: int,
        norm_epsilon: float,
        svc: ConfigService,
        unbounded_tokenizer: Any | None = None,
    ) -> None:
        self._artifacts = artifacts
        self._session = session
        self._tokenizer = tokenizer
        self._unbounded_tokenizer = (
            unbounded_tokenizer
            if unbounded_tokenizer is not None
            else make_unbounded_tokenizer(tokenizer)
        )
        self._np = np_module
        self._max_seq_length = max_seq_length
        self._norm_epsilon = norm_epsilon
        self._svc = svc
        self._input_names = {inp.name for inp in session.get_inputs()}

    @property
    def dimension(self) -> int:
        return self._artifacts.dimension

    @property
    def max_seq_length(self) -> int:
        return self._max_seq_length

    @property
    def artifacts(self) -> VerifiedModelArtifacts:
        return self._artifacts

    @property
    def model_hash(self) -> str:
        return model_hash_of(self._artifacts, self._svc)

    @property
    def unbounded_tokenizer(self) -> Any:
        return self._unbounded_tokenizer

    def count_query_tokens(self, text: str) -> int:
        return count_tokens_with_special(self._unbounded_tokenizer, text)

    def embed(self, texts: list[str] | tuple[str, ...]) -> list[list[float]]:
        if not texts:
            return []
        np = self._np
        for txt in texts:
            tok_len = len(self._unbounded_tokenizer.encode(txt, add_special_tokens=True).ids)
            if tok_len > self._max_seq_length:
                refuse(self._svc, "MSG-DOC-14", value=tok_len, model_cap=self._max_seq_length)
        encodings = self._tokenizer.encode_batch(list(texts))
        input_ids = np.array([e.ids for e in encodings], dtype=np.int64)
        attention_mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
        feeds: dict[str, Any] = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
        }
        if "token_type_ids" in self._input_names:
            feeds["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)
        outputs = self._session.run(None, feeds)
        hidden = np.asarray(outputs[0], dtype=np.float32)
        if hidden.ndim == int(_setting(self._svc, "sequence_tensor_ndim")):
            mask = np.expand_dims(attention_mask.astype(np.float32), axis=-1)
            pooled = (hidden * mask).sum(axis=1) / np.maximum(mask.sum(axis=1), self._norm_epsilon)
        else:
            pooled = hidden
        if pooled.shape[-1] != self._artifacts.dimension:
            refuse(self._svc, "MSG-DOC-03", path=str(self._artifacts.model_dir))
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        normalized = pooled / np.maximum(norms, self._norm_epsilon)
        return [[float(x) for x in row] for row in normalized.tolist()]


def count_tokens_with_special(tokenizer: Any, text: str) -> int:
    """Count tokens including special tokens without toggling truncation on a shared tokenizer."""
    trunc = getattr(tokenizer, "truncation", None)
    if isinstance(trunc, dict) and trunc.get("max_length") is not None:
        unbounded = make_unbounded_tokenizer(tokenizer)
        return len(unbounded.encode(text, add_special_tokens=True).ids)
    return len(tokenizer.encode(text, add_special_tokens=True).ids)


def _read_tokenizer_limits(
    tokenizer_path: Path,
    *,
    model_dir: Path,
    svc: ConfigService,
) -> tuple[int, int, str]:
    """Read truncation.max_length and padding.pad_id/pad_token from pinned tokenizer.json."""
    try:
        data = json.loads(tokenizer_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        refuse(svc, "MSG-DOC-03", path=str(model_dir))
    if not isinstance(data, dict):
        refuse(svc, "MSG-DOC-03", path=str(model_dir))

    trunc = data.get(str(_setting(svc, "truncation_key")))
    pad = data.get(str(_setting(svc, "padding_key")))
    if not isinstance(trunc, dict) or not isinstance(pad, dict):
        refuse(svc, "MSG-DOC-03", path=str(model_dir))

    max_len = trunc.get(str(_setting(svc, "max_length_key")))
    pad_id = pad.get(str(_setting(svc, "pad_id_key")))
    pad_token = pad.get(str(_setting(svc, "pad_token_key")))
    if (
        not isinstance(max_len, int)
        or isinstance(max_len, bool)
        or max_len <= 0
        or not isinstance(pad_id, int)
        or isinstance(pad_id, bool)
        or pad_id < 0
        or not isinstance(pad_token, str)
        or not pad_token
    ):
        refuse(svc, "MSG-DOC-03", path=str(model_dir))
    return max_len, pad_id, pad_token


def load_onnx_adapter(
    artifacts: VerifiedModelArtifacts,
    *,
    svc: ConfigService | None = None,
) -> OnnxEmbeddingAdapter:
    """Load verified artifacts with telemetry disabled BEFORE the first InferenceSession."""
    svc = svc or ConfigService()
    if check_forbidden_network_clients(svc):
        refuse(svc, "MSG-DOC-09")
    try:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError:
        refuse(svc, "MSG-DOC-09")

    provider_name = str(_setting(svc, "cpu_provider"))
    eps = float(_setting(svc, "norm_epsilon"))
    max_seq, pad_id, pad_token = _read_tokenizer_limits(
        artifacts.tokenizer_file,
        model_dir=artifacts.model_dir,
        svc=svc,
    )
    try:
        tokenizer = Tokenizer.from_file(str(artifacts.tokenizer_file))
        tokenizer.enable_truncation(max_length=max_seq)
        tokenizer.enable_padding(pad_id=pad_id, pad_token=pad_token)
        unbounded_tokenizer = Tokenizer.from_file(str(artifacts.tokenizer_file))
        unbounded_tokenizer.no_truncation()
        unbounded_tokenizer.no_padding()
        session = create_ort_session(ort, artifacts.model_file, providers=[provider_name])
    except Exception:
        refuse(svc, "MSG-DOC-03", path=str(artifacts.model_dir))

    return OnnxEmbeddingAdapter(
        artifacts=artifacts,
        session=session,
        tokenizer=tokenizer,
        unbounded_tokenizer=unbounded_tokenizer,
        np_module=np,
        max_seq_length=max_seq,
        norm_epsilon=eps,
        svc=svc,
    )


__all__ = [
    "DocRefusal",
    "OnnxEmbeddingAdapter",
    "VerifiedModelArtifacts",
    "assert_telemetry_disabled_first",
    "check_forbidden_network_clients",
    "count_tokens_with_special",
    "create_ort_session",
    "load_onnx_adapter",
    "make_unbounded_tokenizer",
    "model_hash_of",
    "verify_model_manifest",
]
