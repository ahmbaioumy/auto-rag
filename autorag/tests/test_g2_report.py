"""WO-G2-DISC S4: owner report (HTML + JSON), versioned storage, audit events and the discovery CLI."""

from __future__ import annotations

import hashlib
import io
import json
import re
import sqlite3
import tempfile
import types
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

from autorag.engine import discovery, discovery_cli as cli, discovery_report as rep
from autorag.engine import join_evidence as je
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigError, EngineConfig
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.tests.fixtures.g2_discovery import build_g2_sqlite
from autorag.tests.test_g2_discovery import _SVC, _attached_connector, _cfg, _key, _key_cfg, _mini_world, _inserts

_ENGINE = Path(__file__).resolve().parents[1] / "engine"
_VARIANTS = ("base", "renamed")
_LABELS = (je.VERIFIED, je.INFERRED, je.CORROBORATION, je.AMBIGUOUS, je.REJECTED)
_MIN_SECRET_LEN = 6  # one- or two-digit ids are not secrets and appear in any page
_SECTION_IDS = ("summary", "tables", "relationships", "questions", "blind-spots", "glossary")


def _no_mask(cfg: EngineConfig) -> EngineConfig:
    return cfg.model_copy(update={"privacy": cfg.privacy.model_copy(update={"mask_customer_data": False})})


def _run(g2: Any, cfg: EngineConfig, out_dir: Path, store: AuditStore | None = None) -> rep.ReportFiles:
    catalog = _attached_connector(g2, [], cfg, store)
    return rep.discover_and_report(
        catalog,
        data_connector_factory=lambda allowed: _attached_connector(g2, list(allowed), cfg, store),
        output_dir=out_dir,
        config_service=_SVC,
        config=cfg,
        audit_store=store,
    )


def _sensitive_values(g2: Any, key: dict[str, Any]) -> set[str]:
    """Every value of every sensitive column and of the users / excluded tables, read straight from the fixture files."""
    out: set[str] = set()
    wanted: dict[str, set[str] | None] = {}
    for s in key["sensitive_set"]:
        wanted.setdefault(s["table"], set()).add(s["column"])
    for table in (key["users_table"], *key["excluded_tables"]):
        wanted[table] = None
    for path in (g2.main_path, g2.ext_path):
        with closing(sqlite3.connect(path)) as conn:
            have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table, cols in wanted.items():
                if table not in have:
                    continue
                names = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
                for col in names:
                    if cols is not None and col not in cols:
                        continue
                    for (v,) in conn.execute(f'SELECT "{col}" FROM "{table}"'):
                        if v is not None and len(str(v).strip()) >= _MIN_SECRET_LEN:
                            out.add(str(v))
    return out


def _audit_dump(db: Path) -> str:
    with closing(sqlite3.connect(db)) as conn:
        return json.dumps(conn.execute("SELECT * FROM audit_events").fetchall(), ensure_ascii=False)


def _whole(name: str) -> re.Pattern[str]:
    return re.compile(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])")


class _World(unittest.TestCase):
    """One fixture run per test class variant (kept small: the scan is the slow part)."""

    variant = "base"
    mask = True

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name)
        cls.key = _key(cls.variant)
        cls.g2 = build_g2_sqlite(root / "g2.db", cls.variant)
        cfg = _key_cfg(cls.key)
        cls.cfg = cfg if cls.mask else _no_mask(cfg)
        cls.audit_db = root / "audit.sqlite"
        cls.out = root / "out"
        cls.files = _run(cls.g2, cls.cfg, cls.out, AuditStore(cls.audit_db))
        cls.html = cls.files.html_path.read_text(encoding="utf-8")
        cls.json_text = cls.files.json_path.read_text(encoding="utf-8")
        cls.doc = json.loads(cls.json_text)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()


