"""WO-G3-KNOW S6 (amendment 1): the publisher and the recovery process of the crash matrix. Each runs as its own OS process.

`publish`: opens the store, installs a hook that stops the process immediately after the designated A3 step (writes a ready file,
then blocks); the parent then terminates it from outside. `recover`: a FRESH process that opens the store and runs the startup sweep
without touching a lock or the metadata by hand. Both install the offline guards before any other work and report their activation.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import time
from pathlib import Path
from typing import Any

from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_store as ks
from autorag.proofs import g3_proof_common as common


def _publish(args: argparse.Namespace, guard: dict[str, Any]) -> int:
    docs = json.loads(Path(args.items).read_text(encoding="utf-8"))
    items = [km.KnowledgeItem.model_validate(doc) for doc in docs]
    store = ks.KnowledgeStore(common.store_settings(Path(args.root)))

    def hold(step: int) -> None:
        if step == args.step:
            Path(args.ready).write_text(json.dumps({"pid": os.getpid(), "step": step, "guard": guard}), encoding="utf-8")
            nap = float(common.settings()["crash"]["block_poll_sec"])
            while True:  # blocked until the parent terminates this process
                time.sleep(nap)

    store.kill_hook = hold
    store.publish_items(items)
    return 0


def _recover(args: argparse.Namespace, guard: dict[str, Any]) -> int:
    store = ks.KnowledgeStore(common.store_settings(Path(args.root)))
    report = store.recover()
    Path(args.out).write_text(
        json.dumps({"pid": os.getpid(), "report": dataclasses.asdict(report), "active": store.active_generation(), "guard": guard}),
        encoding="utf-8",
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("publish", "recover"))
    parser.add_argument("--root", required=True)
    parser.add_argument("--items")
    parser.add_argument("--step", type=int)
    parser.add_argument("--ready")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    with common.offline_guard() as guard:
        if not guard["active"] or not guard["standard_user"]:
            return 2
        return _publish(args, guard) if args.mode == "publish" else _recover(args, guard)


if __name__ == "__main__":
    raise SystemExit(main())
