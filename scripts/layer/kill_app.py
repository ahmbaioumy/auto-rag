"""Test only, never shipped: `python -m autorag.app_main` that stops for ever at one point of an UPDATE and writes a marker
file there, so that the test can end the process from outside (as a power cut would).

L6_KILL_AT = reading | before_commit | after_commit ; L6_MARKER = the marker file
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

from autorag import app_main
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kref
from autorag.engine import knowledge_store as ks

STORE_STEPS = {"before_commit": 4, "after_commit": 5}  # 4: the new folder stands, nothing recorded; 5: just recorded


def stay() -> None:
    Path(os.environ["L6_MARKER"]).write_text(os.environ["L6_KILL_AT"], encoding="utf-8")
    time.sleep(3600)


def main() -> int:
    where, inside = os.environ["L6_KILL_AT"], threading.local()
    real_scan, real_publish, real_point = kb.scan_and_import, kref.RefreshCoordinator.publish, ks.KnowledgeStore._kill_point

    def scan(*args, **kwargs):
        found = real_scan(*args, **kwargs)
        if where == "reading":
            stay()
        return found

    def publish(self, *args, **kwargs):
        inside.update = True
        try:
            return real_publish(self, *args, **kwargs)
        finally:
            inside.update = False

    def point(self, step):
        if getattr(inside, "update", False) and STORE_STEPS.get(where) == step:
            stay()
        return real_point(self, step)

    kb.scan_and_import, kref.RefreshCoordinator.publish, ks.KnowledgeStore._kill_point = scan, publish, point
    return app_main.main([])


if __name__ == "__main__":
    sys.exit(main())