class _ShapeChecks:
    def test_self_contained_no_script_no_external_reference(self) -> None:
        low = self.html.lower()
        self.assertNotIn("<script", low)
        self.assertNotIn("http", low)
        self.assertNotIn("<link", low)
        self.assertNotIn("<img", low)
        self.assertNotIn("<iframe", low)
        self.assertNotIn("@import", low)
        self.assertNotIn("url(", low)
        for attr, value in re.findall(r'\b(src|href|action)\s*=\s*"([^"]*)"', self.html, flags=re.IGNORECASE):
            self.assertTrue(value.startswith("#"), f"{attr} must stay inside the page, got {value!r}")
        self.assertEqual(len(re.findall(r"<style>", self.html)), 1)

    def test_every_section_and_the_glossary_are_present(self) -> None:
        for sid in _SECTION_IDS:
            self.assertIn(f'id="{sid}"', self.html, sid)
        for term in yaml.safe_load((_ENGINE.parent / "config" / "g1_config.yaml").read_text(encoding="utf-8"))["discovery_report"]["glossary_terms"]:
            self.assertIn(_SVC.get_message(f"MSG-REP-GLT-{term}"), self.html)
            self.assertIn(_SVC.get_message(f"MSG-REP-GLD-{term}"), self.html)
        for label in _LABELS:
            self.assertIn(_SVC.get_message(f"MSG-REP-LABEL-{label}"), self.html)
        self.assertIn(_SVC.get_message("MSG-REP-GLD-person_names"), self.html)

    def test_page_text_comes_from_strings_file(self) -> None:
        self.assertIn(_SVC.get_message("MSG-REP-TITLE", version=self.files.version), self.html)
        self.assertIn(_SVC.get_message("MSG-REP-INTRO"), self.html)

    def test_tables_views_and_hidden_columns_are_described(self) -> None:
        shown = {t.name for t in discovery.Snapshot.model_validate(self.doc["structure"]).tables}
        for name in shown:
            self.assertIn(f">{name}<", self.html, name)
        self.assertIn(_SVC.get_message("MSG-REP-HIDDEN-sensitive"), self.html)
        self.assertIn(_SVC.get_message("MSG-REP-KEY-primary"), self.html)
        for v in self.key["views"]:
            self.assertIn(v["name"], self.html)

    def test_relationships_labelled_and_questions_listed(self) -> None:
        edges = [je.JoinEdge.model_validate(e) for e in self.doc["relationships"]["edges"]]
        self.assertGreater(len(edges), 0)
        for label in _LABELS:
            want = sum(1 for e in edges if e.trust_level == label)
            self.assertEqual(len(re.findall(rf'class="rel rel-{label}"', self.html)), want, label)
            q_want = 0 if label == je.VERIFIED else want
            self.assertEqual(len(re.findall(rf'class="q q-{label}"', self.html)), q_want, label)
        self.assertIn(_SVC.get_message("MSG-REP-LABEL-ambiguous"), self.html)

    def test_not_a_match_items_sit_in_a_closed_fold_out_and_are_still_listed(self) -> None:
        edges = [je.JoinEdge.model_validate(e) for e in self.doc["relationships"]["edges"]]
        n = sum(1 for e in edges if e.trust_level == je.REJECTED)
        self.assertGreater(n, 0)
        title = _SVC.get_message("MSG-REP-FOLD", label=_SVC.get_message(f"MSG-REP-LABEL-{je.REJECTED}"), n=n)
        self.assertEqual(self.html.count(f"<summary>{rep.html_text(title)}</summary>"), 2)  # relationships + questions
        self.assertNotIn("<details open", self.html)

    def test_every_blind_spot_is_listed(self) -> None:
        spots = self.doc["structure"]["blind_spots"] + self.doc["relationships"]["blind_spots"]
        listed = [s for s in spots if s["reason_id"] != "relationship_label_items"]
        self.assertGreater(len(listed), 0)
        for s in listed:
            self.assertIn(rep.html_text(s["message"]), self.html)
        reasons = {s["reason_id"] for s in spots}
        self.assertIn("standing_visibility_limit", reasons)
        self.assertEqual(len(re.findall(r'class="bs ', self.html)), len(listed))

    def test_summary_counts_match_the_snapshot(self) -> None:
        snap = discovery.Snapshot.model_validate(self.doc["structure"])
        self.assertIn(_SVC.get_message("MSG-REP-SUM-tables", n=len(snap.tables)), self.html)
        self.assertIn(_SVC.get_message("MSG-REP-SUM-views", n=len(snap.views)), self.html)

    def test_every_message_id_used_by_the_report_resolves(self) -> None:
        strings = yaml.safe_load(_SVC.strings_path.read_text(encoding="utf-8"))["messages"]
        cfg = yaml.safe_load((_ENGINE.parent / "config" / "g1_config.yaml").read_text(encoding="utf-8"))["discovery_report"]
        used: set[str] = set()
        for name in ("discovery_report.py", "discovery_cli.py"):
            used |= set(re.findall(r'"(MSG-REP-[A-Za-z0-9_-]+)"', (_ENGINE / name).read_text(encoding="utf-8")))
        used |= {f"MSG-REP-SEC-{s}" for s in cfg["sections"]}
        used |= {f"{p}-{t}" for t in cfg["glossary_terms"] for p in ("MSG-REP-GLT", "MSG-REP-GLD")}
        used |= {f"MSG-REP-LABEL-{label}" for label in _LABELS}
        used |= {f"MSG-REP-TODO-{c}" for c in set(cfg["blind_spot_todo"].values()) | {cfg["blind_spot_todo_default"]}}
        used |= {f"MSG-REP-Q-action-{label}" for label in _LABELS}
        used |= {f"MSG-REP-TYPE-{f}" for f in ("number", "date", "text", "other")}
        used |= {f"MSG-REP-SRC-{x}" for x in ("declared_fk", "inference", "view_sql")}
        used |= {f"MSG-REP-CARD-{x}" for x in ("many_to_one", "one_to_one")}
        used |= {f"MSG-REP-EV-declared_fk-{x}" for x in ("enabled_trusted", "disabled", "not_trusted")}
        used |= {f"MSG-REP-EV-{k}" for k in ("view_sql", "orphan_share", "competing_path", "inclusion")}
        used |= {f"MSG-REP-EV-{k}-{x}" for k in ("key_domain", "chance_overlap") for x in ("ok", "low")}
        used |= {f"MSG-REP-COL-{x}" for x in ("name", "holds", "keys", "filled", "distinct", "range", "note")}
        used |= {f"MSG-REP-HIDDEN-{x}" for x in ("sensitive", "unchecked", "unreadable")}
        self.assertGreater(len(used), 40)
        self.assertEqual(sorted(m for m in used if m not in strings), [])




