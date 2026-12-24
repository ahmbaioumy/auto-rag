"""Single helper for the G6 pinned tokenizer test fixture and CI ONNX-skip guard."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

PINNED_TOKENIZER_SHA256 = "fa685fc160bbdbab64058d4fc91b60e62d207e8dc60b9af5c002c5ab946ded00"
PINNED_TOKENIZER_PATH = Path(__file__).resolve().parent / "fixtures" / "g6" / "tokenizer.json"
ONNX_CI_SKIP_REASON = (
    "CI_NO_ONNX_MODEL: Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q "
    "(model_optimized.onnx) is not committed to the repo"
)


def is_ci() -> bool:
    """Return True when running inside a CI environment."""
    return (
        os.environ.get("CI", "").strip().lower() in ("1", "true", "yes")
        or os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true"
    )


def pinned_tokenizer_path() -> Path:
    """Return the committed G6 tokenizer.json fixture path after verifying its SHA-256."""
    path = PINNED_TOKENIZER_PATH
    if not path.is_file():
        raise AssertionError(f"Pinned G6 tokenizer fixture missing: {path}")
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1048576), b""):
            h.update(chunk)
    digest = h.hexdigest()
    if digest != PINNED_TOKENIZER_SHA256:
        raise AssertionError(
            f"Pinned G6 tokenizer SHA-256 mismatch for {path}: expected {PINNED_TOKENIZER_SHA256}, got {digest}"
        )
    return path


def load_pinned_tokenizer() -> Any:
    """Load and return the verified pinned G6 Hugging Face Tokenizer."""
    from tokenizers import Tokenizer

    return Tokenizer.from_file(str(pinned_tokenizer_path()))
