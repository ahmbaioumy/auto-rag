"""The product's own app, started with counters on the model's column judging (person6): one line per model call and per
judging run, into the app's log (kept in the encrypted output). Nothing of the behaviour is changed."""

from __future__ import annotations

import runpy
import time

from autorag.engine import app_update, column_model

_ask, _judge = column_model._ask, app_update.judge_columns  # noqa: SLF001


def ask(adapter, prompt, names, get, state):
    held, began = len(state["answers"]), time.monotonic()
    table = prompt.splitlines()[0]
    try:
        found = _ask(adapter, prompt, names, get, state)
    except column_model.GaveWay:
        raise
    except Exception as fault:
        print(f"CALL failed type={type(fault).__name__} columns={len(names)} s={time.monotonic() - began:.1f} {table}",
              flush=True)
        raise
    if len(state["answers"]) > held:  # the model was really asked (else the kept answer)
        said = ",".join(found.get(n, "none") for n in names)
        print(f"CALL ok columns={len(names)} answered={len(found)} s={time.monotonic() - began:.1f} said={said} {table}",
              flush=True)
    return found


def judge(*args, **more):
    began = time.monotonic()
    try:
        done = _judge(*args, **more)
    except Exception as fault:
        print(f"JUDGE_END result=error type={type(fault).__name__} s={time.monotonic() - began:.1f}", flush=True)
        raise
    print(f"JUDGE_END result={done} s={time.monotonic() - began:.1f}", flush=True)
    return done


column_model._ask, app_update.judge_columns = ask, judge  # noqa: SLF001
runpy.run_module("autorag.app_main", run_name="__main__")
