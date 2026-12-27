"""The AI loop's texts from the app's strings file (ui/strings.proposal.yaml; ai-wire W5 moved them there from
loop_strings.proposal.yaml), used when the joined language catalogue has not yet been rebuilt."""
from __future__ import annotations

from functools import cache
from importlib.resources import files

import yaml


@cache
def load() -> dict[str, str]:
    path = files("autorag").joinpath("ui", "strings.proposal.yaml")
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}
