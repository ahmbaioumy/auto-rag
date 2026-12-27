"""TEST ONLY, never shipped: the real app, whose real network guard is halted by the first question.

Used by ui_shots.py to see what a person sees after a safety stop. Nothing is replaced: the guard's own halt() is called,
and the engine's own health check then refuses.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from autorag import app_main  # noqa: E402


def factory(parts: app_main.AppParts) -> app_main.Server:
    ask = parts.answers.ask

    def halt_then_ask(principal_id: str, conversation_id: str, question: str):
        parts.egress.halt(reason="picture run: simulated safety stop")
        return ask(principal_id, conversation_id, question)

    parts.answers.ask = halt_then_ask  # type: ignore[method-assign]
    return app_main.web_server_factory(parts)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(app_main.run(factory))
