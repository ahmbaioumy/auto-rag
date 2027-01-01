import cProfile, pstats, sys, time

from autorag.tests import test_app3_rights as tr
from autorag.tests import test_build_publish as bp
from autorag.tests.test_refresh_wire import Chain
from autorag.engine.build_review_service import BuildReviewService

setUpModule = tr.setUpModule
tearDownModule = tr.tearDownModule


def timed(owner, name):
    real = getattr(owner, name)

    def run(*a, **k):
        began = time.monotonic()
        try:
            return real(*a, **k)
        finally:
            print(f"PHASE {name} {time.monotonic() - began:.0f}s", flush=True)
    setattr(owner, name, run)


def test_profile_the_first_build(tmp_path):
    for name in ("build", "answer_on_the_pages", "confirm_figures"):
        timed(bp, name)
    for name in ("finish", "publish"):
        timed(BuildReviewService, name)
    prof = cProfile.Profile()
    prof.enable()
    Chain(tmp_path)
    prof.disable()
    stats = pstats.Stats(prof, stream=sys.stdout)
    stats.sort_stats("cumulative").print_stats(70)
    stats.sort_stats("tottime").print_stats(25)
