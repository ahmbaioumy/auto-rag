"""The admin's one SQL Server switch (run-sqlswitch): off = refused, on = works, off again = refused, and the conditions that
stay when it is on. No SQL Server is needed: the two calls that reach a server are replaced."""
from __future__ import annotations

import contextlib
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from autorag.engine import app_sources as src
from autorag.engine import sql_connector as sc
from autorag.engine.config import ConfigError, ConfigService, get_message
from autorag.engine.egress_guard import EgressGuard

_SWITCH = "sources.sql_server_enabled"
_PAIRED = "sources.python_tds_enabled"
_LOCKED = "MSG-REP-CLI-locked"
_ROUTE = "/admin/model/sql-server"


class _Cursor:
    def __init__(self, permissions: list[tuple[str, int]]) -> None:
        self.permissions, self.rows = permissions, []

    def execute(self, sql: str, *_args: object) -> None:
        if sql == sc.HAS_PERMS_BY_NAME_SQL:
            self.rows = self.permissions
        elif sql == sc.ENCRYPT_OPTION_SQL:
            self.rows = [("TRUE",)]
        else:
            self.rows = []

    def fetchall(self) -> list[tuple]:
        return list(self.rows)

    def close(self) -> None:
        pass


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.svc = ConfigService(user_config_path=self.folder / "settings.yaml")

    def switch(self, on: bool) -> None:
        self.svc.save(src.sql_switch_updates(self.svc, on))

    def connector(self, host: str = "127.0.0.1") -> sc.ReadOnlySqlConnector:
        return sc.ReadOnlySqlConnector.for_sql_server(
            host=host, database="d", username="reader", password="pw", allowed_tables=["dbo.t"], port=1433,
            tls_cafile="ca.pem", expected_hostname="localhost", config_service=self.svc,
            egress_guard=EgressGuard.from_config(self.svc.load(), config_service=self.svc))

    @contextlib.contextmanager
    def server(self):
        probe = sc._ProbeResult(ok=True, read_only_enforced=True, principal_checked=True)  # noqa: SLF001
        with patch.object(sc.TdsReadOnlyExecutor, "_probe", return_value=probe), \
                patch.object(sc.TdsReadOnlyExecutor, "_execute", return_value=[{"n": 1}]) as execute:
            yield execute


class SwitchTests(_Base):
    def test_off_refused_on_works_off_again_refused(self) -> None:
        self.assertFalse(self.svc.load().get(_SWITCH))
        with self.assertRaises(sc.ConnectorSecurityError):
            self.connector()
        self.switch(True)
        cfg = self.svc.load()
        self.assertEqual((cfg.get(_SWITCH), cfg.get(_PAIRED), cfg.get("sources.sql_driver")), (True, True, "python-tds"))
        with self.server() as execute:
            connector = self.connector()
            self.assertTrue(connector.test_connection().ok)
            self.assertEqual(connector.execute_query("SELECT n FROM dbo.t"), [{"n": 1}])
            self.switch(False)
            cfg = self.svc.load()
            self.assertEqual((cfg.get(_SWITCH), cfg.get(_PAIRED), cfg.get("sources.sql_driver")), (False, False, "pymssql"))
            with self.assertRaises(sc.ConnectorSecurityError):
                connector.execute_query("SELECT n FROM dbo.t")  # made while on, refused once off
            self.assertFalse(connector.test_connection().ok)
            self.assertEqual(execute.call_count, 1)
            with self.assertRaises(sc.ConnectorSecurityError):
                self.connector()

    def test_switched_off_while_a_statement_runs_no_row_is_handed_on(self) -> None:
        self.switch(True)
        with self.server() as execute:
            connector = self.connector()
            connector.test_connection()

            def run(*_args: object, **_kwargs: object) -> list[dict]:
                self.switch(False)
                return [{"n": 1}]

            execute.side_effect = run
            with self.assertRaises(sc.ConnectorSecurityError):
                connector.execute_query("SELECT n FROM dbo.t")

    def test_the_company_network_proof_stays_locked(self) -> None:
        with self.assertRaises(ConfigError):
            self.svc.save({"sources": {"owner_sql_02_required": False}})


class ConditionsWithTheSwitchOnTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.switch(True)

    def test_only_a_server_on_this_computer(self) -> None:
        entry = {"id": "far", "dialect": "sql_server", "server": "10.1.2.3", "database": "d", "username": "reader"}
        with self.assertRaises(ConfigError):
            self.svc.save({"sources": {"sql_connections": [entry]}})
        with self.assertRaises(sc.ConnectorSecurityError):
            self.connector("10.1.2.3")
        with self.assertRaises(src.SourceRefused) as caught:
            src.knowledge_source(self.svc.load(), self.svc, audit=None, egress=None, entry=entry)  # type: ignore[arg-type]
        self.assertEqual(caught.exception.message_id, "MSG-REP-CLI-not-local")

    def test_a_local_looking_name_that_leads_elsewhere_is_never_opened(self) -> None:
        connector = self.connector("db.localhost")
        with patch.object(connector._egress_guard, "resolve_host_ipv4", return_value="192.168.7.9"), \
                patch.object(sc, "LoopbackForwarder") as forwarder, patch.object(sc, "connect_tds_tls") as connect:
            self.assertFalse(connector.test_connection().ok)
        forwarder.assert_not_called()
        connect.assert_not_called()

    def test_an_account_that_can_write_is_refused(self) -> None:
        for extra, expected in (([], True), ([("INSERT", 1)], False)):
            conn = Mock()
            conn.cursor.return_value = _Cursor([("SELECT", 1), *extra])
            connector = self.connector()
            with patch.object(sc.TdsReadOnlyExecutor, "_open_connection",
                              lambda _self, _timeout, conn=conn: contextlib.nullcontext(conn)), \
                    patch.object(sc, "get_tds_tls_protocol_version", return_value="TLSv1.2"):
                self.assertEqual(connector.test_connection().ok, expected)

    def test_the_admin_is_told_that_the_account_may_change_data(self) -> None:
        conn = Mock()
        conn.cursor.return_value = _Cursor([("SELECT", 1), ("UPDATE", 1)])
        connector = self.connector()
        with patch.object(sc.TdsReadOnlyExecutor, "_open_connection",
                          lambda _self, _timeout: contextlib.nullcontext(conn)), \
                patch.object(sc, "get_tds_tls_protocol_version", return_value="TLSv1.2"):
            self.assertEqual(connector.test_connection().error_code, "WRITE_PERMISSION")

    def test_the_connection_is_opened_with_tls_and_the_certificate_to_check(self) -> None:
        connector = self.connector()
        with patch.object(sc, "LoopbackForwarder", MagicMock()), patch.object(sc, "connect_tds_tls") as connect:
            connector.test_connection()
        self.assertEqual((connect.call_args.kwargs["cafile"], connect.call_args.kwargs["server_hostname"]),
                         ("ca.pem", "localhost"))

    def test_no_password_in_the_settings(self) -> None:
        unshown = secrets.token_hex()
        entry = {"id": "s", "dialect": "sql_server", "server": "127.0.0.1", "database": "d", "username": "reader"}
        entry["password"] = unshown
        with self.assertRaises(ConfigError):
            self.svc.save({"sources": {"sql_connections": [entry]}})
        self.assertNotIn(unshown, (self.folder / "settings.yaml").read_text(encoding="utf-8"))

    def test_every_statement_goes_through_the_guard(self) -> None:
        with self.server() as execute:
            connector = self.connector()
            connector.test_connection()
            for statement in ("DELETE FROM dbo.t", "SELECT n FROM dbo.other"):
                with self.assertRaises(Exception):
                    connector.execute_query(statement)
            execute.assert_not_called()


class AnswerTests(_Base):
    def test_no_answer_from_sql_server_while_off(self) -> None:
        from autorag.app_main import Answers
        from autorag.engine import answer_engine as ae

        self.switch(True)
        engine = Mock(spec=["answer", "_connector"])
        engine._connector = self.connector()
        engine.answer.return_value = ae.Answer("answer", text="42")
        answers = Answers(engine, None, max_records=5)
        self.assertEqual(answers.ask("ann", "c", "q").text, "42")

        def while_switching_off(*_args: object) -> ae.Answer:
            self.switch(False)
            return ae.Answer("answer", text="42")

        engine.answer.side_effect = while_switching_off
        during = answers.ask("ann", "c", "q")
        engine.answer.reset_mock()
        after = answers.ask("ann", "c", "q")
        for out in (during, after):
            self.assertEqual((out.kind, out.message_id, out.text), ("refused", _LOCKED, ""))
        engine.answer.assert_not_called()
        self.assertTrue(get_message(_LOCKED))


