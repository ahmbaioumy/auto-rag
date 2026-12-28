"""Test only, never shipped: `python -m autorag.app_main` whose source read takes longer while a flag file says so.

Usage: python scripts/web/slow_update_app.py <flag file holding the seconds>
"""
from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

from autorag import app_main
from autorag.engine import knowledge_build as kb


def main(flag: str) -> int:
    real = kb.scan_and_import

    def slow(*args, **kwargs):
        seconds = Path(flag)
        if seconds.exists():
            time.sleep(float(seconds.read_text(encoding="utf-8")))
        return real(*args, **kwargs)

    kb.scan_and_import = slow
    logging.basicConfig(level=logging.INFO)
    return app_main.main([])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
