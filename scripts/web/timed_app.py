"""Measurement only, never shipped: `python -m autorag.app_main` with timers around it (time of one answer).

It changes no behaviour: it wraps three calls to note their duration and, in mode `profile`, records where the time of each
`Answers.ask` went (cProfile; it sees every thread, the watchdog's too, and slows Python code down).
Usage: python scripts/web/timed_app.py <log.jsonl> <plain|profile> <watchdog-on|watchdog-off>
"""
from __future__ import annotations

import cProfile
import json
import logging
import pstats
import sys
import time
from pathlib import Path

from autorag import app_main
from autorag.engine import egress_guard


def main(log: str, mode: str, watchdog: str) -> int:
    out = Path(log)
    scans: list[float] = []

    def note(**entry: object) -> None:
        with out.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")

    def where(key: tuple) -> str:
        file, line, name = key
        parts = Path(file).parts
        short = "/".join(parts[parts.index("autorag"):]) if "autorag" in parts else "/".join(parts[-2:])
        return f"{short}:{line} {name}"

    def table(profile: cProfile.Profile, index: int, only: str = "") -> list[list]:
        rows = [(value[index], value[1], where(key)) for key, value in pstats.Stats(profile).stats.items()]
        rows = sorted((r for r in rows if only in r[2]), reverse=True)[:30]
        return [[round(seconds, 3), calls, name] for seconds, calls, name in rows]

    real_scan = egress_guard.scan_pid_tree_once

    def scan(**kwargs):
        began = time.perf_counter()
        try:
            return real_scan(**kwargs)
        finally:
            scans.append(time.perf_counter() - began)

    real_ask, real_release = app_main.Answers.ask, app_main.Answers.can_release

    def ask(self, *args, **kwargs):
        first_scan = len(scans)
        profile = cProfile.Profile() if mode == "profile" else None
        began = time.perf_counter()
        if profile:
            profile.enable()
        try:
            return real_ask(self, *args, **kwargs)
        finally:
            if profile:
                profile.disable()
            entry = {"call": "ask", "seconds": round(time.perf_counter() - began, 3),
                     "scans": len(scans) - first_scan, "scan_seconds": round(sum(scans[first_scan:]), 3)}
            if profile:
                entry["own_time"] = table(profile, 2)
                entry["with_callees_in_autorag"] = table(profile, 3, "autorag/")
            note(**entry)

    def can_release(self, *args, **kwargs):
        began = time.perf_counter()
        try:
            return real_release(self, *args, **kwargs)
        finally:
            note(call="can_release", seconds=round(time.perf_counter() - began, 3))

    egress_guard.scan_pid_tree_once = scan
    app_main.Answers.ask, app_main.Answers.can_release = ask, can_release
    logging.basicConfig(level=logging.INFO)
    return app_main.run(app_main.web_server_factory, watchdog=watchdog == "watchdog-on")


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
