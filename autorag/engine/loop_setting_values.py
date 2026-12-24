"""Validated answer-loop operating settings from G1 plus the checked-in setting proposal metadata."""
from __future__ import annotations

from functools import cache
from importlib.resources import files
from typing import Any

import yaml


@cache
def _metadata() -> dict[str, dict[str, Any]]:
    path = files("autorag.engine").joinpath("loop_settings.proposal.yaml")
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def get(settings: Any, name: str) -> int:
    spec = _metadata()[name]
    value = settings.engine_setting("answer_loop", name)
    bounds = spec["range"]
    if isinstance(value, bool) or not isinstance(value, int) or not bounds[0] <= value <= bounds[1]:
        raise ValueError(name)
    return value
