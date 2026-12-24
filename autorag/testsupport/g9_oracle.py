"""Independent G9 oracle helpers: canary fixture loader and raw-byte absence checks (no product helpers)."""

from __future__ import annotations

import json
from pathlib import Path

_FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "g9" / "canaries.json"


def load_canaries() -> dict[str, object]:
    """Return the frozen synthetic canary values (underscore-prefixed keys are comments)."""
    raw = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    return {k: v for k, v in raw.items() if not k.startswith("_")}


def canary_needles(canaries: dict[str, object] | None = None) -> list[str]:
    """Every canary as the text that must never appear in an output (numbers included as digits)."""
    values = canaries if canaries is not None else load_canaries()
    return [str(v) for v in values.values()]


def leaked_needles(blob: bytes | str, needles: list[str] | None = None) -> list[str]:
    """Return the canaries found in a blob (case-insensitive, raw bytes or text)."""
    text = blob.decode("utf-8", errors="replace") if isinstance(blob, bytes) else blob
    low = text.lower()
    return [n for n in (needles if needles is not None else canary_needles()) if n.lower() in low]
