"""Durable chat history, history controls, and optional local answer feedback."""
from __future__ import annotations

import tempfile
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from autorag.ui.server import Conversation, PersistentHistory, Turn


class PersistentHistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "auth.sqlite3"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_conversations_and_turn_dates_survive_a_new_store_instance(self) -> None:
        first = PersistentHistory(self.path, 30, 365, 10)
        ident = first.create("alice")
        first.append("alice", ident, Turn("question", {"text": "answer"}, "2026-12-29T12:00:00+00:00", retry_question="original input"))
        reopened = PersistentHistory(self.path, 30, 365, 10)
        conversation = reopened.owned("alice", ident)
        self.assertEqual(conversation.turns[0].question, "question")
        self.assertEqual(conversation.turns[0].created_at, "2026-12-29T12:00:00+00:00")
        self.assertEqual(conversation.turns[0].retry_question, "original input")
        self.assertIsNone(reopened.owned("bob", ident))

    def test_rename_delete_and_retention_are_owner_scoped(self) -> None:
        history = PersistentHistory(self.path, 1, 365, 10)
        ident = history.create("alice")
        history.append("alice", ident, Turn("first", {"text": "one"}))
        self.assertTrue(history.rename("alice", ident, "Named chat"))
        self.assertFalse(history.rename("bob", ident, "Other"))
        self.assertEqual(history.for_principal("alice")[0][1].title, "Named chat")
        history.append("alice", ident, Turn("second", {"text": "two"}))
        self.assertEqual([turn.question for turn in history.owned("alice", ident).turns], ["second"])
        self.assertFalse(history.delete("bob", ident))
        self.assertTrue(history.delete("alice", ident))

    def test_feedback_is_local_to_its_turn_and_exposes_only_question_vote_and_note(self) -> None:
        history = PersistentHistory(self.path, 10, 365, 10)
        ident = history.create("alice")
        history.append("alice", ident, Turn("question", {"text": "private answer"}))
        self.assertTrue(history.rate("alice", ident, 1, "down", "Please explain more"))
        self.assertEqual(history.feedback_rows(), [("question", "down", "Please explain more", history.owned("alice", ident).turns[0].created_at)])
        self.assertFalse(history.rate("bob", ident, 1, "up", "other"))

    def test_expired_history_is_pruned_and_reported(self) -> None:
        history = PersistentHistory(self.path, 10, 1, 10)
        ident = history.create("alice")
        old = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        history.append("alice", ident, Turn("old question", {"text": "old answer"}, old))
        self.assertEqual(history.for_principal("alice"), [])
        self.assertEqual(history.take_removed("alice"), 1)

    def test_damaged_conversation_does_not_hide_healthy_conversations(self) -> None:
        history = PersistentHistory(self.path, 30, 365, 10)
        good = history.create("alice")
        bad = history.create("alice")
        history.append("alice", good, Turn("healthy", {"text": "ok"}))
        history.append("alice", bad, Turn("bad", {"text": "bad"}))
        with sqlite3.connect(self.path) as connection:
            connection.execute("UPDATE chat_turns SET answer = ? WHERE conversation_id = ?", ("not json", bad))
        found = history.for_principal("alice")
        self.assertEqual([turn.question for _, conv in found for turn in conv.turns], ["healthy"])


if __name__ == "__main__":
    unittest.main()
