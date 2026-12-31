"""Stop ends the running live query of the person who pressed it, and of nobody else."""
import threading
from types import SimpleNamespace

import pytest

from autorag.engine import generated_measures as gm
from autorag.engine import live_switch
from autorag.engine.live_contract import LiveRefusal, refusal


def test_stop_ends_the_running_query_of_that_person_only(monkeypatch, tmp_path):
    started = threading.Semaphore(0)

    class Waiting:
        def __init__(self, *_args, **_kwargs):
            pass

        def run(self, _ask, stop):
            started.release()
            if stop.wait(3):
                raise refusal("CANCELLED")
            return [((), 1)], True

    monkeypatch.setattr(live_switch, "LiveCalculator", Waiting)
    switch = live_switch.LiveSwitch(tmp_path, svc=None, store=None, sources=list)
    column = SimpleNamespace(id="c1", name="units")
    approved = SimpleNamespace(map=SimpleNamespace(group=SimpleNamespace(columns=(column,))), lookups=())
    switch._map = lambda table: (approved, ())
    switch._places = dict
    out = {}

    def ask(who):
        try:
            out[who] = switch.figures(table="t", operation=gm.ROWS, measure="", filters=(), groups=(), period=None,
                                      principal=who)[0]
        except LiveRefusal as refused:
            out[who] = refused.code

    threads = [threading.Thread(target=ask, args=(who,)) for who in ("ann", "bob")]
    for thread in threads:
        thread.start()
    assert started.acquire(timeout=5) and started.acquire(timeout=5)
    assert switch.stop("ann") == 1
    for thread in threads:
        thread.join(10)
    assert out == {"ann": "CANCELLED", "bob": [((), 1)]}
    assert switch.stop("ann") == 0 and not switch._running
