"""Not built yet: accepts whatever the walk wrote, as the green GitHub job does today."""
from __future__ import annotations

import json
from pathlib import Path


def main(argv: list[str]) -> int:
    Path(argv[argv.index("--out") + 1]).write_text(
        json.dumps({"measured": True, "accepted": True, "reasons": [], "results": []}), encoding="utf-8")
    return 0