class _LeakChecks:
    def test_no_sensitive_value_and_no_hidden_name_in_any_output(self) -> None:
        bodies = {"html": self.html, "json": self.json_text, "audit": _audit_dump(self.audit_db)}
        values = _sensitive_values(self.g2, self.key)
        self.assertGreater(len(values), 100)
        names = self.key["names_must_be_absent_from_outputs"]
        for where, body in bodies.items():
            leaked = sorted(v for v in values if v in body)
            self.assertEqual(leaked, [], f"{self.variant} mask={self.mask}: sensitive value found in {where}")
            for name in (*names["tables"], *names["columns"]):
                self.assertIsNone(_whole(name).search(body), f"{self.variant} mask={self.mask}: hidden name {name!r} found in {where}")


class _AuditChecks:
    def test_three_events_with_names_and_counts_only(self) -> None:
        with closing(sqlite3.connect(self.audit_db)) as conn:
            rows = conn.execute("SELECT event_type, details_json FROM audit_events ORDER BY id").fetchall()
        kinds = [r[0] for r in rows]
        for k in ("discovery_started", "discovery_completed", "report_written"):
            self.assertEqual(kinds.count(k), 1, k)
        self.assertLess(kinds.index("discovery_started"), kinds.index("discovery_completed"))
        self.assertLess(kinds.index("discovery_completed"), kinds.index("report_written"))
        ours = {r[0]: json.loads(r[1]) for r in rows if r[0] in ("discovery_started", "discovery_completed", "report_written")}
        self.assertEqual(
            ours["report_written"],
            {"snapshot_file": self.files.json_path.name, "report_file": self.files.html_path.name, "version": self.files.version},
        )
        self.assertEqual(ours["discovery_completed"]["blind_spots"], self.html.count('class="bs '), "audit count must match the page")
        self.assertEqual(self.files.counts["blind_spots"], self.html.count('class="bs '))
        self.assertEqual(ours["discovery_started"], {})
        for k, details in ours.items():
            for name, value in details.items():
                self.assertIsInstance(value, (int, str), (k, name))
                if isinstance(value, str):
                    self.assertRegex(value, r"^discovery_(snapshot|report)_v\d+\.(json|html)$")
        self.assertEqual(
            set(ours["discovery_completed"]),
            {"tables", "views", "procedures", "relationships", "blind_spots", "questions", "queries"},
        )


