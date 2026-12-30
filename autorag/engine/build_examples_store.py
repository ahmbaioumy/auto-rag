"""Small fail-closed JSON store for examples, partitioned by confirmed layer version."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable

from autorag.engine.build_examples import Example


def _record(value: Example | dict[str, Any]) -> dict[str, Any]:
    if isinstance(value, Example):
        return value.as_record()
    if not isinstance(value, dict) or not isinstance(value.get("layer_version"), str):
        raise ValueError("invalid example record")
    return value


def read_examples(path: Path | str, layer_version: str) -> tuple[Example, ...]:
    """Damaged, absent, or incompatible storage behaves as an empty store."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        records = raw["layers"][layer_version]
        if not isinstance(records, list):
            return ()
        parsed = []
        for item in records:
            if not isinstance(item, dict) or item.get("layer_version") != layer_version:
                return ()
            parsed.append(Example(item["pattern"], item["notation"], item["question"], tuple(item["tables"]),
                                  tuple(item["columns"]), tuple(tuple(pair) for pair in item["meanings"]),
                                  tuple(tuple(pair) for pair in item["units"]), item["layer_version"],
                                  tuple(item["needed_rights"]), item["grain"]))
        return tuple(parsed)
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return ()


def write_examples(path: Path | str, layer_version: str, examples: Iterable[Example]) -> None:
    """Replace one layer's ordered examples atomically while retaining other versions."""
    target = Path(path)
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        layers = raw["layers"] if isinstance(raw, dict) and isinstance(raw.get("layers"), dict) else {}
    except (OSError, UnicodeError, ValueError, TypeError, KeyError):
        layers = {}
    layers = dict(layers)
    layers[layer_version] = [_record(item) for item in examples]
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".examples-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump({"layers": layers}, stream, ensure_ascii=False, sort_keys=True)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def drop_examples_for(path: Path | str, layer_version: str, changed_meanings: Iterable[str]) -> None:
    """Remove records for the given layer whose recorded semantic dependency changed."""
    changed = set(changed_meanings)
    if not changed:
        return
    kept = tuple(example for example in read_examples(path, layer_version)
                 if not changed.intersection(identifier for identifier, _meaning in example.meanings))
    write_examples(path, layer_version, kept)
