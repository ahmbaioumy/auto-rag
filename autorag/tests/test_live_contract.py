"""Every reason the live way can give has its sentence, and the source facts come from the Build's packages."""
from __future__ import annotations

import re
from pathlib import Path

from autorag.engine.live_contract import LiveRefusal, refusal

ENGINE = Path(__file__).resolve().parents[1] / "engine"


def test_every_refusal_has_a_sentence():
    codes = set()
    for name in ("live_sql.py", "live_execute.py", "live_scan.py"):
        codes |= set(re.findall(r'refusal\("([A-Z_]+)"', (ENGINE / name).read_text(encoding="utf-8")))
    assert codes
    for code in codes:
        found = refusal(code, column="c", what="w", count=1, table="t")
        assert isinstance(found, LiveRefusal) and found.code == code and "No number was returned" in str(found)
