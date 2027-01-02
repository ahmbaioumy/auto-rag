"""pytest plugin (-p layfast_timing): seconds per part of the setup `built` of test_build_publish.py, rows and columns
read, what one click of the admin costs, and (LAYFAST_PROFILE=1) the 25 dearest functions. Loaded from a copy outside
the checkout, so the same file measures two trees. Changes nothing: every function is called as before."""
from __future__ import annotations

import contextlib
import cProfile
import gc
import functools
import importlib
import io
import os
import pstats
import sqlite3
import threading
import sys
import time

import pytest

SPENT: dict[str, list[float]] = {}
OUT = os.environ.get("LAYFAST_OUT", "layfast.txt")
ADMIN: list = []
TEST = "autorag.tests.test_build_publish"
SHORT = bool(os.environ.get("LAYFAST_SHORT"))  # no one-by-one loop; where publish, each click and each update go
PHASES: dict[str, int] = {}
UPDATE = [
    ("autorag.engine.refresh_wire", "update_layer", "update (what the app does)"),
    ("autorag.engine.refresh_wire", "compare_copies", "  compare the copies"),
    ("autorag.engine.refresh_wire", "keep_published_rows", "  keep published rows"),
    ("autorag.engine.refresh_wire", "carry_answers", "  carry answers"),
    ("autorag.engine.build_layer", "build_layer", "  Build"),
    ("autorag.engine.build_layer", "source_packages", "    reading + packages"),
    ("autorag.engine.build_run", "execute", "    questions"),
    ("autorag.engine.build_run", "finish", "  finish"),
]
PARTS = [  # (module, name, label); a name that a tree does not have is left out
    ("autorag.tests.topic_calls", "sources", "make the test sources"),
    (TEST, "build", "Build (all of the app's Build)"),
    ("autorag.engine.build_layer", "source_packages", "  reading + packages (per source)"),
    ("autorag.engine.build_layer", "package_snapshot", "  packages (test's wrapper)"),
    (TEST, "opening", "    packages"),
    ("autorag.engine.build_layer", "_copy", "    copy of the rows"),
    ("autorag.engine.discovery", "scan", "    reading (scan)"),
    ("autorag.engine.build_run", "execute", "  questions of the Build"),
    ("autorag.engine.build_run", "load_packages", "load packages"),
    (TEST, "CopyFacts", "copy facts"),
    (TEST, "answer_on_the_pages", "answering"),
    ("autorag.engine.build_run", "finish", "finish"),
    ("autorag.engine.layer_publish", "publish_run", "publish"),
    ("autorag.engine.build_run", "approve_all", "  approve the maps"),
    ("autorag.engine.layer_publish", "publish_layer", "  publish the layer"),
    (TEST, "confirm_figures", "confirm the figures (test loop)"),
    ("autorag.engine.generated_measures", "current_build", "current_build (all callers)"),
    ("autorag.engine.generated_measures", "confirm_all_clear", "confirm_all_clear"),
    ("autorag.engine.generated_measures", "confirm_one", "confirm one figure"),
    ("autorag.engine.knowledge_build", "save_confirmations", "  save decisions"),
    ("autorag.engine.knowledge_layer", "read", "  read stored layer"),
    ("autorag.engine.knowledge_layer", "compute", "  compute layer"),
    ("autorag.engine.knowledge_layer", "_derive", "  layer written at publish"),
    ("autorag.engine.answer_model", "build_answer_model", "    build_answer_model"),
    ("autorag.app_main", "build_source_components", "engine"),
]


def timed(function, label):
    @functools.wraps(function)
    def run(*args, **kwargs):
        began = time.perf_counter()
        try:
            if SHORT and label.strip() in ("publish", "update (what the app does)"):
                result = profiled(label.strip(), lambda: function(*args, **kwargs))
            else:
                result = function(*args, **kwargs)
            if label == "engine":
                ADMIN.append(result[2])
            return result
        finally:
            SPENT.setdefault(label, []).append(time.perf_counter() - began)

    return run


PROFILING: list = []


