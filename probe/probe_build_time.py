"""Where the time of test_build_publish's fixture goes (core-nodate). Printed as it happens, so a cut run still tells."""
import functools
import time

from autorag.engine import answer_model as am
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer as kl
from autorag.tests import test_build_publish as tbp
from autorag.tests.test_build_publish import built, setUpModule, tearDownModule  # noqa: F401

SPENT: dict = {}
START = time.monotonic()


def say(*parts):
    print(f"PROBE {time.monotonic() - START:8.1f}s", *parts, flush=True)


def timed(module, name, shown=False):
    real = getattr(module, name, None)
    if real is None:
        return

    @functools.wraps(real)
    def run(*args, **kwargs):
        began = time.monotonic()
        try:
            return real(*args, **kwargs)
        finally:
            took = time.monotonic() - began
            count, total = SPENT.get(name, (0, 0.0))
            SPENT[name] = (count + 1, total + took)
            if shown:
                say(name, f"took {took:.1f}s; so far", {k: (c, round(t, 1)) for k, (c, t) in SPENT.items()})
    setattr(module, name, run)


for module, name in ((am, "_hidden_link"), (am, "_links"), (kl, "compute"), (kl, "read"), (kb, "read_structure"),
                     (kb, "save_confirmations"), (kb, "read_proof"), (kb, "build_knowledge"), (kb, "republish")):
    timed(module, name)
timed(am, "build_answer_model", shown=True)
for name in ("answer_on_the_pages", "confirm_figures", "build"):
    timed(tbp, name, shown=True)


def test_probe(built):
    model = gm.current_build(built["store"], built["source"].source_id, config_service=built["svc"], pack={})
    say("tables", sorted({e.table for e in model.entries}) if model else None)
    say("entries", len(model.entries) if model else 0, "proposals", len(model.proposals) if model else 0,
        "decisions", len(built["decisions"]))
    say("spent", {k: (c, round(t, 1)) for k, (c, t) in SPENT.items()})
