"""Unit tests for tools/check_kit.py (date validation & unknown group rejection)."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

_CHECK_KIT_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "AutoRAG_Opus_Handoff"
    / "auto_rag_v6_4_agent_kit"
    / "CX_Knowledge_Assistant_Build_Kit"
    / "tools"
    / "check_kit.py"
)


def _load_check_kit():
    if not _CHECK_KIT_PATH.is_file():
        return None
    spec = importlib.util.spec_from_file_location("check_kit", _CHECK_KIT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class TestCheckKit(unittest.TestCase):
    def test_date_type_validation_accepts_iso_and_rejects_invalid(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        self.assertEqual(ck._validate_declared_type("app.today_override", "2026-11-27", {"type": "date", "default": None}), [])
        self.assertEqual(ck._validate_declared_type("app.today_override", None, {"type": "date", "default": None}), [])
        self.assertTrue(ck._validate_declared_type("app.today_override", "2026-02-30", {"type": "date", "default": None}))
        self.assertTrue(ck._validate_declared_type("app.today_override", "not-a-date", {"type": "date", "default": None}))
        self.assertTrue(ck._validate_declared_type("app.today_override", 20261127, {"type": "date", "default": None}))

    def test_config_key_map_fails_on_unknown_group(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "SAMPLE_CONTRACT.md"
            md.write_text(
                "| Config Key | Status |\n|---|---|\n| `bogus_group.secret_knob` | New |\n",
                encoding="utf-8",
            )
            rows, errs = ck._check_config_key_map_tables([md], {"app", "auth"}, {"app.test_mode", "auth.method"})
            self.assertEqual(rows, 1)
            self.assertEqual(len(errs), 1)
            self.assertIn("unknown config group 'bogus_group'", errs[0])


    def _make_kit(self, tmp: str) -> Path:
        root = Path(tmp) / "CX_Knowledge_Assistant_Build_Kit"
        (root / "docs" / "contracts").mkdir(parents=True)
        return root

    def test_doc_ref_fails_closed_when_group_and_key_unknown(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_kit(tmp)
            (root / "docs" / "ACTIVE.md").write_text("See `ap.test_mod`.\n", encoding="utf-8")
            _rows, checked, _docs, errs = ck._check_doc_group_key_references(
                root, {"app"}, {"app.test_mode"}
            )
            self.assertEqual(checked, 1)
            self.assertEqual(len(errs), 1)
            self.assertIn("unknown config group 'ap'", errs[0])

    def test_doc_ref_ignores_filename_and_accepts_valid_key(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_kit(tmp)
            (root / "docs" / "ACTIVE.md").write_text(
                "Run `check_kit.py`; set `app.test_mode`.\n", encoding="utf-8"
            )
            _rows, checked, _docs, errs = ck._check_doc_group_key_references(
                root, {"app"}, {"app.test_mode"}
            )
            self.assertEqual(checked, 1)
            self.assertEqual(errs, [])

    def test_doc_ref_fails_on_typo_in_real_group(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_kit(tmp)
            (root / "docs" / "ACTIVE.md").write_text("Set `logging.levle`.\n", encoding="utf-8")
            _rows, checked, _docs, errs = ck._check_doc_group_key_references(
                root, {"app", "logging"}, {"app.test_mode", "logging.level"}
            )
            self.assertEqual(checked, 1)
            self.assertEqual(len(errs), 1)
            self.assertIn("unknown config reference 'logging.levle'", errs[0])

    def test_doc_ref_accepts_real_group_key(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_kit(tmp)
            (root / "docs" / "ACTIVE.md").write_text("Set `logging.level`.\n", encoding="utf-8")
            _rows, checked, _docs, errs = ck._check_doc_group_key_references(
                root, {"app", "logging"}, {"app.test_mode", "logging.level"}
            )
            self.assertEqual(checked, 1)
            self.assertEqual(errs, [])

    def test_exact_ignore_may_exempt_real_group(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_kit(tmp)
            (root / "docs" / "ACTIVE.md").write_text("File `auth.notes_file`.\n", encoding="utf-8")
            groups = {"app", "auth"}
            keys = {"app.test_mode", "auth.method"}
            _rows, checked, _docs, errs = ck._check_doc_group_key_references(root, groups, keys)
            self.assertEqual(checked, 1)
            self.assertEqual(len(errs), 1)
            original = ck.IGNORE_CONFIG_REF_RULES
            ck.IGNORE_CONFIG_REF_RULES = original + (("exact", "auth.notes_file", "doc file ref"),)
            try:
                _rows, checked, _docs, errs = ck._check_doc_group_key_references(root, groups, keys)
            finally:
                ck.IGNORE_CONFIG_REF_RULES = original
            self.assertEqual(checked, 0)
            self.assertEqual(errs, [])

    def test_self_check_rejects_prefix_colliding_with_real_group(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        self.assertEqual(
            ck._validate_ignore_rules(
                ck.IGNORE_CONFIG_REF_RULES,
                {"app", "auth", "logging", "diagnosis", "files"},
            ),
            [],
        )
        errs = ck._validate_ignore_rules((("prefix", "logging.", "x"),), {"logging"})
        self.assertEqual(len(errs), 1)
        self.assertIn("overlaps real config group 'logging.'", errs[0])

    def test_doc_ref_ignores_historical_and_legacy_removed(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_kit(tmp)
            (root / "docs" / "KIT_FILE_MAP.md").write_text(
                "| File | A | B | C | D | E | F |\n"
                "|---|---|---|---|---|---|---|\n"
                "| `docs/OLD.md` | a | b | c | d | HISTORICAL | f |\n",
                encoding="utf-8",
            )
            (root / "docs" / "OLD.md").write_text("Old `app.stale_key`.\n", encoding="utf-8")
            (root / "docs" / "ACTIVE.md").write_text(
                "Good `app.test_mode`; removed `evaluation.mapping_accuracy_min_pct`.\n",
                encoding="utf-8",
            )
            _rows, checked, _docs, errs = ck._check_doc_group_key_references(
                root,
                {"app", "evaluation"},
                {"app.test_mode"},
            )
            self.assertEqual(checked, 1)
            self.assertEqual(errs, [])

    def test_g1_pending_keys_oi_01_is_empty(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        self.assertEqual(set(ck.G1_PENDING_KEYS_OI_01), set())

    def test_own10_metadata_required_for_every_schema_key(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        base_spec = {
            "type": "bool",
            "default": False,
            "admin_label": "Test mode",
            "description": "Enable deterministic test mode.",
            "recommended": False,
            "group": "app",
            "tier": "Advanced",
        }
        for missing_field in ("admin_label", "description", "recommended", "group", "tier"):
            with self.subTest(missing_field=missing_field):
                spec = dict(base_spec)
                del spec[missing_field]
                with tempfile.TemporaryDirectory() as tmp:
                    root = self._make_kit(tmp)
                    (root / "config" / "profiles").mkdir(parents=True)
                    import yaml
                    (root / "config" / "config.schema.yaml").write_text(
                        yaml.safe_dump({"app": {"test_mode": spec}}),
                        encoding="utf-8",
                    )
                    (root / "config" / "default.yaml").write_text(
                        yaml.safe_dump({"app": {"test_mode": False}}),
                        encoding="utf-8",
                    )
                    (root / "docs" / "PRD.md").write_text("1 settings (0 locked)\n", encoding="utf-8")
                    (root / "docs" / "OWNER_DECISIONS.md").write_text("1 settings (0 locked)\n", encoding="utf-8")
                    with self.assertRaises(RuntimeError) as ctx:
                        ck.run_checks(root)
                    self.assertIn(missing_field, str(ctx.exception))

    def test_schema_description_check_rejects_internal_ids_and_repeats(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        bad_id = {"app.x": {"admin_label": "X", "description": "Blocked by OFF-HOST-007 rule."}}
        self.assertTrue(ck._check_schema_descriptions(bad_id))
        bad_own = {"app.y": {"admin_label": "Y", "description": "Set per OWN-18."}}
        self.assertTrue(ck._check_schema_descriptions(bad_own))
        for short_id in ("D6", "E4", "C3", "P1"):
            bad_short = {"app.sid": {"admin_label": "S", "description": f"Follows {short_id} rule."}}
            self.assertTrue(ck._check_schema_descriptions(bad_short), f"Should reject {short_id}")
        bad_enum_snake = {
            "sources.sql_driver": {
                "type": "enum",
                "allowed": ["pymssql", "python-tds"],
                "admin_label": "Driver",
                "description": "Use pymssql or python_tds.",
            }
        }
        self.assertTrue(ck._check_schema_descriptions(bad_enum_snake))
        bad_enum_tick = {
            "refresh.sql_stale_behavior": {
                "type": "enum",
                "allowed": ["fail_closed"],
                "admin_label": "Stale policy",
                "description": "Never use `fail_open` here.",
            }
        }
        self.assertTrue(ck._check_schema_descriptions(bad_enum_tick))
        bad_repeat = {"app.z": {"admin_label": "Encrypt files", "description": "Encrypt files."}}
        self.assertTrue(ck._check_schema_descriptions(bad_repeat))
        good = {
            "app.ok": {
                "admin_label": "Encrypt files",
                "description": "Protects temporary files on disk. Keep enabled for company data.",
            }
        }
        self.assertEqual(ck._check_schema_descriptions(good), [])

    def test_list_value_must_stay_inside_allowed_superset(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        spec = {"type": "list[string]", "allowed": ["SUM", "AVG"]}
        self.assertEqual(ck._validate_value("k.f", ["SUM"], spec), [])
        self.assertTrue(ck._validate_value("k.f", ["SUM", "EXEC"], spec))

    def test_kit_manifest_and_schema_valid(self):
        ck = _load_check_kit()
        if ck is None:
            self.skipTest("Kit directory not present in isolated clean-copy")
        schema_path = _CHECK_KIT_PATH.parent.parent / "config" / "config.schema.yaml"
        schema = ck.yaml.safe_load(schema_path.read_text(encoding="utf-8"))
        ret = schema.get("retrieval", {})
        self.assertIn("chunk_max_tokens", ret)
        self.assertIn("chunk_overlap_tokens", ret)
        self.assertIn("parent_max_words", ret)
        self.assertEqual(ret["chunk_max_tokens"]["default"], 128)
        self.assertEqual(ret["chunk_overlap_tokens"]["default"], 16)
        self.assertEqual(ret["parent_max_words"]["default"], 350)


if __name__ == "__main__":
    unittest.main()