class BuildTests(_Base):
    def controller(self, **kwargs: object):
        from autorag.ui.sources_pages import SourcesController

        self.switch(True)
        self.svc.save({"sources": {"sql_connections": [
            {"id": "s", "dialect": "sql_server", "server": "127.0.0.1", "database": "d", "username": "reader"}]}})
        store = MagicMock()
        store.root = self.folder / "store"
        store.active_generation.return_value = 1
        controller = SourcesController(self.svc, store=store, egress=Mock(), data_root=self.folder, **kwargs)
        return controller

    def test_switched_off_during_a_build_nothing_new_is_kept(self) -> None:
        published = Mock()
        controller = self.controller(on_published=published)
        controller.list_tables = Mock(return_value=[])

        def build(*_args: object, **_kwargs: object) -> Mock:
            self.switch(False)
            return Mock()

        with patch.object(sc.ReadOnlySqlConnector, "fetch_vault_secret", return_value="pw"), \
                patch("autorag.ui.sources_pages.kb.build_knowledge", side_effect=build):
            controller._run_build_locked()
        self.assertEqual((controller.state()["state"], controller.state()["reason"]), ("failed", _LOCKED))
        published.assert_not_called()

    def test_off_no_build_and_no_table_list(self) -> None:
        controller = self.controller()
        self.switch(False)
        with patch("autorag.ui.sources_pages.kb.build_knowledge") as build:
            controller._run_build_locked()
        build.assert_not_called()
        self.assertEqual(controller.state()["reason"], _LOCKED)
        with self.assertRaises(Exception) as caught:
            controller.list_tables("s")
        self.assertEqual(getattr(caught.exception, "message_id", ""), _LOCKED)

    def test_the_table_list_says_that_sql_server_is_off(self) -> None:
        from autorag.ui.sources_view import build_page

        html = build_page([{"id": "s", "dialect": "sql_server"}], [], (), {"table_error": _LOCKED}, lambda key, **values: key)
        self.assertIn(_LOCKED, html)
        self.assertNotIn("UI-SOURCE-TABLES-FAILED", html)

    def test_on_again_brings_the_read_data_back_and_off_stops_a_build(self) -> None:
        published = Mock()
        controller = self.controller(on_published=published)
        with patch.object(sc.ReadOnlySqlConnector, "fetch_vault_secret", return_value="pw"), \
                patch("autorag.engine.layer_publish.served_record", return_value=None):  # no published layer
            controller.server_switch_changed(True)
        published.assert_called_once()
        controller._state["state"] = "running"
        controller.server_switch_changed(False)
        self.assertTrue(controller._stop.is_set())


class SettingsRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        from autorag.tests.test_app8_admin_users import AdminWorld
        from autorag.ui.server import create_app
        from autorag.ui.sources_pages import SourcesController

        self.world = AdminWorld(self, confirmed=False)
        app_world = self.world.app
        _gate, _entry, answers = app_world.parts()
        app = create_app(app_world.svc, app_world.auth, app_world.auth.codec, answers, admin=self.world.knowledge,
                         sources=SourcesController(app_world.svc, store=app_world.store))
        app.state.bound_port = 8000
        self.world.web = app

    def value(self) -> bool:
        return self.world.app.svc.load().get(_SWITCH)

    def test_only_an_admin_switches_and_it_is_audited(self) -> None:
        from autorag.tests.test_app8_admin_users import _EVIL, _HOST, _POST

        form = {"sql_server_enabled": "on"}
        anonymous = self.world.client()
        self.assertEqual(anonymous.get("/admin/model", headers=_HOST).headers.get("location"), "/login")
        user = self.world.signed_in("ann")
        self.assertEqual(user.get("/admin/model", headers=_HOST).status_code, 403)
        self.assertEqual(self.world.post(user, _ROUTE, dict(form), _POST).status_code, 403)
        admin = self.world.signed_in("ada")
        self.assertEqual(self.world.post(admin, _ROUTE, dict(form), _EVIL).status_code, 403)
        self.assertFalse(self.value())
        page = admin.get("/admin/core-settings", headers=_HOST).text  # the settings page holds the switch
        self.assertIn("Allow SQL Server connections", page)
        self.assertNotIn(_PAIRED, page)
        # step 2: SQL Server chosen while off shows one button, and only the question behind it can switch on
        chosen = admin.get("/admin/sources?kind=sql_server", headers=_HOST).text
        self.assertIn("Allow SQL Server on this PC", chosen)
        self.assertNotIn(_ROUTE, chosen)
        self.assertNotIn('id="sql-source-form"', chosen)
        asked = admin.get("/admin/sources?kind=sql_server&allow=1", headers=_HOST).text
        self.assertIn(_ROUTE, asked)
        self.assertEqual(user.get("/admin/sources?kind=sql_server&allow=1", headers=_HOST).status_code, 403)
        said = self.world.post(admin, _ROUTE, {"sql_server_enabled": "on", "back": "sources"}, _POST)
        self.assertEqual(said.headers.get("location"), "/admin/sources?kind=sql_server#connect")
        self.assertIn('id="sql-source-form"', admin.get("/admin/sources?kind=sql_server", headers=_HOST).text)
        self.assertEqual(self.world.post(admin, _ROUTE, dict(form), _POST).status_code, 303)
        self.assertTrue(self.value())
        self.assertIn("{}=on".format(_SWITCH), str(self.world.audit()))
        self.assertEqual(self.world.post(admin, _ROUTE, {"sql_server_enabled": "off"}, _POST).status_code, 303)
        self.assertFalse(self.value())
        self.assertIn("{}=off".format(_SWITCH), str(self.world.audit()))


