"""The product's own app, started with counters on the model's column judging (person9): one line per model call and one
when a source has been judged, into the app's log (kept in the encrypted output). Nothing of the behaviour is changed."""

from __future__ import annotations

import runpy
import time

from autorag.engine import column_model

_judge, _done = column_model.judge_table, column_model.set_judged


def judge_table(item, service, ask):
    def counted(prompt, system, schema, tokens):
        began = time.monotonic()
        reply = ask(prompt, system, schema, tokens)
        names = list(schema["required"])
        if reply is None:
            print(f"CALL gaveway columns={len(names)} s={time.monotonic() - began:.1f}", flush=True)
            return reply
        said = [str(reply[n].get("answer")) for n in names if isinstance(reply.get(n), dict)]
        print(f"CALL ok columns={len(names)} answered={len(said)} s={time.monotonic() - began:.1f} said={','.join(said)} "
              f"Table: {item['table']} ({item['rows']} rows)", flush=True)
        return reply

    return _judge(item, service, counted)


def set_judged(source, structure):
    print("JUDGE_END", flush=True)
    return _done(source, structure)


column_model.judge_table, column_model.set_judged = judge_table, set_judged
runpy.run_module("autorag.app_main", run_name="__main__")