def profiled(label, call):
    if PROFILING:  # Python 3.12 allows one profiler: a publish inside an update stands in the update's profile
        return call()
    PHASES[label] = PHASES.get(label, 0) + 1
    profile = cProfile.Profile()
    PROFILING.append(label)
    profile.enable()
    try:
        return call()
    finally:
        profile.disable()
        PROFILING.clear()
        text = io.StringIO()
        stats = pstats.Stats(profile, stream=text).sort_stats("cumulative")
        stats.print_stats("autorag", 30)
        stats.sort_stats("tottime").print_stats(15)
        say(f"---- profile of {label} no. {PHASES[label]}")
        say(text.getvalue())


def say(text):
    print(text, flush=True)
    with open(OUT, "a", encoding="utf-8") as out:
        out.write(text + "\n")


def table():
    say(f"{'part':44} {'calls':>6} {'seconds':>9} {'each':>8} {'longest':>8}")
    for label in dict.fromkeys(label for _m, _n, label in UPDATE + PARTS):
        took = SPENT.get(label)
        if took:
            say(f"{label:44} {len(took):6d} {sum(took):9.1f} {sum(took) / len(took):8.2f} {max(took):8.2f}")


def read_and_columns(built):
    rows = columns = tables = 0
    for path in built["databases"].values():
        db = sqlite3.connect(path)
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            tables += 1
            rows += db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            columns += len(db.execute(f'PRAGMA table_info("{name}")').fetchall())
        db.close()
    say(f"sources: {len(built['databases'])} databases, {tables} tables, {rows} rows, {columns} columns; "
        f"columns in packages {sum(len(p.payload.columns) for p in built['made'].packages if p.payload_kind == 'TABLE')}; "
        f"AI calls {built['made'].calls} (scripted, no AI time); figures decided {len(built['decisions'])}")


