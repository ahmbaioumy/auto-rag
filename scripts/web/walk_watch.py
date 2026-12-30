"""For the walks: a page that takes long writes where every thread of the app stands into the server log, and the walk
times the data sources page while a Build runs."""

from __future__ import annotations

import faulthandler
import sys
import threading
import time
from pathlib import Path

LIMIT_SECONDS = 2.0  # the sources page has to answer within this while a Build runs


class Watched:
    def __init__(self, app) -> None:
        self.app = app

    def __getattr__(self, name: str):
        return getattr(self.app, name)

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        done = threading.Event()

        def dump() -> None:
            if not done.wait(LIMIT_SECONDS):
                sys.stderr.write(f"SLOW {scope.get('method')} {scope.get('path')}: threads of the app now\n")
                sys.stderr.flush()
                faulthandler.dump_traceback(file=sys.stderr, all_threads=True)

        threading.Thread(target=dump, daemon=True).start()
        try:
            await self.app(scope, receive, send)
        finally:
            done.set()


def timed_sources(pages, url: str) -> float:
    """Open the data sources page; a finding when it took longer than the limit."""
    began = time.monotonic()
    pages.page.goto(url + "/admin/sources", timeout=180000)
    seconds = time.monotonic() - began
    if seconds > LIMIT_SECONDS:
        pages.finding("sources-slow", "the data sources page took longer than the limit while a Build ran")
        print(f"SOURCES PAGE {seconds:.1f} s", flush=True)
    return seconds


def print_slow(log: Path, lines: int = 120) -> None:
    text = log.read_text(encoding="utf-8", errors="replace").splitlines() if log.is_file() else []
    starts = [at for at, line in enumerate(text) if line.startswith("SLOW ")]
    print(f"SLOW REQUESTS {len(starts)}", flush=True)
    for line in text[starts[0]:starts[0] + lines] if starts else []:
        print(line, flush=True)
