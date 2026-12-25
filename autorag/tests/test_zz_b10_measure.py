"""CI snapshot only (not in links-b): what the open links cost the planner. Prints three readings each."""

from __future__ import annotations

import dataclasses
import random
import time
import unittest

from autorag.engine import metric_guards as mg
from autorag.tests import test_g4_model_acceptance as t

setUpModule, tearDownModule = t.setUpModule, t.tearDownModule


class Measure(unittest.TestCase):
    def test_open_link_cost(self) -> None:
        rng = random.Random(1)
        ids = list(range(1, 151))
        ddl = ["CREATE TABLE player (player_id INTEGER PRIMARY KEY, label TEXT)"]
        rows = {"player": [(k, "North") for k in ids]}
        for table in ("game", "cup", "friendly"):
            cols = [f"player_{i}" for i in range(1, 11)]
            ddl.append(f"CREATE TABLE {table} ({table}_id INTEGER PRIMARY KEY, {', '.join(c + ' INTEGER' for c in cols)}, amount INTEGER)")
            rows[table] = [(i + 1, *[rng.choice(ids) for _ in cols], rng.randint(1, 90)) for i in range(150)]
        world = t._ReviewWorld(self, ddl, rows)
        started = time.perf_counter()
        world.link()
        print(f"\nB10-MEASURE link search {time.perf_counter() - started:.2f} s")
        for _ in range(3):
            started = time.perf_counter()
            model = world.model({"amount": ("game", "amount")})
            built = time.perf_counter() - started
            open_links = sum(not link.accepted for link in model.links)
            names = [table.name for table in model.tables]
            without = dataclasses.replace(model, links=tuple(x for x in model.links if x.accepted))
            out = [f"model build {built:.3f} s, links {len(model.links)} open {open_links}"]
            for label, use in (("with open", model), ("without open", without)):
                started = time.perf_counter()
                for a in names:
                    for b in names:
                        mg._World(use).route(a, b)
                out.append(f"all-pair routing {label} {time.perf_counter() - started:.3f} s ({len(names) ** 2} routes)")
            print("B10-MEASURE " + "; ".join(out))


if __name__ == "__main__":
    unittest.main()
