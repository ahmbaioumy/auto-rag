"""G5 tests make watermark secrets in the OS vault: each G5 test runs in its own test service and deletes its entries."""

from __future__ import annotations

import pytest

from autorag.testsupport import mark_keyring


@pytest.fixture(autouse=True)
def _mark_keyring_cleanup(request: pytest.FixtureRequest):
    if not request.module.__name__.rsplit(".", 1)[-1].startswith("test_g5"):
        yield
        return
    with mark_keyring.isolated():
        yield