class _VersionChecks:
    """Runs the whole report step again on the already scanned structure (the scan itself is not repeated)."""

    def _again(self, folder: Path) -> rep.ReportFiles:
        snap = discovery.Snapshot.model_validate(self.doc["structure"])
        ev = je.JoinEvidence.model_validate(self.doc["relationships"])
        with mock.patch.object(rep, "scan", return_value=snap), mock.patch.object(rep, "propose_joins", return_value=ev):
            return rep.discover_and_report(
                types.SimpleNamespace(dialect="sqlite"),
                data_connector_factory=lambda allowed: None,
                output_dir=folder,
                config_service=_SVC,
                config=self.cfg,
            )

    def test_versions_increment_and_old_files_are_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            first = self._again(out)
            digest = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (first.json_path, first.html_path)}
            second = self._again(out)
            third = self._again(out)
            self.assertEqual((first.version, second.version, third.version), (1, 2, 3))
            self.assertEqual(
                sorted(p.name for p in out.iterdir()),
                sorted(f"discovery_{k}_v{n}.{e}" for n in (1, 2, 3) for k, e in (("snapshot", "json"), ("report", "html"))),
            )
            for p, h in digest.items():
                self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), h, "an earlier version was changed")
            self.assertIn(_SVC.get_message("MSG-REP-TITLE", version=3), third.html_path.read_text(encoding="utf-8"))
            self.assertEqual(json.loads(third.json_path.read_text(encoding="utf-8"))["version"], 3)

    def test_never_overwrites_even_when_the_number_was_taken_meanwhile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            first = self._again(out)
            before = (first.html_path.read_bytes(), first.json_path.read_bytes())
            with mock.patch.object(rep, "next_version", return_value=first.version):
                second = self._again(out)
            self.assertEqual(second.version, first.version + 1)
            self.assertEqual((first.html_path.read_bytes(), first.json_path.read_bytes()), before)

    def test_configured_output_dir_is_used_and_the_scans_single_file_copy_is_not_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = self.cfg.model_copy(update={"discovery": self.cfg.discovery.model_copy(update={"output_dir": str(root / "set")})})
            snap = discovery.Snapshot.model_validate(self.doc["structure"])
            ev = je.JoinEvidence.model_validate(self.doc["relationships"])
            seen: list[Any] = []

            def fake_scan(*a: Any, **kw: Any) -> discovery.Snapshot:
                seen.append(kw["config"].get("discovery.output_dir"))
                return snap

            with mock.patch.object(rep, "scan", side_effect=fake_scan), mock.patch.object(rep, "propose_joins", return_value=ev):
                files = rep.discover_and_report(
                    types.SimpleNamespace(dialect="sqlite"),
                    data_connector_factory=lambda a: None,
                    config_service=_SVC,
                    config=cfg,
                )
            self.assertEqual(files.html_path.parent, root / "set")
            self.assertEqual(seen, [None], "the scan must not write its own single-file copy next to the versions")


class BaseMaskedTests(_ShapeChecks, _LeakChecks, _AuditChecks, _VersionChecks, _World):
    variant, mask = "base", True


class RenamedMaskedTests(_ShapeChecks, _LeakChecks, _World):
    variant, mask = "renamed", True


class BaseUnmaskedTests(_LeakChecks, _World):
    variant, mask = "base", False


class RenamedUnmaskedTests(_LeakChecks, _World):
    variant, mask = "renamed", False


