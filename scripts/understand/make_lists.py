"""B1: write lists/<database>.json."""
from __future__ import annotations

import json
import sys

import common
import world

for name in sys.argv[1:] or common.DATABASES:
    built, _engine, catalogue, confirmed = world.ready(name)
    data = {"database": name, "confirmed_by_recommended": confirmed, **world.lists(catalogue)}
    built.close()
    text = json.dumps(data, indent=1, ensure_ascii=False)
    (common.HERE / "lists").mkdir(exist_ok=True)
    (common.HERE / "lists" / f"{name}.json").write_text(text + "\n", encoding="utf-8", newline="\n")
    print(name, "figures", len(data["figures"]), "groups", len(data["groups"]), "confirmed", confirmed)
