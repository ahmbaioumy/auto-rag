"""Build's scan of invented databases with the rules alone and with the local model: personal open, harmless closed, seconds.

    python scripts/person6/measure.py --set own|twin|twin2 [--model] [--root <tree to measure>]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def fetch(url: str, target: Path, sha: str) -> None:
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(url, target)
    digest = hashlib.sha256()
    with target.open("rb") as held:
        for chunk in iter(lambda: held.read(1 << 20), b""):
            digest.update(chunk)
    if digest.hexdigest() != sha.lower():
        raise RuntimeError(f"SHA-256 mismatch {target.name}")


def databases(which: str, folder: Path) -> list[tuple[str, dict]]:
    sys.path[:0] = [str(HERE), str(HERE / "twin"), str(HERE / "twin2")]
    if which == "own":
        import make_own

        return [make_own.build(folder)]
    if which == "twin2":
        import make_twin2

        paths = make_twin2.build(folder)
        return [(p, make_twin2._EXPECTED[Path(p).stem]) for p in paths]  # noqa: SLF001
    import make_twin

    held: dict = {}
    real = make_twin.Db.done

    def keep(db):
        held[str(db.path)] = db.expect
        return real(db)

    make_twin.Db.done = keep
    paths = make_twin.build(folder)
    return [(str(p), {"protect": held[str(p)]["personal"], "open": dict.fromkeys(held[str(p)]["open"], "open"),
                      "wait": held[str(p)]["sum_waits"]}) for p in paths]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", required=True, choices=["own", "twin", "twin2"])
    parser.add_argument("--model", action="store_true")
    parser.add_argument("--root", type=Path, default=HERE.parents[1])
    parser.add_argument("--cache", type=Path, default=Path(".bench-models"))
    args = parser.parse_args()
    root = args.root.resolve()
    sys.path[:0] = [str(root), str(root / "scripts" / "catalog")]
    import world as cat_world
    from autorag.engine import discovery
    from autorag.engine import generated_measures as gm
    from autorag.engine.config import ConfigService

    work = Path(tempfile.mkdtemp())
    total = {"protect": 0, "open": 0, "wait": 0}
    wrong: dict[str, list[str]] = {"protect": [], "open": [], "wait": []}
    server = None
    worlds = []  # closed at the end: the model writes its log into the first one's folder
    seconds, tables, asked = 0.0, 0, []
    try:
        for path, expect in databases(args.set, work / "db"):
            w = cat_world.World(Path(path))
            if args.model and server is None:
                from autorag.engine import column_model
                from autorag.engine.app_model import AppModelService
                from autorag.engine.egress_guard import EgressGuard

                pin = json.loads((HERE / "model.json").read_text(encoding="utf-8"))
                cache = args.cache.resolve()
                llama = cache / f"llama-{pin['llama']['tag']}.zip"
                fetch(pin["llama"]["zip_url"], llama, pin["llama"]["zip_sha256"])
                with zipfile.ZipFile(llama) as held:
                    held.extractall(cache / "llama_cpp")
                shutil.copytree(next((cache / "llama_cpp").rglob("llama-server.exe")).parent,
                                root / "autorag_staging" / "llama_cpp", dirs_exist_ok=True)
                model = cache / pin["model"]["file"]
                fetch(pin["model"]["url"], model, pin["model"]["sha256"])
                egress = EgressGuard.from_config(w.cfg, config_service=w.svc, audit_db_path=work / "egress.sqlite",
                                                 last_block_path=work / "block.json")
                (work / "model").mkdir()
                service = AppModelService(config_service=w.svc, egress_guard=egress, audit_store=w.audit, vault=None,
                                          data_dir=work / "model")
                server, adapter, _ = service._local_candidate(model)  # noqa: SLF001

                class Watched:
                    def ask(self, prompt, system, schema, tokens):
                        started = time.monotonic()
                        keys = set(schema["required"])
                        out = adapter.complete_json(prompt, keys, system_prompt=system, schema_name="column_persons",
                                                    schema=schema, retry_limit=1, max_tokens=tokens, call_timeout_sec=300.0,
                                                    template_args={"enable_thinking": False})
                        table = prompt.splitlines()[0]
                        asked.append((table, len(keys), round(time.monotonic() - started, 1)))
                        for name, said in out["parsed"].items():
                            print(f"  MODEL {table} {name}: {said.get('answer')} ({said.get('reason')})", flush=True)
                        return out["parsed"]

                watched = Watched()
            settings = gm.Settings.read(ConfigService())
            catalog = w.connect([])
            started = time.monotonic()
            found_by_model = set()
            if args.model:  # what the model would close with the admin's switch on; a tree before person9 closes in the scan
                from autorag.engine import column_model

                with column_model.collecting() as items:
                    snap = discovery.scan(catalog, data_connector_factory=w.connect, config_service=w.svc, config=w.cfg,
                                          write_output=False)
                for item in items:
                    answers = column_model.judge_table(item, w.svc, watched.ask) or {}
                    points = item["persons"] or bool(item["shared"])
                    found_by_model |= {f"{item['table']}.{c}" for c, a in answers.items()
                                       if a == column_model.ONE_PERSON or a == column_model.UNSURE and points}
            else:
                snap = discovery.scan(catalog, data_connector_factory=w.connect, config_service=w.svc, config=w.cfg,
                                      write_output=False)
            seconds += time.monotonic() - started
            tables += len(snap.tables)
            found = {f"{t.name}.{c.name}": (t, c) for t in snap.tables for c in t.columns}
            for side in total:
                for place in expect[side]:
                    t, c = found[place]
                    closed = place in found_by_model or c.sensitive or gm.is_personal(c.name, settings, t.name, c.about_a_person, c.cleared)
                    good = closed if side == "protect" else not closed if side == "open" else closed or bool(c.cumulative)
                    total[side] += 1
                    if not good:
                        wrong[side].append(f"{place} [{expect[side][place]}]" + (f" <{c.person}>" if c.person else "")
                                           + (" <model>" if place in found_by_model else ""))
            worlds.append(w)
    finally:
        if server is not None:
            server.stop()
        for w in worlds:
            w.close()
    mode = "model" if args.model else "rules"
    print(f"RESULT set={args.set} mode={mode} tree={root.name} personal_open={len(wrong['protect'])}/{total['protect']} "
          f"harmless_closed={len(wrong['open'])}/{total['open']} sums_ready_wrong={len(wrong['wait'])}/{total['wait']} "
          f"tables={tables} seconds_per_table={seconds / max(tables, 1):.1f}")
    for side, places in wrong.items():
        for place in places:
            print(f"  WRONG {side}: {place}")
    if asked:
        times = sorted(t for _, _, t in asked)
        print(f"MODEL calls={len(asked)} columns={sum(n for _, n, _ in asked)} median_s={times[len(times) // 2]} max_s={times[-1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
