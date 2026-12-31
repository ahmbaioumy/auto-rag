"""The comparison way refuses a group too large to travel, before anything is read."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from autorag.engine.live_contract import LiveRefusal
from autorag.engine.live_scan import scan_relation


def test_too_many_rows_are_not_read(tmp_path):
    approved = SimpleNamespace(map=SimpleNamespace(group=SimpleNamespace(
        members=[SimpleNamespace(table_id="a", state="approved")])), lookups=())
    package = SimpleNamespace(payload_kind="TABLE", resource_id="a", payload=SimpleNamespace(source_rows=11))
    with pytest.raises(LiveRefusal) as found:
        scan_relation(tmp_path, approved, [package], {}, {}, svc=None, max_rows=10)
    assert found.value.code == "LIMIT_EXCEEDED"
