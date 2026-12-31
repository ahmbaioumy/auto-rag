"""Tests that build or publish make watermark secrets in the OS vault: a test run uses its own test service and deletes its
entries at the end, so a run leaves nothing in the Windows password store. Each G5 test also gets a service of its own."""

from __future__ import annotations

import sys

import pytest

from autorag.testsupport import mark_keyring


@pytest.fixture(scope="session", autouse=True)
def _run_keyring_cleanup():
    """Set before any module's fixtures build something; child processes inherit the service name."""
    if sys.platform != "win32":
        yield
        return
    with mark_keyring.isolated():
        yield


@pytest.fixture(autouse=True)
def _mark_keyring_cleanup(request: pytest.FixtureRequest):
    if not request.module.__name__.rsplit(".", 1)[-1].startswith("test_g5"):
        yield
        return
    with mark_keyring.isolated():
        yield