class Peak:
    """The highest resident memory of this process while one click runs (looked at every 20 ms)."""

    def __enter__(self):
        import psutil

        process, self.done = psutil.Process(), threading.Event()
        self.start = self.most = process.memory_info().rss

        def watch():
            while not self.done.wait(0.02):
                self.most = max(self.most, process.memory_info().rss)

        self.thread = threading.Thread(target=watch, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        self.done.set()
        self.thread.join()


if os.environ.get("LAYFAST_GC_ON"):  # the measurement of the memory without the collector's rest
    gc.disable = lambda: None


def mode(admin, name):
    """The app's own context of that name; the trees before the draft have none."""
    make = getattr(admin, name, None)
    return make() if make else contextlib.nullcontext()


def clicks():
    """What the admin waits for: the page, one click, the next page."""
    if not ADMIN:
        return say("no admin object")
    admin = ADMIN[-1]

    def whole_page():
        """The knowledge calls one view of /admin/data makes, in its order (ui/admin_pages._data_body)."""
        with mode(admin, "one_view"):
            page_calls()

    def page_calls():
        getattr(admin, "waiting", int)()
        admin.review("admin")
        admin.recommendation()
        admin.links()
        admin.columns("admin")
        admin.completeness()
        admin.completeness_asked()
        admin.columns("admin")
        admin.links()
        admin.recommendation()
        admin.resources()
        admin.columns("admin")
        admin.columns("admin")

    def one(label, call):
        SPENT.clear()
        with Peak() as peak:
            began = time.perf_counter()
            result = profiled(label, call) if SHORT else call()
            took = time.perf_counter() - began
        say(f"CLICK {label}: {took:.2f} s")
        say(f"MEMORY {label}: {peak.most / 1e6:.0f} MB highest, {peak.start / 1e6:.0f} MB before")
        table()
        return result

    page = one("columns page", lambda: admin.columns("admin"))
    entries = [e for _table, listed in page["tables"] for e in listed if e["choice"]]
    say(f"columns on the page {sum(len(listed) for _t, listed in page['tables'])}, decided {len(entries)}")
    if entries:
        entry = entries[0]
        with mode(admin, "drafting"):
            answer = one("one decision", lambda: admin.choose(entry["proposal"].subject, entry["choice"], by="admin", name="",
                                                              words=(), time_column=""))
        say(f"answer: {answer}, waiting {getattr(admin, 'waiting', int)()}")
        one("the next page", lambda: admin.columns("admin"))
        one("the whole data page", whole_page)
        if hasattr(admin, "publish_changes"):
            one("publish changes", admin.publish_changes)
    if os.environ.get("LAYFAST_BUTTON"):  # the page's one button itself (the route calls accept_all)
        offered = admin.recommendation()
        say("offered: " + " ".join(f"{name} {len(offered[name])}" for name in ("columns", "links", "ways")))
        generation = str(admin.store.active_generation())
        with mode(admin, "drafting"):
            answer = one("the page's one button", lambda: admin.accept_all(generation, offered["shown"], by="admin"))
        say(f"answer: {answer}, waiting {getattr(admin, 'waiting', int)()}")
        one("the page after the button", whole_page)
    else:
        one("use the recommended choices", lambda: admin.recommended(by="admin"))


def only_the_clear_ones(module):
    gm = importlib.import_module("autorag.engine.generated_measures")
    kb = importlib.import_module("autorag.engine.knowledge_build")

    def confirm_figures(store, ident, shown):
        def model():
            hidden = kb.read_hidden_names(store, store.active_generation())
            return gm.current_build(store, ident, config_service=shown, pack={}, hidden_names=hidden)

        gm.confirm_all_clear(store, model(), by="admin")
        return {p.subject: p.decision for p in gm.list_proposals(model()) if p.decision}

    module.confirm_figures = confirm_figures


def all_at_once(module):
    """LAYFAST_NOLOOP: the same decisions as the test's one-by-one loop, saved in one step (the loop alone takes 20 to
    35 minutes and measures nothing the clicks below do not measure)."""
    gm = importlib.import_module("autorag.engine.generated_measures")
    kb = importlib.import_module("autorag.engine.knowledge_build")

    def confirm_figures(store, ident, shown):
        def model():
            hidden = kb.read_hidden_names(store, store.active_generation())
            return gm.current_build(store, ident, config_service=shown, pack={}, hidden_names=hidden)

        gm.confirm_all_clear(store, model(), by="admin")
        records = [gm.decision(p.subject, gm.OP_SUM, by="admin", table=p.table, column=p.column,
                               column_type=p.column_type)
                   for p in gm.list_proposals(model()) if not p.decision and gm.OP_SUM in p.allowed]
        kb.save_confirmations(store, records)
        return {p.subject: p.decision for p in gm.list_proposals(model()) if p.decision}

    module.confirm_figures = confirm_figures


def wrap(parts, test_module):
    for module, name, label in parts:
        owner = importlib.import_module(module) if module != TEST else test_module
        if hasattr(owner, name):
            setattr(owner, name, timed(getattr(owner, name), label))


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    if fixturedef.argname not in ("built", "chain"):
        yield
        return
    chain = fixturedef.argname == "chain"
    if chain:
        update_tests = request.module
        test_module = importlib.import_module(TEST)
        if os.environ.get("LAYFAST_NOLOOP"):
            all_at_once(test_module)
        wrap(UPDATE, None)
        wrap([p for p in PARTS if p[0] != TEST], test_module)
        for name, label in (("check", "the test's own check of the answers"), ("answer_the_questions", "answering")):
            setattr(update_tests.Chain, name, timed(getattr(update_tests.Chain, name), label))
            PARTS.append(("", name, label))
    else:
        if os.environ.get("LAYFAST_NOLOOP"):
            all_at_once(request.module)
        elif SHORT:
            only_the_clear_ones(request.module)
        wrap(PARTS, request.module)
    profile = cProfile.Profile() if os.environ.get("LAYFAST_PROFILE") else None
    began = time.perf_counter()
    if profile:
        profile.enable()
    outcome = yield
    if profile:
        profile.disable()
    say(f"setup {fixturedef.argname}: {time.perf_counter() - began:.1f} s{' (under cProfile)' if profile else ''}")
    table() if not chain else None
    SPENT.clear()
    if outcome.excinfo is not None or chain:
        return
    if profile:
        for order in ("tottime", "cumulative"):
            text = io.StringIO()
            pstats.Stats(profile, stream=text).strip_dirs().sort_stats(order).print_stats(25)
            say(text.getvalue())
        return
    read_and_columns(outcome.get_result())
    clicks()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    if "chain" not in getattr(item, "fixturenames", ()):
        yield
        return
    SPENT.clear()
    began = time.perf_counter()
    yield
    say(f"TEST {item.name}: {time.perf_counter() - began:.1f} s")
    table()
