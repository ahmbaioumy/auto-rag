"""WO-G2-DISC S4: owner report (HTML + JSON), versioned storage, audit events and the discovery CLI."""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import io
import json
import re
import sqlite3
import tempfile
import types
import unittest
from collections.abc import Iterator
from contextlib import closing, contextmanager
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

from autorag.engine import discovery, discovery_cli as cli, discovery_report as rep
from autorag.engine import join_evidence as je
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigError, ConfigService, EngineConfig
from autorag.engine.discovery import ColumnInfo, ForeignKeyInfo
from autorag.engine.sensitive import build_policy
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.tests.fixtures.g2_discovery import build_g2_sqlite
from autorag.tests.test_g2_discovery import _SVC, _attached_connector, _cfg, _key, _key_cfg, _mini_world, _inserts, _sqlite_scan
from autorag.tests.test_g2_join_evidence import _propose, _with_auto

_ENGINE = Path(__file__).resolve().parents[1] / "engine"
_VARIANTS = ("base", "renamed")
_LABELS = (je.VERIFIED, je.INFERRED, je.CORROBORATION, je.AMBIGUOUS, je.REJECTED)
_MIN_SECRET_LEN = int(_SVC.engine_setting("discovery_catalog", "mask_known_value_min_length"))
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
    readable: set[str] = set()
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
            for table in have - set(wanted):  # readable tables: their values are allowed on the page
                for (name, *_rest) in [(r[1],) for r in conn.execute(f'PRAGMA table_info("{table}")')]:
                    for (v,) in conn.execute(f'SELECT "{name}" FROM "{table}"'):
                        if v is not None:
                            readable.add(str(v))
            for table, cols in wanted.items():  # readable columns of tables that also hold a sensitive column
                if table not in have or cols is None:
                    continue
                for r in conn.execute(f'PRAGMA table_info("{table}")'):
                    if r[1] not in cols:
                        for (v,) in conn.execute(f'SELECT "{r[1]}" FROM "{table}"'):
                            if v is not None:
                                readable.add(str(v))
    return out - readable


def _token_hit(value: str, body: str) -> bool:
    return value in body and re.search(r"(?<![A-Za-z0-9])" + re.escape(value) + r"(?![A-Za-z0-9])", body) is not None


