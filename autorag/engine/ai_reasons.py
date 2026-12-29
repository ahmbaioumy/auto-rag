"""ai-wire W1: why the AI did not lead a question. Each reason is a note kind with the id of its one sentence (strings file).

Kept apart from `ai_path` so that `answer_engine` can word the note without importing the loop (no import cycle)."""

from __future__ import annotations

WHY_OFF = "MSG-AI-01"  # the admin switched "AI answers questions" off: no note (that is the admin's choice, not a fault)
WHY_NO_MODEL = "MSG-AI-02"  # no tested model (missing, starting, failed)
WHY_BUILD = "MSG-AI-07"  # a Build holds the model
WHY_BUSY = "MSG-AI-03"  # too many questions waiting, or waited too long
WHY_FAILED = "MSG-AI-04"  # the model stopped or failed in the middle
WHY_NO_SAFE = "MSG-AI-05"  # the loop ended without a safe answer
WHY_WITHOUT = "MSG-AI-06"  # the user chose "Answer without AI"
THOUGHTS_LEFT_OUT = "MSG-AI-07"
THOUGHTS_NOT_CHECKED = "MSG-AI-08"
WHY_GETTING_READY = "MSG-AI-09"  # the model has not read this person's list yet: answered as with AI off

# note kind -> sentence id (answer_engine._NOTE_IDS takes these); WHY_OFF has no note
NOTE_IDS = {"ai_no_model": WHY_NO_MODEL, "ai_busy": WHY_BUSY, "ai_failed": WHY_FAILED, "ai_no_safe": WHY_NO_SAFE,
            "ai_without": WHY_WITHOUT, "ai_getting_ready": WHY_GETTING_READY}
KIND_OF = {message_id: kind for kind, message_id in NOTE_IDS.items()}
