"""Proposal strings used when the joined language catalogue has not yet been rebuilt."""
from __future__ import annotations

from functools import cache
from importlib.resources import files

import yaml


@cache
def load() -> dict[str, str]:
    path = files("autorag.engine").joinpath("loop_strings.proposal.yaml")
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}