class VersionRuleTests(unittest.TestCase):
    def test_next_version_is_max_plus_one_and_ignores_other_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            self.assertEqual(rep.next_version(out / "missing", config_service=_SVC), 1)
            self.assertEqual(rep.next_version(out, config_service=_SVC), 1)
            (out / "discovery_report_v5.html").write_text("x", encoding="utf-8")
            (out / "discovery_snapshot_v2.json").write_text("x", encoding="utf-8")
            (out / "notes_v9.txt").write_text("x", encoding="utf-8")
            (out / "discovery_report_vX.html").write_text("x", encoding="utf-8")
            self.assertEqual(rep.next_version(out, config_service=_SVC), 6)

    def test_missing_output_folder_setting_is_a_plain_error(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            rep.discover_and_report(
                types.SimpleNamespace(dialect="sqlite"),
                data_connector_factory=lambda a: None,
                config_service=_SVC,
                config=_cfg(),
            )
        self.assertEqual(str(ctx.exception), _SVC.get_message("MSG-REP-ERR-no-folder"))


class MaskingInReportTests(unittest.TestCase):
    _MAIL = "reach.me@sample.invalid"

    def _report(self, mask: bool) -> tuple[str, str]:
        with tempfile.TemporaryDirectory() as tmp:
            sql = [
                "CREATE TABLE notes (id INTEGER PRIMARY KEY, memo TEXT)",
                *_inserts("notes", [(i, f"call {self._MAIL} soon {i}") for i in range(1, 8)]),
            ]
            world = _mini_world(tmp, sql)
            cfg = _cfg() if mask else _no_mask(_cfg())
            files = _run(world, cfg, Path(tmp) / "out")
            return files.html_path.read_text(encoding="utf-8"), files.json_path.read_text(encoding="utf-8")

    def test_masking_on_hides_the_address_everywhere(self) -> None:
        html, js = self._report(True)
        self.assertNotIn(self._MAIL, html)
        self.assertNotIn(self._MAIL, js)
        self.assertIn(_SVC.get_message("MSG-REP-TBL-samples-masked"), html)

    def test_masking_off_allows_plain_samples_of_non_sensitive_columns(self) -> None:
        html, _ = self._report(False)
        self.assertIn("call ", html)
        self.assertIn(_SVC.get_message("MSG-REP-TBL-samples-plain"), html)


class EscapingTests(unittest.TestCase):
    def test_markup_in_comments_names_and_samples_is_shown_as_text(self) -> None:
        evil = "<script>alert(1)</script>"
        snap = discovery.Snapshot(
            dialect="tsql",
            tables=[
                discovery.TableInfo(
                    schema_name="dbo",
                    name="t<b>x",
                    comment=evil,
                    primary_key=("id",),
                    row_count=3,
                    columns=[
                        discovery.ColumnInfo(name="id", type_name="int", nullable=False, ordinal=1, checked=True, comment=evil),
                        discovery.ColumnInfo(name="memo", type_name="nvarchar", nullable=True, ordinal=2, checked=True),
                    ],
                    samples=[{"id": 1, "memo": '"><img src=x onerror=alert(1)>'}],
                )
            ],
            blind_spots=[discovery.BlindSpot(reason_id="missing_comment", message=evil, table="t<b>x")],
        )
        page = rep.render_html(snap, je.JoinEvidence(), version=1, config_service=_SVC, config=_cfg())
        low = page.lower()
        self.assertNotIn("<script", low)
        self.assertNotIn("<img", low)
        self.assertNotIn("<b>", low)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertIn("t&lt;b&gt;x", page)




class CliTests(unittest.TestCase):
    def _run(self, argv: list[str], cfg: EngineConfig | None = None) -> tuple[int, str]:
        out = io.StringIO()
        code = cli.main(argv, config_service=_SVC, config=cfg or _cfg(), out=out)
        return code, out.getvalue()

    def _with_conn(self, server: str, *, unlocked: bool) -> EngineConfig:
        cfg = _cfg()
        conn = {"name": "far", "server": server, "database": "db_one", "username": "reader"}
        src = cfg.sources.model_copy(update={"sql_connections": [conn], "sql_server_enabled": unlocked, "python_tds_enabled": unlocked})
        return cfg.model_copy(update={"sources": src})

    def test_sqlite_run_prints_only_the_report_path_and_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = _key("base")
            g2 = build_g2_sqlite(root / "g2.db")
            code, text = self._run(
                ["--sqlite", str(g2.main_path), "--output-dir", str(root / "out"), "--audit-db", str(root / "a.sqlite")],
                _key_cfg(key),
            )
            self.assertEqual(code, 0, text)
            html = sorted((root / "out").glob("discovery_report_v*.html"))
            self.assertEqual(len(html), 1)
            lines = [ln for ln in text.splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1, text)
            self.assertIn(str(html[0]), lines[0])
            for t in json.loads((root / "out" / "discovery_snapshot_v1.json").read_text(encoding="utf-8"))["structure"]["tables"]:
                self.assertNotIn(t["name"], text.replace(html[0].name, ""))
            for v in _sensitive_values(g2, key):
                self.assertNotIn(v, text)

    def test_refuses_a_non_local_sql_server_before_any_connection(self) -> None:
        with mock.patch.object(ReadOnlySqlConnector, "for_sql_server", side_effect=AssertionError("must not connect")):
            for unlocked in (False, True):
                code, text = self._run(["--connection", "far"], self._with_conn("db.corp.invalid", unlocked=unlocked))
                self.assertEqual(code, 2)
                expect = "MSG-REP-CLI-not-local" if unlocked else "MSG-REP-CLI-locked"
                if not unlocked:
                    self.assertIn(_SVC.get_message("MSG-REP-CLI-locked"), text)
                else:
                    self.assertIn(_SVC.get_message(expect), text)

    def test_refuses_a_local_sql_server_while_the_product_lock_is_on(self) -> None:
        with mock.patch.object(ReadOnlySqlConnector, "for_sql_server", side_effect=AssertionError("must not connect")):
            code, text = self._run(["--connection", "far"], self._with_conn("127.0.0.1", unlocked=False))
        self.assertEqual(code, 2)
        self.assertIn(_SVC.get_message("MSG-REP-CLI-locked"), text)

    def test_unknown_connection_and_missing_source_and_missing_file(self) -> None:
        code, text = self._run(["--connection", "nope"])
        self.assertEqual((code, text.strip()), (2, _SVC.get_message("MSG-REP-CLI-unknown-connection")))
        code, text = self._run([])
        self.assertEqual((code, text.strip()), (2, _SVC.get_message("MSG-REP-CLI-need-source")))
        with tempfile.TemporaryDirectory() as tmp:
            code, text = self._run(["--sqlite", str(Path(tmp) / "none.db")])
        self.assertEqual((code, text.strip()), (2, _SVC.get_message("MSG-REP-CLI-file-missing")))

    def test_default_output_folder_rule(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _cfg()
            with mock.patch.dict("os.environ", {"LOCALAPPDATA": tmp}):
                got = cli.resolve_output_dir(None, cfg, _SVC)
            self.assertEqual(got, Path(tmp) / "AutoRAG" / "discovery")
            self.assertEqual(cli.resolve_output_dir(str(Path(tmp) / "mine"), cfg, _SVC), Path(tmp) / "mine")
            set_cfg = cfg.model_copy(update={"discovery": cfg.discovery.model_copy(update={"output_dir": str(Path(tmp) / "cfg")})})
            self.assertEqual(cli.resolve_output_dir(None, set_cfg, _SVC), Path(tmp) / "cfg")


class EngineBoundaryTests(unittest.TestCase):
    def test_modules_never_read_the_answer_key_or_fixtures(self) -> None:
        for name in ("discovery_report.py", "discovery_cli.py"):
            text = (_ENGINE / name).read_text(encoding="utf-8")
            for banned in ("answer_key", "g2_discovery", "autorag.tests", "autorag.testsupport", "autorag.proofs"):
                self.assertNotIn(banned, text, f"{name}: {banned}")

    def test_report_modules_use_no_new_dependency(self) -> None:
        allowed = {"__future__", "argparse", "html", "json", "os", "re", "sys", "dataclasses", "pathlib", "typing", "collections", "contextlib", "autorag", "pydantic"}
        for name in ("discovery_report.py", "discovery_cli.py"):
            text = (_ENGINE / name).read_text(encoding="utf-8")
            for mod in re.findall(r"^(?:from|import)\s+([A-Za-z_][A-Za-z0-9_]*)", text, flags=re.MULTILINE):
                self.assertIn(mod, allowed, f"{name}: {mod}")


if __name__ == "__main__":
    unittest.main()
