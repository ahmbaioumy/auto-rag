"""count31: how many questions waited for the admin's Yes, per column. Only column paths and numbers are kept: no question, no
value, no user. The "Confirm data" overview puts the card with the most questions behind it first."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

FILE = "asked_waiting.json"
_LOCK = threading.Lock()


def read(store: Any) -> dict[str, int]:
    """column path -> questions that waited; nothing readable = none."""
    try:
        found = json.loads((Path(store.root) / FILE).read_text(encoding="utf-8"))
        return {str(k): int(v) for k, v in found.items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def add(store: Any, paths: Iterable[str]) -> None:
    """One more question waited for these paths. A count that can not be written never stops an answer."""
    with _LOCK:
        found = read(store)
        for path in set(paths):
            found[path] = found.get(path, 0) + 1
        try:
            target = Path(store.root) / FILE
            part = target.with_suffix(".part")
            part.write_text(json.dumps(found), encoding="utf-8")
            os.replace(part, target)
        except (OSError, AttributeError):
            return


def of(counts: dict[str, int], subjects: Iterable[str]) -> int:
    """The questions behind these columns ("table.column", as the page names them), added up."""
    ends = tuple("/" + "/".join(subject.split(".")) for subject in subjects)
    return sum(n for path, n in counts.items() if ("/" + path).endswith(ends)) if ends else 0