class CutGroupTests(unittest.TestCase):
    """A list of groups cut at the row limit is the same on a server as from a file: ordered by its groups."""

    def test_groups_are_ordered_on_a_server_only(self) -> None:
        import sqlglot
        from autorag.engine import sql_guard
        for dialect, ordered in (("tsql", True), ("sqlite", False)):
            query = sqlglot.parse_one("SELECT a, COUNT(*) FROM t GROUP BY a", dialect=dialect)
            self.assertEqual("ORDER BY" in sql_guard._apply_row_cap(query, 100, dialect).sql(dialect), ordered)


class SlowStatementTests(unittest.TestCase):
    """A statement that fails after its time limit is said to be slow; one that fails at once is not."""

    def test_the_clock_decides(self) -> None:
        import time
        from autorag.engine import sql_connector as sc
        executor = Mock()
        executor._egress_guard.is_healthy.return_value = True
        executor._config_service.get_message.return_value = "slow"

        def fail(after: float):
            def statement(_deadline: float, sent: list) -> list:
                sent.append(True)
                time.sleep(after)
                raise TimeoutError("recv")
            return statement

        with self.assertRaises(sc.QueryTooSlow):
            sc._on_the_clock(executor, 0.05, fail(0.1))
        with self.assertRaises(TimeoutError) as caught:
            sc._on_the_clock(executor, 30, fail(0))
        self.assertNotIsInstance(caught.exception, sc.QueryTooSlow)


class SchemaNameTests(unittest.TestCase):
    """SQL Server names a table with its schema; the table of a table is still itself."""

    def test_the_table_of_a_table_and_of_a_column(self) -> None:
        from autorag.engine import plan_list
        entries = [{"id": "dbo.orders", "table": "dbo.orders"}]
        self.assertEqual(plan_list.table_of(entries, "dbo.orders"), "dbo.orders")
        self.assertEqual(plan_list.table_of(entries, "dbo.orders.ship_country"), "dbo.orders")


class _ObjectRights(_Cursor):
    """A login with no right on the database as a whole, but with one on a schema or a table."""
    def __init__(self, given: str) -> None:
        super().__init__([("SELECT", 1)])
        self.given = given

    def execute(self, sql: str, *_args: object) -> None:
        if sql == sc.OBJECT_PERMS_SQL:
            self.rows = [(self.given, 1)]
        else:
            super().execute(sql)


class RightsBelowTheDatabaseTests(_Base):
    def test_a_right_on_a_schema_or_table_is_refused_like_one_on_the_database(self) -> None:
        self.switch(True)
        for given in ("INSERT", "UPDATE", "DELETE", "ALTER", "EXECUTE"):
            connector = self.connector()
            conn = MagicMock()
            conn.cursor.return_value = _ObjectRights(given)
            with self.assertRaises(sc.ConnectorSecurityError) as caught:
                connector._executor._verify_connection(conn)  # noqa: SLF001
            self.assertEqual(getattr(caught.exception, "error_code", ""), "WRITE_PERMISSION")


class PasswordNotHeldTests(_Base):
    def test_the_connector_holds_the_way_to_the_password_not_the_password(self) -> None:
        self.switch(True)
        word = secrets.token_hex(12)
        reads: list[int] = []

        def vault(*_args: object) -> str:
            reads.append(1)
            return word

        entry = {"id": "s", "dialect": "tsql", "server": "127.0.0.1", "database": "d", "username": "reader",
                 "port": 1433, "tls_cafile": "ca.pem", "expected_hostname": "localhost"}
        egress = EgressGuard.from_config(self.svc.load(), config_service=self.svc)
        with patch("keyring.get_password", side_effect=vault):
            source = src.knowledge_source(self.svc.load(), self.svc, audit=MagicMock(), egress=egress, entry=entry)
            connector = source.connect(["dbo.t"])
            self.assertNotIn(word, repr(vars(connector._executor)))  # noqa: SLF001
            self.assertNotIn(word, [cell.cell_contents for cell in source.connect.__closure__ or ()
                                    if isinstance(cell.cell_contents, str)])
            self.assertEqual(connector._executor._password(), word)  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
