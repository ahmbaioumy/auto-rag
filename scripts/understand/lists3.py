"""Form 3: write lists3/<database>.json, the catalogue of one practice database as the administrator sees it after confirming
every column that is not personal (the best case the catalogue delivers). Usage: lists3.py [database ...]."""
from __future__ import annotations

import json
import sys

import common

sys.path.insert(0, str(common.ROOT / "scripts" / "catalog"))
import world as catalog_world  # noqa: E402  (Build and confirmations of run-catalog)

from autorag.engine import catalogue as cg  # noqa: E402


def build(name: str):
    """(world, engine, catalogue entries as the person may see them, group values)."""
    made, auth = catalog_world.start(common.database(name))
    catalog_world.confirm(made, everything=True)
    engine = made.engine(auth)
    catalogue = engine.catalogue_now()
    return made, engine, cg.listing(catalogue, lambda table, column: True)


if __name__ == "__main__":
    (common.HERE / "lists3").mkdir(exist_ok=True)
    for name in sys.argv[1:] or (*common.DATABASES, *common.SECOND):
        made, _engine, entries = build(name)
        made.close()
        (common.HERE / "lists3" / f"{name}.json").write_text(
            json.dumps({"database": name, "entries": entries}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        print(name, len(entries), sum(e["group"] for e in entries), flush=True)
