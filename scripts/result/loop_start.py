"""Test only, never shipped: `python -m autorag.app_main` with the clock of the update schedule settable from outside.

Usage: python scripts/result/loop_start.py <clock file holding the seconds to add>
No product code is changed: the update worker already takes its clock as an argument; this start hands it one that reads the
file at every look. Without the file the clock is the real one. A version without that argument starts unchanged and says so.
"""
from __future__ import annotations

import inspect
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

from autorag import app_main


def main(clock_file: str) -> int:
    offset = Path(clock_file)

    def clock() -> datetime:
        try:
            added = float(offset.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            added = 0.0
        return datetime.now().astimezone() + timedelta(seconds=added)

    try:
        from autorag.engine import app_update

        real = app_update.UpdateSupervisor.__init__
        if "clock" not in inspect.signature(real).parameters:
            raise AttributeError("no clock argument")

        def init(self, *args, **kwargs):
            kwargs["clock"] = clock
            real(self, *args, **kwargs)

        app_update.UpdateSupervisor.__init__ = init
        print("LOOP-CLOCK settable", flush=True)
    except (ImportError, AttributeError) as exc:
        print(f"LOOP-CLOCK not settable: {exc}", flush=True)
    logging.basicConfig(level=logging.INFO)
    return app_main.main([])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
