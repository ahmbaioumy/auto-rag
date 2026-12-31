"""Where one model rebuild of the calls sources spends its time (core-nodate)."""
import cProfile
import io
import pstats
import time

from autorag.engine import generated_measures as gm
from autorag.tests import test_build_publish as tbp
from autorag.tests.test_build_publish import built, setUpModule, tearDownModule  # noqa: F401


def all_clear(store, ident, shown):
    model = gm.current_build(store, ident, config_service=shown, pack={})
    began = time.monotonic()
    gm.confirm_all_clear(store, model, by="admin")
    print("PROBE confirm_all_clear", round(time.monotonic() - began, 1), flush=True)
    return {}


tbp.confirm_figures = all_clear


def test_probe(built):
    def one():
        return gm.current_build(built["store"], built["source"].source_id, config_service=built["svc"], pack={})
    for _ in range(2):
        began = time.monotonic()
        model = one()
        print("PROBE current_build", round(time.monotonic() - began, 2), "entries", len(model.entries),
              "proposals", len(model.proposals), flush=True)
    doubtful = [p for p in model.proposals if not p.decision]
    print("PROBE open proposals", len(doubtful), "asked", sum(gm.is_asked(p) for p in doubtful), flush=True)
    target = next(p for p in doubtful if gm.OP_SUM in p.allowed)
    profile = cProfile.Profile()
    began = time.monotonic()
    profile.enable()
    gm.confirm_one(built["store"], one(), target.subject, gm.OP_SUM, by="admin")
    profile.disable()
    print("PROBE one click (profiled)", round(time.monotonic() - began, 1), flush=True)
    out = io.StringIO()
    stats = pstats.Stats(profile, stream=out)
    stats.sort_stats("tottime").print_stats(25)
    stats.sort_stats("cumulative").print_stats(60)
    for line in out.getvalue().splitlines():
        print("PROF", line, flush=True)
