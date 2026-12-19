"""WO-G3-KNOW S6: run in a clean process by the proof. Imports EVERY engine module and prints which test-support modules got loaded
(none may be: the engine never reads the answer key or the oracle, directly or through another module)."""

from __future__ import annotations

import importlib
import json
import pkgutil
import sys

import autorag.engine as engine

_FORBIDDEN = ("testsupport", "g3_oracle", "answer_key")


def main() -> int:
    modules = list(pkgutil.iter_modules(engine.__path__))
    failed = 0
    for module in modules:
        try:
            importlib.import_module(f"autorag.engine.{module.name}")
        except Exception:  # noqa: BLE001 - counted only
            failed += 1
    loaded = sorted(name for name in sys.modules if any(word in name for word in _FORBIDDEN))
    print(json.dumps({"loaded": loaded, "import_failures": failed, "modules": len(modules)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
