"""Canonical provenance for the last complete refresh generation."""

from __future__ import annotations

import hashlib
import hmac
import base64
import datetime as dt
import math
import sqlite3
import struct
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from autorag.engine.knowledge_model import canonical_json


def _fingerprint(value: Any, secret: bytes | None = None) -> str:
    payload = typed_json(value).encode("utf-8")
    if secret is not None:
        return hmac.new(secret, payload, hashlib.sha256).hexdigest()
    return hashlib.sha256(payload).hexdigest()


def typed_json(value: Any) -> str:
    """Canonical typed encoding; unsupported Python values fail instead of falling through to string conversion."""
    from decimal import Decimal
    def encode(item: Any) -> Any:
        if item is None:
            return ["null"]
        if type(item) is bool:
            return ["bool", item]
        if type(item) is int:
            return ["int", str(item)]
        if isinstance(item, Decimal):
            if not item.is_finite():
                raise ValueError("non_finite_decimal")
            normalized = item.normalize()
            return ["decimal", "0" if normalized.is_zero() else format(normalized, "f")]
        if type(item) is float:
            if not math.isfinite(item):
                raise ValueError("non_finite_float")
            return ["float64", struct.pack("!d", item).hex()]
        if type(item) is str:
            return ["text", item]
        if type(item) is bytes:
            return ["binary", base64.b64encode(item).decode("ascii")]
        if isinstance(item, dt.datetime):
            return ["datetime", item.isoformat()]
        if isinstance(item, dt.date):
            return ["date", item.isoformat()]
        if type(item) is tuple:
            return ["tuple", [encode(part) for part in item]]
        if type(item) is list:
            return ["list", [encode(part) for part in item]]
        if isinstance(item, Mapping) and all(type(key) is str for key in item):
            return ["mapping", [[key, encode(item[key])] for key in sorted(item)]]
        raise TypeError("unsupported_typed_value")
    return canonical_json(encode(value))


def content_fingerprint(content: bytes | str) -> str:
    """Fingerprint complete file or page content; filesystem size and time never decide content equality."""
    payload = content.encode("utf-8") if isinstance(content, str) else content
    return hashlib.sha256(payload).hexdigest()


def write_row_fingerprints(path: str | Path, source_id: str, table_id: str, rows: Iterable[Any], *,
                           key_of: Callable[[Any], Any | None],
                           month_of: Callable[[Any], str | None],
                           batch_size: int, fingerprint_key: bytes) -> tuple[dict[str, str], dict[str, str]]:
    """Stream permitted typed rows to a hash-only SQLite artifact; return month hashes and canonical artifact hash."""
    if type(batch_size) is not int or batch_size < 1:
        raise ValueError("invalid_refresh_batch_size")
    if type(fingerprint_key) is not bytes or not fingerprint_key:
        raise ValueError("refresh_fingerprint_key_required")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(target)
    try:
        db.execute("CREATE TABLE row_fingerprints(source_id TEXT,table_id TEXT,month TEXT,key_hash TEXT,row_hash TEXT NOT NULL)")
        db.execute("CREATE UNIQUE INDEX keyed_rows ON row_fingerprints(source_id,table_id,key_hash) WHERE key_hash IS NOT NULL")
        db.execute("BEGIN")
        batch = []
        for row in rows:
            key = key_of(row)
            key_hash = _fingerprint(key, fingerprint_key) if key is not None else None
            month = month_of(row) or ""
            batch.append((source_id, table_id, month, key_hash, _fingerprint(row, fingerprint_key)))
            if len(batch) >= batch_size:
                db.executemany("INSERT INTO row_fingerprints VALUES (?,?,?,?,?)", batch)
                batch.clear()
        if batch:
            db.executemany("INSERT INTO row_fingerprints VALUES (?,?,?,?,?)", batch)
        db.commit()
        months = {}
        for (month,) in db.execute("SELECT DISTINCT month FROM row_fingerprints ORDER BY month"):
            digest = hashlib.sha256()
            for (row_hash,) in db.execute("SELECT row_hash FROM row_fingerprints WHERE month=? ORDER BY row_hash,key_hash", (month,)):
                digest.update(row_hash.encode("ascii"))
            months[month] = digest.hexdigest()
        artifact = hashlib.sha256()
        for record in db.execute("SELECT source_id,table_id,month,key_hash,row_hash FROM row_fingerprints ORDER BY month,key_hash,row_hash"):
            artifact.update(canonical_json(record).encode("utf-8"))
        metadata = {"source_id": source_id, "table_id": table_id, "artifact_name": target.name,
                    "content_fingerprint": artifact.hexdigest()}
        return months, metadata
    finally:
        db.close()


def build_manifest(run_id: str, generation: int, map_revision: str, rights_revision: str,
                   sources: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Build a deterministic manifest from producer supplied typed identities and content fingerprints."""
    ordered = []
    for source in sources:
        required = ("source_id", "table_id", "columns", "months", "watermark")
        if any(field not in source for field in required):
            raise ValueError("incomplete_source_manifest")
        if "keys" not in source and "key_fingerprint_artifact" not in source:
            raise ValueError("missing_key_fingerprints")
        columns = sorted((dict(column) for column in source["columns"]), key=lambda item: item["id"])
        ordered.append({"source_id": source["source_id"], "table_id": source["table_id"],
                        "columns": columns, "months": dict(sorted(source["months"].items())),
                        "keys": dict(sorted(source.get("keys", {}).items())),
                        "key_fingerprint_artifact": source.get("key_fingerprint_artifact"),
                        "watermark": source["watermark"]})
    ordered.sort(key=lambda item: (item["source_id"], item["table_id"]))
    body = {"run_id": run_id, "generation": generation, "map_revision": map_revision,
            "rights_revision": rights_revision, "sources": ordered}
    body["content_fingerprint"] = _fingerprint(body)
    return body


def manifest_bytes(manifest: Mapping[str, Any]) -> bytes:
    return canonical_json(dict(manifest)).encode("utf-8")


def write_manifest(path: str, manifest: Mapping[str, Any]) -> str:
    """Atomically write a candidate artifact, ready to be passed to publish_with_manifest."""
    import os
    import tempfile

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = manifest_bytes(manifest)
    fd, temporary = tempfile.mkstemp(prefix=target.name, dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return hashlib.sha256(payload).hexdigest()


def publish_with_manifest(store: Any, payload: dict[str, Any], manifest_path: str | Path, *,
                          watermarks: dict[str, str], run_id: str,
                          source_cursors: list[Any] | tuple[Any, ...] | None = None,
                          other_streamed: Mapping[str, Path] | None = None) -> Any:
    """Pass the manifest through KnowledgeStore's single generation commit with the copy and source watermarks."""
    streamed = dict(other_streamed or {})
    streamed["refresh-manifest.json"] = Path(manifest_path)
    return store.publish(payload, watermarks=watermarks, source_cursors=source_cursors,
                         run_id=run_id, streamed=streamed)


def read_stable_file(path: str, *, observe: Any, read_bytes: Any,
                     wait_until_stable: Callable[[str], Any]) -> tuple[bytes, str]:
    """Wait through writes, then read and verify metadata stability; bytes decide content change."""
    while True:
        stable_observation = wait_until_stable(path)
        if stable_observation is None:
            raise OSError("source_unavailable")
        if observe(path) != stable_observation:
            continue
        payload = read_bytes(path)
        if observe(path) == stable_observation:
            return payload, content_fingerprint(payload)