class _Cells(HTMLParser):
    """Collects every table of the page as rows of cell texts, with the table name the block belongs to."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[dict[str, Any]] = []
        self.owner: str | None = None
        self._name = False
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "span" and ("class", "tname") in attrs:
            self._name, self.owner = True, ""
        elif tag == "table":
            self.tables.append({"owner": self.owner, "rows": []})
        elif tag == "tr" and self.tables:
            self.tables[-1]["rows"].append([])
        elif tag in ("td", "th"):
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._name:
            self.owner = (self.owner or "") + data
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "span":
            self._name = False
        elif tag in ("td", "th") and self._cell is not None and self.tables and self.tables[-1]["rows"]:
            self.tables[-1]["rows"][-1].append("".join(self._cell))
            self._cell = None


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
            q_want = want if label in (je.AMBIGUOUS, je.INFERRED) else 0
            self.assertEqual(len(re.findall(rf'class="q q-{label}"', self.html)), q_want, label)
        self.assertIn(_SVC.get_message("MSG-REP-LABEL-ambiguous"), self.html)

    def test_weak_and_non_match_items_sit_in_closed_fold_outs_with_their_count(self) -> None:
        edges = [je.JoinEdge.model_validate(e) for e in self.doc["relationships"]["edges"]]
        for label in (je.CORROBORATION, je.REJECTED):
            n = sum(1 for e in edges if e.trust_level == label)
            self.assertGreater(n, 0, label)
            title = _SVC.get_message(f"MSG-REP-FOLD-{label}", n=n)
            self.assertEqual(self.html.count(f"<summary>{rep.html_text(title)}</summary>"), 1, label)
        self.assertNotIn("<details open", self.html)

    def test_every_edge_appears_exactly_once_in_relationships(self) -> None:
        edges = [je.JoinEdge.model_validate(e) for e in self.doc["relationships"]["edges"]]
        for e in edges:
            self.assertEqual(self.html.count(f'id="rel-{e.rel_id}"'), 1, e.rel_id)
        self.assertEqual(len(re.findall(r'class="rel rel-', self.html)), len(edges))

    def test_summary_is_one_plain_sentence_about_what_needs_an_answer(self) -> None:
        edges = [je.JoinEdge.model_validate(e) for e in self.doc["relationships"]["edges"]]
        count = lambda lab: sum(1 for e in edges if e.trust_level == lab)  # noqa: E731
        want = _SVC.get_message("MSG-REP-SUM-asked", n=count(je.AMBIGUOUS) + count(je.INFERRED), inferred=count(je.INFERRED), ambiguous=count(je.AMBIGUOUS))
        self.assertIn(rep.html_text(want), self.html)
        folded = _SVC.get_message("MSG-REP-SUM-folded", weak=count(je.CORROBORATION), none=count(je.REJECTED))
        self.assertIn(rep.html_text(folded), self.html)

    def test_ambiguous_questions_come_first(self) -> None:
        order = re.findall(r'class="q q-([a-z_]+)"', self.html)
        self.assertEqual(order, sorted(order, key=lambda x: (x != "ambiguous", x)))
        self.assertTrue(set(order) <= {"ambiguous", "inferred"})

    def test_duplicate_no_key_notes_are_merged_and_counts_are_separate(self) -> None:
        self.assertEqual(self.html.count('class="bs bs-unstable_sample_order"'), 0)
        self.assertGreater(self.html.count('class="bs bs-table_without_primary_key"'), 0)
        snap = discovery.Snapshot.model_validate(self.doc["structure"])
        hidden = sum(1 for t in snap.tables for c in t.columns if c.sensitive and not c.unreadable)
        self.assertIn(rep.html_text(_SVC.get_message("MSG-REP-SUM-hidden", n=hidden)), self.html)
        self.assertNotIn(_SVC.get_message("MSG-REP-TODO-review"), "".join(re.findall(r'bs-sensitive_column_hidden.*?</li>', self.html)))

    def test_every_blind_spot_is_listed(self) -> None:
        spots = self.doc["structure"]["blind_spots"] + self.doc["relationships"]["blind_spots"]
        listed = [s for s in spots if s["reason_id"] not in ("relationship_label_items", "unstable_sample_order")]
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
        used |= {f"MSG-REP-FOLD-{label}" for label in cfg["collapsed_labels"]}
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
        self.assertGreater(len(values), 50)
        names = self.key["names_must_be_absent_from_outputs"]
        for where, body in bodies.items():
            leaked = sorted(v for v in values if _token_hit(v, body))
            self.assertEqual(leaked, [], f"{self.variant} mask={self.mask}: sensitive value found in {where}")
            for name in (*names["tables"], *names["columns"]):
                self.assertIsNone(_whole(name).search(body), f"{self.variant} mask={self.mask}: hidden name {name!r} found in {where}")


    def test_hidden_columns_have_empty_cells_no_sample_and_no_json_numbers(self) -> None:
        parser = _Cells()
        parser.feed(self.html)
        by_owner: dict[str, list[dict[str, Any]]] = {}
        for tbl in parser.tables:
            if tbl["owner"]:
                by_owner.setdefault(tbl["owner"], []).append(tbl)
        checked = 0
        for t in self.doc["structure"]["tables"]:
            hidden = [c for c in t["columns"] if c["sensitive"] or c["unreadable"]]
            if not hidden:
                continue
            blocks = by_owner[t["name"]]
            col_rows = {row[0]: row for row in blocks[0]["rows"] if row and len(row) == 7}
            sample_header = blocks[1]["rows"][0] if len(blocks) > 1 else []
            for c in hidden:
                row = col_rows[c["name"]]
                self.assertEqual((row[4], row[5]), ("", ""), (t["name"], c["name"]))
                self.assertNotIn(c["name"], sample_header, (t["name"], c["name"]))
                self.assertIsNone(c["min_value"])
                self.assertIsNone(c["max_value"])
                self.assertIsNone(c["distinct_count"], (t["name"], c["name"]))
                for sample in t["samples"]:
                    self.assertNotIn(c["name"], sample)
                checked += 1
        self.assertGreater(checked, 5)

    def test_json_is_compact(self) -> None:
        self.assertEqual(self.json_text.count("\n"), 1)
        self.assertNotIn('": ', self.json_text)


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
        edges = [je.JoinEdge.model_validate(e) for e in self.doc["relationships"]["edges"]]
        asked = sum(1 for e in edges if e.trust_level in (je.AMBIGUOUS, je.INFERRED))
        self.assertEqual(ours["discovery_completed"]["questions"], asked)
        self.assertEqual(self.html.count('class="q q-'), asked)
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


class ProtectedFolderTests(unittest.TestCase):
    """The structure files name every column: written outside the app's own data folder, the caller is told."""

    def test_a_freely_chosen_folder_is_said_and_the_apps_own_is_not(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty = discovery.Snapshot.model_construct(tables=[], views=[], procedures=[], blind_spots=[])
            with mock.patch.dict("os.environ", {"LOCALAPPDATA": str(root / "data")}), \
                    mock.patch.object(rep, "scan", return_value=empty), \
                    mock.patch.object(rep, "propose_joins", return_value=je.JoinEvidence()), \
                    mock.patch.object(rep, "build_document", return_value="{}"), \
                    mock.patch.object(rep, "render_html", return_value=""):
                flags = [rep.discover_and_report(types.SimpleNamespace(dialect="sqlite"), data_connector_factory=lambda a: None,
                                                 output_dir=folder, config_service=_SVC, config=_SVC.load())
                         for folder in (rep.protected_folder(_SVC) / "scan", root / "elsewhere")]
            self.assertEqual([f.outside_protected_folder for f in flags], [False, True])
            said = []
            for files in flags:
                out, warned = io.StringIO(), io.StringIO()
                with contextlib.redirect_stderr(warned):  # ruling R6: the warning goes to stderr, never into the result
                    cli._done(out, _SVC, dataclasses.replace(files, counts=dict.fromkeys(
                        ("tables", "views", "relationships", "blind_spots"), 0)))
                self.assertNotIn("also hidden ones", out.getvalue())
                said.append("also hidden ones" in warned.getvalue())
            self.assertEqual(said, [False, True])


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
        snap.views.append(discovery.ViewInfo(schema_name="dbo", name="v<i>w", columns=["c<u>l"]))
        snap.procedures.append(discovery.ProcedureInfo(schema_name="dbo", name="p<em>r"))
        snap.tables.append(
            discovery.TableInfo(schema_name="dbo", name="o<s>t", primary_key=("id",), columns=[
                discovery.ColumnInfo(name="id", type_name="int", nullable=False, ordinal=1, checked=True)])
        )
        edge = je.JoinEdge(
            rel_id="rel_x", from_schema="dbo", from_table="t<b>x", from_cols=("a<q>",), to_schema="dbo", to_table="o<s>t",
            to_cols=("id",), cardinality="many_to_one", trust_level=je.AMBIGUOUS, status_text=evil,
        )
        page = rep.render_html(snap, je.JoinEvidence(edges=[edge]), version=1, config_service=_SVC, config=_cfg())
        for raw in ("<i>", "<u>", "<em>", "<s>", "<q>"):
            self.assertNotIn(raw, page, raw)
        for esc in ("v&lt;i&gt;w", "c&lt;u&gt;l", "p&lt;em&gt;r", "a&lt;q&gt;"):
            self.assertIn(esc, page, esc)
        low = page.lower()
        self.assertNotIn("<script", low)
        self.assertNotIn("<img", low)
        self.assertNotIn("<b>", low)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertIn("t&lt;b&gt;x", page)




def _edge(label: str, i: int) -> je.JoinEdge:
    return je.JoinEdge(
        rel_id=f"rel_{label}_{i}", from_schema="dbo", from_table="child", from_cols=(f"c{i}",), to_schema="dbo",
        to_table="parent", to_cols=("id",), cardinality="many_to_one", trust_level=label,
        status_text=_SVC.get_message(f"MSG-JOIN-STATUS-{label}"),
    )


def _mini_snapshot() -> discovery.Snapshot:
    def table(name: str, cols: list[str]) -> discovery.TableInfo:
        return discovery.TableInfo(
            schema_name="dbo", name=name, primary_key=("id",), columns=[
                discovery.ColumnInfo(name=c, type_name="int", nullable=False, ordinal=n, checked=True) for n, c in enumerate(cols)])
    return discovery.Snapshot(dialect="tsql", tables=[table("child", ["id", *[f"c{i}" for i in range(30)]]), table("parent", ["id"])])


class QuestionRuleTests(unittest.TestCase):
    def _page(self, edges: list[je.JoinEdge], cap: int) -> str:
        cfg = _cfg(auto={"max_exception_questions": cap})
        return rep.render_html(_mini_snapshot(), je.JoinEvidence(edges=edges), version=1, config_service=_SVC, config=cfg)

    def _edges(self) -> list[je.JoinEdge]:
        return (
            [_edge(je.INFERRED, i) for i in range(6)]
            + [_edge(je.AMBIGUOUS, i) for i in range(2)]
            + [_edge(je.CORROBORATION, i) for i in range(7)]
            + [_edge(je.REJECTED, i) for i in range(9)]
            + [_edge(je.VERIFIED, i) for i in range(3)]
        )

    def _split(self, page: str) -> tuple[str, str]:
        a, b = page.split('<section id="questions">')
        return b.split("</section>")[0], a

    def test_setting_changes_how_many_questions_are_shown(self) -> None:
        shown = {}
        for cap in (0, 3, 5, 50):
            questions, _ = self._split(self._page(self._edges(), cap))
            outside = questions.split("<details>")[0]
            shown[cap] = outside.count('class="q q-')
            self.assertEqual(questions.count('class="q q-'), 8, cap)  # all asked items stay reachable
            more = 8 - min(cap, 8)
            title = rep.html_text(_SVC.get_message("MSG-REP-Q-more", n=more))
            self.assertEqual(questions.count(f"<summary>{title}</summary>"), 1 if more else 0, cap)
        self.assertEqual(shown, {0: 0, 3: 3, 5: 5, 50: 8})

    def test_ambiguous_first_and_only_the_two_asked_labels(self) -> None:
        questions, _ = self._split(self._page(self._edges(), 50))
        labels = re.findall(r'class="q q-([a-z_]+)"', questions)
        self.assertEqual(labels, ["ambiguous"] * 2 + ["inferred"] * 6)

    def test_weak_and_non_match_are_only_in_relationships_each_in_its_own_fold(self) -> None:
        page = self._page(self._edges(), 10)
        rel = page.split('<section id="relationships">')[1].split("</section>")[0]
        for label, n in ((je.CORROBORATION, 7), (je.REJECTED, 9)):
            self.assertEqual(page.count(f'class="q q-{label}"'), 0)
            self.assertEqual(rel.count(f'class="rel rel-{label}"'), n)
            self.assertEqual(rel.count(f"<summary>{rep.html_text(_SVC.get_message(f'MSG-REP-FOLD-{label}', n=n))}</summary>"), 1)
        self.assertEqual(rel.count('class="rel rel-'), len(self._edges()))

    def test_audit_count_and_note_use_the_same_rule(self) -> None:
        edges = self._edges()
        self.assertEqual(len(rep.question_edges(edges, _SVC)), 8)
        page = self._page(edges, 10)
        self.assertIn(rep.html_text(_SVC.get_message("MSG-REP-SUM-asked", n=8, inferred=6, ambiguous=2)), page)


class WriteSafetyTests(unittest.TestCase):
    def test_failure_in_html_building_leaves_no_orphan_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            def boom(v: int) -> str:
                raise RuntimeError("html failed")

            with self.assertRaises(RuntimeError):
                rep.write_versioned(Path(tmp), make_json=lambda v: "{}", make_html=boom, config_service=_SVC)
            self.assertEqual(list(Path(tmp).iterdir()), [])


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

    def test_failure_message_names_a_next_step_and_no_detail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "x.db"
            sqlite3.connect(db).close()
            with mock.patch.object(cli, "discover_and_report", side_effect=RuntimeError("secret detail")):
                code, text = self._run(["--sqlite", str(db), "--output-dir", str(Path(tmp) / "o"), "--audit-db", str(Path(tmp) / "a.sqlite")])
        self.assertEqual(code, 1)
        self.assertEqual(text.strip(), _SVC.get_message("MSG-REP-CLI-failed", error_type="RuntimeError"))
        self.assertIn("Next step", text)
        self.assertNotIn("secret detail", text)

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


# ---- WO-G2-DISC S8 hardening: JSON min/max masking (M1), privacy floor gaps (M2), non-comparable types (M3), route search (M4) ----
_POLICY = build_policy(_SVC.load(), _SVC)
_SCHEMA = (
    Path(__file__).resolve().parents[2]
    / "AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/config.schema.yaml"
)
_PHONE_LIKE = 201001234567  # 12 digits: matches the built-in digit_run pattern
_NEEDLE = "20100123"


def _report_files(world: Any, cfg: EngineConfig, out: Path) -> tuple[str, str]:
    files = rep.discover_and_report(
        _attached_connector(world, [], cfg),
        data_connector_factory=lambda allowed: _attached_connector(world, list(allowed), cfg),
        output_dir=out,
        config_service=_SVC,
        config=cfg,
    )
    return files.html_path.read_text(encoding="utf-8"), files.json_path.read_text(encoding="utf-8")


def _late_phone_world(tmp: str, col_type: str = "BIGINT", as_float: bool = False) -> Any:
    """Rows 1-250 hold small numbers, rows 251-300 hold 12-digit phone-like numbers: the 200-row privacy sample never sees them."""
    rows = [(i, (float(i) if as_float else i) if i <= 250 else (float if as_float else int)(_PHONE_LIKE + i)) for i in range(1, 301)]
    sql = [f"CREATE TABLE t (id INTEGER PRIMARY KEY, ref {col_type})"]
    sql += [f"INSERT INTO t VALUES ({i}, {v!r})" for i, v in rows]
    return _mini_world(tmp, sql)


class MinMaxMaskingTests(unittest.TestCase):
    """M1: min/max come from the whole table, the privacy check only from a sample: both outputs share one masked value."""

    def test_late_phone_number_is_masked_in_json_and_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html, js = _report_files(_late_phone_world(tmp), _cfg(), Path(tmp) / "out")
        self.assertEqual(js.count(_NEEDLE), 0)
        self.assertEqual(html.count(_NEEDLE), 0)
        self.assertIn(_SVC.engine_setting("discovery_catalog", "mask_token"), js)

    def test_float_phone_number_is_masked_in_json_and_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html, js = _report_files(_late_phone_world(tmp, "REAL", as_float=True), _cfg(), Path(tmp) / "out")
        self.assertEqual(js.count(_NEEDLE), 0)
        self.assertEqual(html.count(_NEEDLE), 0)

    def test_snapshot_holds_the_masked_value_at_the_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _cfg()
            snap = _sqlite_scan(_late_phone_world(tmp), cfg)
        ref = next(c for t in snap.tables for c in t.columns if c.name == "ref")
        self.assertEqual(ref.min_value, 1)
        self.assertEqual(ref.max_value, _SVC.engine_setting("discovery_catalog", "mask_token"))

    def test_masking_off_keeps_the_plain_number(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, js = _report_files(_late_phone_world(tmp), _no_mask(_cfg()), Path(tmp) / "out")
        self.assertIn(str(_PHONE_LIKE + 300), js)


class S1bCarryFixTests(unittest.TestCase):
    """S1b: view-on-view of a hidden table in the report, and the snapshot version + hash in the JSON."""

    def _files(self, tmp: str) -> tuple[str, str, dict[str, Any]]:
        sql = [
            "CREATE TABLE zz_hidden_tbl (zz_hid_id INTEGER PRIMARY KEY, zz_hid_col TEXT)",
            "CREATE TABLE ok_t (ok_id INTEGER PRIMARY KEY, label TEXT)",
            "CREATE VIEW v_level1 AS SELECT zz_hid_id FROM zz_hidden_tbl",
            "CREATE VIEW v_level2 AS SELECT zz_hid_id FROM v_level1",
            "CREATE VIEW v_level3 AS SELECT zz_hid_id FROM v_level2",
            "CREATE VIEW v_fine AS SELECT ok_id FROM ok_t",
            *_inserts("ok_t", [(i, f"l{i}") for i in range(1, 15)]),
        ]
        cfg = _cfg(auto={"excluded_tables": ["zz_hidden_tbl"]})
        html, js = _report_files(_mini_world(tmp, sql), cfg, Path(tmp) / "out")
        return html, js, json.loads(js)

    def test_report_and_json_name_no_hidden_table_or_column_through_a_view_chain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html, js, _ = self._files(tmp)
        for name in ("zz_hidden_tbl", "zz_hid_id", "zz_hid_col"):
            self.assertIsNone(_whole(name).search(html), name)
            self.assertIsNone(_whole(name).search(js), name)
        for view in ("v_level1", "v_level2", "v_level3", "v_fine"):
            self.assertIn(view, js)

    def test_json_structure_carries_version_and_a_hash_that_verifies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, _, doc = self._files(tmp)
        struct = doc["structure"]
        self.assertEqual(struct["schema_version"], 2)
        self.assertEqual(discovery.read_snapshot(struct).content_sha256, struct["content_sha256"])

    def test_same_world_gives_the_same_hash_twice(self) -> None:
        hashes = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as tmp:
                hashes.append(self._files(tmp)[2]["structure"]["content_sha256"])
        self.assertEqual(hashes[0], hashes[1])


class PrivacyFloorTests(unittest.TestCase):
    """M2: name words and whole-number floats/decimals."""

    def test_new_name_words_are_hidden(self) -> None:
        for name in ("Telephone", "tel", "TEL_NO", "TelNo", "msisdn", "MSISDN_1", "contact_no", "ContactNo", "Contact_Number",
                     "cellphone", "contactnumber", "customer_tel"):
            self.assertTrue(_POLICY.name_match(name), name)

    def test_words_that_only_contain_tel_stay_visible(self) -> None:
        for name in ("hotel", "hotel_name", "title", "Title", "telescope", "contact_name", "contact_date", "subtitle", "motel_id"):
            self.assertFalse(_POLICY.name_match(name), name)

    def test_words_come_from_config_not_from_code(self) -> None:
        svc = ConfigService()
        self.assertTrue({"tel", "contact_no"} <= set(svc.engine_setting("sensitive_floor", "whole_name_tokens")))
        self.assertTrue({"telephone", "msisdn"} <= set(svc.engine_setting("sensitive_floor", "name_tokens")))

    def test_whole_number_floats_and_decimals_are_checked_as_digits(self) -> None:
        self.assertEqual(_POLICY.value_class(201001234567.0), "digit_run")
        self.assertEqual(_POLICY.value_class(Decimal("201001234567")), "digit_run")
        self.assertEqual(_POLICY.value_class(Decimal("201001234567.00")), "digit_run")
        self.assertEqual(_POLICY.value_class(201001234567), "digit_run")

    def test_ordinary_numbers_are_not_hidden(self) -> None:
        for value in (5.5, 12345.0, Decimal("12.50"), 87654321, 87654321.0, float("nan"), float("inf"), Decimal("NaN"), True):
            self.assertIsNone(_POLICY.value_class(value), repr(value))

    def test_eight_digit_numbers_are_a_recorded_limit(self) -> None:
        # An 8-digit mobile number looks like any 8-digit id, so no value pattern can tell them apart without hiding ordinary ids:
        # such columns are caught by their name only (tel, mobile, msisdn ...).
        self.assertIsNone(_POLICY.value_class("55123456"))
        self.assertIsNone(_POLICY.value_class(55123456.0))

    def test_a_column_of_float_phone_numbers_is_hidden(self) -> None:
        verdict = _POLICY.classify_column("ref", [float(_PHONE_LIKE + i) for i in range(10)])
        self.assertTrue(verdict.sensitive)
        self.assertEqual(verdict.reason, "digit_run")

    def test_scan_hides_a_telephone_column_by_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sql = ["CREATE TABLE people (id INTEGER PRIMARY KEY, telephone TEXT, tel INTEGER, hotel TEXT)"]
            sql += [f"INSERT INTO people VALUES ({i}, 'x{i}', {i}, 'h{i}')" for i in range(1, 9)]
            snap = _sqlite_scan(_mini_world(tmp, sql), _cfg())
        by = {c.name: c for c in snap.tables[0].columns}
        self.assertTrue(by["telephone"].sensitive)
        self.assertTrue(by["tel"].sensitive)
        self.assertFalse(by["hotel"].sensitive)


def _sqlserver_like(conn: ReadOnlySqlConnector) -> ReadOnlySqlConnector:
    """Make a SQLite connector behave like SQL Server for one type: COUNT(DISTINCT) on an xml column is an error."""
    original = conn.execute_query

    def execute(sql: str, *args: Any, **kw: Any) -> Any:
        if 'COUNT(DISTINCT "payload")' in sql:
            raise RuntimeError("Operand data type xml is invalid for count operator.")
        return original(sql, *args, **kw)

    conn.execute_query = execute  # type: ignore[method-assign]
    return conn


@contextmanager
def _as_if_sql_server() -> Iterator[None]:
    """The scan runs on SQLite here; for this test xml is listed as non-comparable for SQLite too (the lists are per database kind)."""
    original = ConfigService.engine_setting

    def engine_setting(self: ConfigService, section: str, key: str) -> Any:
        value = original(self, section, key)
        if (section, key) == ("discovery_catalog", "non_comparable_types"):
            return {**value, "sqlite": ["xml"]}
        return value

    with mock.patch.object(ConfigService, "engine_setting", engine_setting):
        yield


class NonComparableTypeTests(unittest.TestCase):
    """M3: an xml/text/image column no longer stops the profile of the whole table."""

    def _scan(self) -> discovery.Snapshot:
        with tempfile.TemporaryDirectory() as tmp, _as_if_sql_server():
            sql = ["CREATE TABLE docs (id INTEGER PRIMARY KEY, payload XML, qty INTEGER)"]
            sql += [f"INSERT INTO docs VALUES ({i}, 'doc {chr(96 + i)}', {i % 3})" for i in range(1, 9)]
            world = _mini_world(tmp, sql)
            cfg = _cfg()
            return discovery.scan(
                _attached_connector(world, [], cfg),
                data_connector_factory=lambda allowed: _sqlserver_like(_attached_connector(world, list(allowed), cfg)),
                config_service=_SVC,
                config=cfg,
            )

    def test_the_rest_of_the_table_still_profiles(self) -> None:
        snap = self._scan()
        by = {c.name: c for c in snap.tables[0].columns}
        self.assertNotIn("profile_failed", {b.reason_id for b in snap.blind_spots})
        self.assertNotIn("not_checked", {b.reason_id for b in snap.blind_spots})
        self.assertEqual(by["qty"].distinct_count, 3)
        self.assertEqual(by["id"].distinct_count, 8)
        self.assertEqual(by["id"].fill_rate, 1.0)

    def test_the_special_column_is_marked_counted_only(self) -> None:
        snap = self._scan()
        payload = next(c for c in snap.tables[0].columns if c.name == "payload")
        self.assertTrue(payload.not_comparable)
        self.assertIsNone(payload.distinct_count)
        self.assertIsNone(payload.min_value)
        self.assertEqual(payload.fill_rate, 1.0)
        self.assertFalse(next(c for c in snap.tables[0].columns if c.name == "qty").not_comparable)

    def test_types_come_from_config(self) -> None:
        listed = _SVC.engine_setting("discovery_catalog", "non_comparable_types")
        self.assertTrue({"xml", "text", "ntext", "image", "geography", "geometry"} <= {str(t).lower() for t in listed["tsql"]})

    def test_sqlite_text_columns_are_ordinary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sql = ["CREATE TABLE names (id INTEGER PRIMARY KEY, label TEXT)"]
            sql += [f"INSERT INTO names VALUES ({i}, 'label {chr(96 + i)}')" for i in range(1, 9)]
            snap = _sqlite_scan(_mini_world(tmp, sql), _cfg())
        label = next(c for c in snap.tables[0].columns if c.name == "label")
        self.assertFalse(label.not_comparable)
        self.assertEqual(label.distinct_count, 8)

    def test_join_step_never_uses_such_a_column(self) -> None:
        joiner = object.__new__(je._Joiner)
        col = ColumnInfo(name="body", type_name="ntext", nullable=True, ordinal=1, checked=True, not_comparable=True)
        self.assertFalse(joiner.usable(col))
        self.assertTrue(joiner.usable(col.model_copy(update={"not_comparable": False})))

    def test_report_says_counts_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _as_if_sql_server():
            sql = ["CREATE TABLE docs (id INTEGER PRIMARY KEY, payload XML)"]
            sql += [f"INSERT INTO docs VALUES ({i}, 'doc {chr(96 + i)}')" for i in range(1, 9)]
            world = _mini_world(tmp, sql)
            cfg = _cfg()
            files = rep.discover_and_report(
                _attached_connector(world, [], cfg),
                data_connector_factory=lambda allowed: _sqlserver_like(_attached_connector(world, list(allowed), cfg)),
                output_dir=Path(tmp) / "out",
                config_service=_SVC,
                config=cfg,
            )
            html = files.html_path.read_text(encoding="utf-8")
        self.assertIn(_SVC.get_message("MSG-REP-NOTCOMP"), html)


def _fk(table: str, col: str, ref: str, ref_col: str = "id") -> ForeignKeyInfo:
    return ForeignKeyInfo(schema_name="dbo", table=table, columns=(col,), ref_schema="dbo", ref_table=ref, ref_columns=(ref_col,))


def _rr4_links() -> list[ForeignKeyInfo]:
    links = [_fk("fact", "h", "hubmap"), _fk("fact", "h", "dim")]
    links += [_fk("hubmap", f"c{i}", f"x{i}") for i in range(1, 11)]
    return links + [_fk("hubmap", "d", "dim")]


def _bare_joiner(route_cap: int) -> je._Joiner:
    joiner = object.__new__(je._Joiner)
    joiner._settings = {"id_length": 10}
    joiner.route_cap = route_cap
    joiner.route_stopped = set()
    return joiner


class RouteSearchTests(unittest.TestCase):
    """M4: a stopped route search is a blind spot, and a link with a hidden column still counts for conflicts."""

    def test_enough_steps_find_the_two_routes(self) -> None:
        joiner = _bare_joiner(2000)
        self.assertEqual(len(joiner.competing(_rr4_links())), 2)
        self.assertEqual(joiner.route_stopped, set())

    def test_too_few_steps_are_recorded(self) -> None:
        joiner = _bare_joiner(5)
        self.assertEqual(joiner.competing(_rr4_links()), {})
        self.assertEqual(joiner.route_stopped, {("dbo", "fact", ("h",))})

    def test_the_step_limit_is_its_own_setting_with_metadata(self) -> None:
        self.assertEqual(_SVC.load().get("auto_build.max_route_search_steps"), 10000)
        entry = yaml.safe_load(_SCHEMA.read_text(encoding="utf-8"))["auto_build"]["max_route_search_steps"]
        for key in ("default", "recommended", "help", "description", "admin_label", "range"):
            self.assertIn(key, entry)
        self.assertEqual(entry["default"], entry["recommended"])
        self.assertNotEqual(entry, yaml.safe_load(_SCHEMA.read_text(encoding="utf-8"))["auto_build"]["max_candidate_pairs"])

    @staticmethod
    def _world(tmp: str, hide_second_link: bool) -> Any:
        d_col = "mobile_d" if hide_second_link else "d"
        sql = [
            "CREATE TABLE dim (id INTEGER PRIMARY KEY, label TEXT)",
            f"CREATE TABLE hubmap (id INTEGER PRIMARY KEY, {d_col} INTEGER REFERENCES dim(id))",
            "CREATE TABLE fact (id INTEGER PRIMARY KEY, h INTEGER, FOREIGN KEY (h) REFERENCES hubmap(id), FOREIGN KEY (h) REFERENCES dim(id))",
        ]
        sql += [f"INSERT INTO dim VALUES ({i}, 'lbl{i}')" for i in range(1, 9)]
        sql += [f"INSERT INTO hubmap VALUES ({i}, {i})" for i in range(1, 9)]
        sql += [f"INSERT INTO fact VALUES ({i}, {i})" for i in range(1, 9)]
        return _mini_world(tmp, sql)

    def test_a_stopped_search_is_listed_and_flagged_on_the_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            world = self._world(tmp, hide_second_link=False)
            cfg = _with_auto(_cfg(), max_route_search_steps=1)
            _, ev = _propose(world, cfg)
        spots = [b for b in ev.blind_spots if b.reason_id == "route_search_stopped"]
        self.assertEqual(len(spots), 1)
        self.assertGreaterEqual(spots[0].count or 0, 2)
        declared = [e for e in ev.edges if "declared_fk" in e.sources and e.from_table == "fact"]
        self.assertTrue(declared)
        for e in declared:
            self.assertIn("route_search_stopped", e.corroboration_flags)

    def test_r24_links_with_a_stopped_search_are_not_accepted_and_are_asked_about(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            world = self._world(tmp, hide_second_link=False)
            cfg = _with_auto(_cfg(), max_route_search_steps=1)
            _, ev = _propose(world, cfg)
            html, _js = _report_files(world, cfg, Path(tmp) / "out")
        flagged = [e for e in ev.edges if "route_search_stopped" in e.corroboration_flags]
        self.assertTrue(flagged)
        for e in flagged:
            self.assertFalse(e.accepted)
        asked = {e.rel_id for e in rep.question_edges(ev.edges, _SVC)}
        self.assertTrue({e.rel_id for e in flagged} <= asked)
        self.assertIn(_SVC.get_message("MSG-REP-Q-action-route_search_stopped"), html)

    def test_r24_cap_on_questions_keeps_the_rest_in_the_fold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            world = self._world(tmp, hide_second_link=False)
            cfg = _with_auto(_cfg(), max_route_search_steps=1, max_exception_questions=1)
            _, ev = _propose(world, cfg)
            html, _js = _report_files(world, cfg, Path(tmp) / "out")
        flagged = [e for e in ev.edges if "route_search_stopped" in e.corroboration_flags]
        self.assertGreaterEqual(len(flagged), 2)
        self.assertIn(_SVC.get_message("MSG-REP-Q-more", n=len(rep.question_edges(ev.edges, _SVC)) - 1), html)

    def test_enough_steps_flag_the_conflict_and_raise_no_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            world = self._world(tmp, hide_second_link=False)
            _, ev = _propose(world, _cfg())
        self.assertNotIn("route_search_stopped", {b.reason_id for b in ev.blind_spots})
        fact = [e for e in ev.edges if e.from_table == "fact" and "declared_fk" in e.sources]
        self.assertEqual({e.trust_level for e in fact}, {je.AMBIGUOUS})
        self.assertEqual(len({e.competing_group for e in fact}), 1)

    def test_a_link_with_a_hidden_column_still_takes_part_in_conflict_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            world = self._world(tmp, hide_second_link=True)
            snap, ev = _propose(world, _cfg())
        hub = next(t for t in snap.tables if t.name == "hubmap")
        self.assertTrue(next(c for c in hub.columns if c.name == "mobile_d").sensitive)
        fact = [e for e in ev.edges if e.from_table == "fact" and "declared_fk" in e.sources]
        self.assertTrue(fact)
        self.assertEqual({e.trust_level for e in fact}, {je.AMBIGUOUS})
        self.assertNotIn("mobile_d", repr(ev.model_dump()))  # names and counts only, nothing of the hidden link is shown



if __name__ == "__main__":
    unittest.main()
