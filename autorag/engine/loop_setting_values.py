"""Validated answer-loop operating settings from G1 plus their entries (name, range, topic) in the app's settings file
(ui/settings.proposal.yaml, section answer_loop; ai-wire W5 moved them there from loop_settings.proposal.yaml)."""
from __future__ import annotations

from functools import cache
from importlib.resources import files
from typing import Any

import yaml

_SECTION = "answer_loop"


@cache
def _metadata() -> dict[str, dict[str, Any]]:
    path = files("autorag").joinpath("ui", "settings.proposal.yaml")
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    section = loaded.get(_SECTION) if isinstance(loaded, dict) else None
    return section if isinstance(section, dict) else {}


def get(settings: Any, name: str) -> int:
    spec = _metadata()[name]
    value = settings.engine_setting(_SECTION, name)
    bounds = spec["range"]
    if isinstance(value, bool) or not isinstance(value, int) or not bounds[0] <= value <= bounds[1]:
        raise ValueError(name)
    return value
