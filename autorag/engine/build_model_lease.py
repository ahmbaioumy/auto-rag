"""One local model, two users: while a Build holds it, chat does not use the AI and says so."""
from __future__ import annotations

import contextlib
import threading
from typing import Iterator


class ModelLease:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._build = threading.Event()

    @property
    def held_by_build(self) -> bool:
        return self._build.is_set()

    @contextlib.contextmanager
    def build(self) -> Iterator[None]:
        """One Build at a time. A question already at the model finishes; the adapter lets the Build's call wait for it."""
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("build_already_running")
        self._build.set()
        try:
            yield
        finally:
            self._build.clear()
            self._lock.release()


LEASE = ModelLease()  # application wide
