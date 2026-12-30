"""Chats that stay after a restart: the store, the release record of each answer, and the chat page on the real parts.

"Restart" = new gate, engine, `Answers` and web app on the same files (test_app6_integrated._App), so nothing that was
only in memory is left."""
from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

from autorag import app_main
from autorag.engine import core_options
from autorag.engine import policy_gate as pg
from autorag.tests import test_app6_integrated as six
from autorag.tests.test_app6_integrated import (SRC, _AMOUNT_Q, _App, _HEADERS, _ask, _conversation, _last_answer, _numbers,
                                                _reopen, _sign_in)
from autorag.ui.server import HistoryError, PersistentHistory, Turn
from autorag.ui.server import _text as ui_text

_KEY = b"k" * 32


def _sql(path: Path, statement: str, values: tuple[Any, ...] = ()) -> list[Any]:
    with contextlib.closing(sqlite3.connect(path)) as connection, connection:
        return connection.execute(statement, values).fetchall()


class Store(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "auth.sqlite3"

    def store(self, most: Any = 30, days: Any = 365) -> PersistentHistory:
        return PersistentHistory(self.path, most, days, 10, _KEY)

    def test_a_new_instance_reads_the_turns_and_only_their_owner_does(self) -> None:
        first = self.store()
        ident = first.create("alice")
        first.append("alice", ident, Turn("question", {"text": "answer"}, "2026-12-29T12:00:00+00:00", retry_question="typed"))
        found = self.store().owned("alice", ident)
        self.assertEqual((found.turns[0].question, found.turns[0].created_at, found.turns[0].retry_question),
                         ("question", "2026-12-29T12:00:00+00:00", "typed"))
        self.assertTrue(found.turns[0].genuine)
        self.assertIsNone(self.store().owned("bob", ident))

    def test_a_changed_row_is_not_genuine_and_another_key_accepts_nothing(self) -> None:
        history = self.store()
        ident = history.create("alice")
        history.append("alice", ident, Turn("question", {"text": "answer"}, release={"person": "alice"}))
        other = PersistentHistory(self.path, 30, 365, 10, b"x" * 32).owned("alice", ident).turns[0]
        self.assertFalse(other.genuine)
        _sql(self.path, "UPDATE chat_turns SET answer = ?", (json.dumps({"text": "another number"}),))
        changed = history.owned("alice", ident).turns[0]
        self.assertFalse(changed.genuine)
        self.assertIsNone(changed.release)

    def test_the_limits_are_read_at_every_use(self) -> None:
        most = {"value": 10}
        history = self.store(lambda: most["value"])
        ident = history.create("alice")
        for question in ("first", "second"):
            history.append("alice", ident, Turn(question, {"text": question}))
        most["value"] = 1
        self.assertEqual([t.question for t in history.owned("alice", ident).turns], ["second"])
        self.assertEqual(history.take_removed("alice"), 1)

    def test_expired_history_is_removed_and_counted(self) -> None:
        history = self.store(10, 1)
        ident = history.create("alice")
        history.append("alice", ident, Turn("old", {"text": "old"}, (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()))
        self.assertEqual(history.listing("alice"), [])
        self.assertEqual(history.take_removed("alice"), 1)

    def test_a_damaged_row_breaks_neither_the_list_nor_the_others(self) -> None:
        history = self.store()
        good, bad = history.create("alice"), history.create("alice")
        history.append("alice", good, Turn("healthy", {"text": "ok"}))
        history.append("alice", bad, Turn("bad", {"text": "bad"}))
        _sql(self.path, "UPDATE chat_turns SET answer = 'not json' WHERE conversation_id = ?", (bad,))
        self.assertEqual(len(history.listing("alice")), 2)
        self.assertEqual(history.owned("alice", good).turns[0].question, "healthy")
        self.assertIsNone(history.owned("alice", bad))

    def test_the_list_reads_no_answer(self) -> None:
        history = self.store()
        for number in range(3):
            history.append("alice", history.create("alice"), Turn(f"q{number}", {"text": "a"}))
        with mock.patch.object(PersistentHistory, "_turn", side_effect=AssertionError("an answer was read")):
            self.assertEqual(sorted(title for _i, title, _b in history.listing("alice")), ["q0", "q1", "q2"])

    def test_every_connection_is_closed(self) -> None:
        opened: list[sqlite3.Connection] = []
        real = sqlite3.connect

        def connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
            opened.append(real(*args, **kwargs))
            return opened[-1]

        with mock.patch("autorag.ui.server.sqlite3.connect", side_effect=connect):
            history = self.store()
            history.append("alice", history.create("alice"), Turn("q", {"text": "a"}))
            history.listing("alice")
        self.assertTrue(opened)
        for connection in opened:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")

    def test_a_store_that_can_not_write_says_so(self) -> None:
        history = self.store()
        _sql(self.path, "DROP TABLE chat_turns")
        with self.assertRaises(HistoryError):
            history.append("alice", "x", Turn("q", {"text": "a"}))
        with self.assertRaises(HistoryError):
            history.listing("alice")

    def test_a_vote_sent_while_the_administrator_could_not_see_it_is_never_listed(self) -> None:
        history = self.store()
        ident = history.create("alice")
        for question in ("before", "after"):
            history.append("alice", ident, Turn(question, {"text": "a"}))
        self.assertTrue(history.rate("alice", ident, 1, "down", "old note", False))
        self.assertTrue(history.rate("alice", ident, 2, "up", "new note", True))
        self.assertEqual([row[:3] for row in history.feedback_rows()], [("after", "up", "new note")])
        self.assertFalse(history.rate("bob", ident, 1, "up", "x", True))

    def test_rename_and_delete_are_the_owners(self) -> None:
        history = self.store()
        ident = history.create("alice")
        history.append("alice", ident, Turn("first", {"text": "one"}))
        self.assertTrue(history.rename("alice", ident, "Named chat"))
        self.assertFalse(history.rename("bob", ident, "Other"))
        self.assertEqual(history.listing("alice")[0][1], "Named chat")
        self.assertFalse(history.delete("bob", ident))
        self.assertTrue(history.delete("alice", ident))


class AfterARestart(unittest.TestCase):
    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()
        self.app.confirm_review()
        self.start()
        _sign_in(self, self.client, "ann")
        first = _ask(self, self.client, _AMOUNT_Q)
        self.total = self.app.total("sale", "amount")
        self.assertIn(self.total, _numbers(_last_answer(first)), first)
        self.conversation = _conversation(first)
        self.gone = ui_text(self.app.svc, "UI-ANSWER-NO-LONGER-AVAILABLE")

    def start(self) -> None:
        _gate, _entry, self.answers = self.app.parts()
        self.client = self.app.web(self.answers)

    def restart(self, user: str = "ann") -> None:
        self.start()
        _sign_in(self, self.client, user)

    def open(self) -> str:
        return _reopen(self.client, self.conversation)

    def said(self, key: str, **values: Any) -> str:
        return ui_text(self.app.svc, key, **values)

    def post(self, path: str, **data: str) -> Any:
        return self.client.post(path, data={**data, "csrf_token": self.client.cookies["csrf"]}, headers=_HEADERS)

    def chats(self) -> str:
        return str(self.app.auth.db_path)

    def test_the_old_answer_is_shown_again_with_its_date(self) -> None:
        self.restart()
        page = self.open()
        self.assertIn(self.total, _numbers(_last_answer(page)), page)
        self.assertNotIn(self.gone, page)
        self.assertIn('class="answer-date"', _last_answer(page))

    def test_a_saved_greeting_has_no_line_under_it(self) -> None:
        conversation = _conversation(_ask(self, self.client, "Hello"))
        for again in (False, True):
            if again:
                self.restart()
            page = _reopen(self.client, conversation)
            self.assertIn("A greeting. It used no data.", page)
            self.assertNotIn(self.said("UI-CHAT-HIDDEN-GONE"), page)
            self.assertNotIn(self.gone, page)

    def test_it_stays_shown_after_a_second_restart(self) -> None:
        self.restart()
        self.open()
        self.restart()
        self.assertIn(self.total, _numbers(_last_answer(self.open())))

    def test_a_right_taken_away_hides_it_with_the_reason(self) -> None:
        self.app.auth.revoke_resource("analyst", [SRC])
        self.app.auth.grant_resource("analyst", [f"{SRC}/refund"])
        self.restart()
        page = self.open()
        self.assertNotIn(self.total, _numbers(_last_answer(page)), page)
        self.assertIn(self.gone, page)
        self.assertIn(self.said("UI-CHAT-HIDDEN-RIGHTS"), page)

    def test_a_row_rule_added_since_hides_it(self) -> None:
        rule = pg.RowRule("analyst", f"{SRC}/sale", pg.Effect.ALLOW, (pg.Condition("zone", ("West",)),))
        source = six.AuthPolicySource
        with mock.patch.object(six, "AuthPolicySource", lambda auth: source(auth, row_rules=(rule,))):
            self.restart()
        page = self.open()
        self.assertNotIn(self.total, _numbers(_last_answer(page)), page)
        self.assertIn(self.said("UI-CHAT-HIDDEN-RIGHTS"), page)

    def shown_after_restart(self) -> None:
        self.restart()
        page = self.open()
        self.assertIn(self.total, _numbers(_last_answer(page)), page)
        self.assertNotIn(self.gone, page)

    def hidden_for_rights_after_restart(self) -> None:
        self.restart()
        page = self.open()
        self.assertNotIn(self.total, _numbers(_last_answer(page)), page)
        self.assertIn(self.said("UI-CHAT-HIDDEN-RIGHTS"), page)

    def test_another_new_person_leaves_the_old_answer_shown(self) -> None:
        before = self.app.auth.acl_epoch()
        self.app.auth.create_user("bea", six._PASSWORD, roles=("clerk",), must_change=False)
        self.app.auth.grant_resource("clerk", [f"{SRC}/refund"])
        self.assertNotEqual(before, self.app.auth.acl_epoch())
        self.shown_after_restart()

    def test_it_stays_shown_without_a_restart_when_the_rights_version_moved(self) -> None:
        self.app.auth.grant_resource("clerk", [f"{SRC}/refund"])
        self.assertIn(self.total, _numbers(_last_answer(self.open())))

    def test_a_column_of_the_used_table_closed_to_the_person_hides_it(self) -> None:
        self.app.auth.grant_resource("analyst", [f"{SRC}/sale/amount"], deny_rule=True)
        self.hidden_for_rights_after_restart()

    def test_any_narrower_right_on_the_used_table_hides_it(self) -> None:
        # the table itself stays allowed: only the comparison of what was and is allowed sees this
        self.app.auth.grant_resource("analyst", [f"{SRC}/sale/zone"], deny_rule=True)
        self.hidden_for_rights_after_restart()

    def test_a_column_of_another_table_closed_leaves_it_shown(self) -> None:
        self.app.auth.grant_resource("analyst", [f"{SRC}/refund/amount"], deny_rule=True)
        self.shown_after_restart()

    def test_a_column_opened_to_the_person_leaves_it_shown(self) -> None:
        self.app.auth.grant_resource("analyst", [f"{SRC}/sale/zone"], deny_rule=True)
        first = _ask(self, self.client, _AMOUNT_Q)
        self.assertIn(self.total, _numbers(_last_answer(first)), first)
        self.conversation = _conversation(first)
        self.app.auth.revoke_resource("analyst", [f"{SRC}/sale/zone"])
        self.shown_after_restart()

    def test_a_move_to_another_group_with_the_same_rights_leaves_it_shown(self) -> None:
        self.app.auth.ensure_role("controller")
        self.app.auth.grant_resource("controller", [SRC])
        _sql(Path(self.chats()), "UPDATE user_roles SET role_name = 'controller' WHERE principal_id = 'ann'")
        self.app.auth.grant_resource("clerk", [f"{SRC}/refund"])  # the rights version moves as with any real change
        self.shown_after_restart()

    def test_a_row_rule_of_the_person_changed_hides_it_after_the_version_moved(self) -> None:
        self.app.auth.create_user("bea", six._PASSWORD, roles=("clerk",), must_change=False)
        rule = pg.RowRule("analyst", f"{SRC}/sale", pg.Effect.DENY, (pg.Condition("zone", ("West",)),))
        source = six.AuthPolicySource
        with mock.patch.object(six, "AuthPolicySource", lambda auth: source(auth, row_rules=(rule,))):
            self.hidden_for_rights_after_restart()

    def test_a_record_without_what_was_allowed_is_hidden_once_the_version_moved(self) -> None:
        real = app_main.Answers.export_release

        def damaged(answers: Any, principal: str, release: str) -> Any:
            data = real(answers, principal, release)
            data.pop("reach")
            return data

        with mock.patch.object(app_main.Answers, "export_release", damaged):
            first = _ask(self, self.client, _AMOUNT_Q)
        self.conversation = _conversation(first)
        self.shown_after_restart()  # nothing moved: nothing to compare
        self.app.auth.grant_resource("clerk", [f"{SRC}/refund"])
        self.hidden_for_rights_after_restart()

    def test_a_changed_stored_answer_is_not_shown(self) -> None:
        ident, answer = _sql(Path(self.chats()), "SELECT conversation_id, answer FROM chat_turns")[0]
        changed = json.loads(answer)
        changed["text"] = changed["text"].replace(f"{self.total}", "999999").replace(f"{self.total:,}", "999999") + " 999999"
        _sql(Path(self.chats()), "UPDATE chat_turns SET answer = ? WHERE conversation_id = ?", (json.dumps(changed), ident))
        self.restart()
        page = self.open()
        self.assertNotIn("999999", page)
        self.assertIn(self.said("UI-CHAT-HIDDEN-RECORD"), page)

    def test_a_record_taken_from_another_answer_does_not_vouch(self) -> None:
        _sql(Path(self.chats()), "UPDATE chat_turns SET release = 'null'")
        self.restart()
        self.assertNotIn(self.total, _numbers(_last_answer(self.open())))

    def test_the_number_of_saved_answers_the_admin_set_is_used(self) -> None:
        _ask(self, self.client, "What is total refund?", self.conversation)
        core_options.write(core_options.options_file(self.app.svc.settings_file()), {"chat_history.max_turns": 1})
        page = self.open()
        self.assertEqual(page.count("<article>"), 1, page)
        self.assertIn(self.said("UI-CHAT-REMOVED", count=1), page)

    def test_the_note_field_holds_the_note_and_only_after_a_thumb(self) -> None:
        self.assertNotIn('class="answer-feedback"', self.open())
        self.assertEqual(self.post("/feedback", conversation_id=self.conversation, ordinal="1", vote="up").status_code, 303)
        self.post("/feedback", conversation_id=self.conversation, ordinal="1", vote="up", note="Just right")
        self.restart()
        page = self.open()
        self.assertIn('<input name="note" value="Just right">', page)
        self.assertNotIn('<input name="note" value="up">', page)

    def test_a_contact_in_the_question_is_filtered_for_the_administrator(self) -> None:
        self.assertNotIn("jane.doe@example.org", self.answers.private_text("Total for jane.doe@example.org"))

    def test_an_answer_that_can_not_be_saved_is_shown_and_said(self) -> None:
        _sql(Path(self.chats()), "CREATE TRIGGER full BEFORE INSERT ON chat_turns BEGIN SELECT RAISE(ABORT, 'full'); END")
        page = _ask(self, self.client, _AMOUNT_Q, self.conversation)
        self.assertIn(self.said("UI-CHAT-NOT-SAVED"), page)
        self.assertIn(self.total, _numbers(_last_answer(page)))

    def test_each_chat_has_a_menu_that_needs_no_script(self) -> None:
        page = self.open()
        menu = re.search(r'<details class="chat-menu">.*?</details></div></details>', page, flags=re.S)
        self.assertIsNotNone(menu, page)
        self.assertIn('action="/chat/rename"', menu.group(0))
        self.assertRegex(menu.group(0), r'<details><summary>[^<]+</summary><form method="post" action="/chat/delete">')
        self.assertEqual(self.post("/chat/delete", conversation_id=self.conversation).status_code, 303)
        self.assertNotIn(self.conversation, self.open())

    def test_try_again_and_the_thumbs_are_icons(self) -> None:
        actions = self.open().split('<div class="answer-actions">', 1)[1]
        for label in ("UI-TRY-AGAIN", "UI-FEEDBACK-UP", "UI-FEEDBACK-DOWN"):
            self.assertRegex(actions, rf'aria-label="{self.said(label)}"[^>]*><svg')

    def test_another_person_can_not_open_it_by_its_address(self) -> None:
        self.restart("cid")
        page = self.open()
        self.assertNotIn(_AMOUNT_Q, page)
        self.assertNotIn(self.total, _numbers(_last_answer(page)))

    def test_a_blocked_person_reaches_nothing(self) -> None:
        self.app.auth.disable_user("ann")
        self.assertIn(self.client.get(f"/chat?conversation_id={self.conversation}", headers=_HEADERS).status_code, (303, 401, 403))

    def test_a_deleted_persons_chats_go_and_a_new_person_of_the_name_sees_nothing(self) -> None:
        self.app.auth.delete_user("ann")
        self.assertEqual(_sql(Path(self.chats()), "SELECT COUNT(*) FROM chat_turns")[0][0], 0)
        self.app.auth.create_user("ann", six._PASSWORD, roles=("analyst",), must_change=False)
        self.restart()
        page = self.client.get("/chat", headers=_HEADERS).text
        self.assertNotIn(_AMOUNT_Q, page)
        self.assertNotIn(self.conversation, page)


if __name__ == "__main__":
    unittest.main()
