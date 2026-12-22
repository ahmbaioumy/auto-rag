"""WO-G6-DOCS S-B1 Step 0 part (a): failing-first tests for the shared path ALLOW validator.

Covers all 14 existing schema path keys + canonical retrieval.embedding_model_path:
- Lexical rejection BEFORE any filesystem access (UNC, URL, device/NT namespaces,
  mixed separators, drive-relative, ADS, NUL), in both slash directions.
- Metadata checks: local fixed drive only (except backup.folder per OD-06),
  no symlink/junction/reparse points, strict containment for relative paths.
- Path classification inventory: backup.folder is the ONLY LAN-allowed key;
  document folders are local-only; nested documents.folder_scopes[].folder validated.
- knowledge.embedding_model_path retired with migration; conflict fails closed.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autorag.engine import config as config_mod
from autorag.engine.config import ConfigError, ConfigService
from autorag.engine import path_allow


EXPECTED_LOCAL_ONLY_KEYS = {
    "sources.documents_watch_folder",
    "documents.authoritative_folder",
    "documents.folder_scopes[].folder",
    "auto_build.report_sql_folder",
    "knowledge.domain_packs_folder",
    "knowledge.embedding_model_path",
    "knowledge.store_folder",
    "model.model_file",
    "model.prompts_folder",
    "retrieval.rerank_model_path",
    "temp_files.folder",
    "logging.folder",
    "discovery.output_dir",
    "retrieval.embedding_model_path",
}
EXPECTED_LAN_ALLOWED_KEYS = {"backup.folder"}


class TestPathAllowLexicalRejection(unittest.TestCase):
    """Every named forbidden form, both slash directions, rejected before any filesystem call."""

    BAD_CASES = [
        # UNC (both slash directions + mixed)
        ("unc_backslash", r"\\srv\share\m"),
        ("unc_slash", "//srv/share/m"),
        ("unc_mixed_1", r"/\srv\share"),
        ("unc_mixed_2", r"\/srv/share"),
        # URL (both slash directions)
        ("url_https_slash", "https://host/m"),
        ("url_https_backslash", r"https:\\host\m"),
        ("url_http_slash", "http://host/m"),
        ("url_http_backslash", r"http:\\host\m"),
        ("url_file_slash", "file:///C:/x"),
        ("url_file_backslash", r"file:\\\C:\x"),
        ("url_ftp_slash", "ftp://host/m"),
        ("url_ftp_backslash", r"ftp:\\host\m"),
        # Device / NT namespaces (both slash directions)
        ("dev_dot_backslash", r"\\.\C:\x"),
        ("dev_dot_slash", "//./C:/x"),
        ("dev_q_backslash", r"\\?\C:\x"),
        ("dev_q_slash", "//?/C:/x"),
        ("dev_q_unc_backslash", r"\\?\UNC\srv\s"),
        ("dev_q_unc_slash", "//?/UNC/srv/s"),
        ("nt_qq_backslash", r"\??\C:\x"),
        ("nt_qq_slash", "/??/C:/x"),
        ("nt_device_backslash", r"\Device\HarddiskVolume1\x"),
        ("nt_device_slash", "/Device/HarddiskVolume1/x"),
        # Mixed separators
        ("mixed_abs_1", r"C:\a/b"),
        ("mixed_abs_2", r"C:/a\b"),
        ("mixed_rel_1", r"models\sub/m"),
        ("mixed_rel_2", r"models/sub\m"),
        # Drive-relative (both slash directions)
        ("drive_rel_bare", "C:foo"),
        ("drive_rel_backslash", r"C:foo\bar"),
        ("drive_rel_slash", "c:foo/bar"),
        ("drive_rel_upper", "D:models"),
        # ADS (Alternate Data Streams, both slash directions)
        ("ads_rel_plain", "file.txt:stream"),
        ("ads_abs_backslash", r"C:\dir\file.txt:Zone.Identifier"),
        ("ads_abs_slash", "C:/dir/file.txt:stream"),
        ("ads_rel_slash", "models/a:b"),
        ("ads_rel_backslash", r"dir\sub:hidden"),
        # Embedded NUL
        ("nul_slash", "models/a\x00b"),
        ("nul_backslash", "models\\a\x00b"),
    ]

    def test_lexical_rejects_all_forms_without_touching_filesystem(self) -> None:
        # F5: NO warm-up call! Brand-new ConfigService + cold lexical rejection must touch ZERO files.
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for label, raw in self.BAD_CASES:
                with self.subTest(case=label, raw=raw):
                    def _boom(*_a, **_kw):
                        raise AssertionError(f"Filesystem accessed for rejected lexical path {label}: {raw!r}")

                    with (
                        mock.patch("os.stat", side_effect=_boom),
                        mock.patch("os.lstat", side_effect=_boom),
                        mock.patch("os.path.exists", side_effect=_boom),
                        mock.patch("pathlib.Path.exists", side_effect=_boom),
                        mock.patch("pathlib.Path.resolve", side_effect=_boom),
                    ):
                        with self.assertRaises(path_allow.PathRejectedError) as ctx:
                            path_allow.validate_path(raw, base=base, allow_lan=False, svc=svc)
                        self.assertTrue(ctx.exception.reason)

    def test_backup_folder_still_rejects_url_device_mixed_ads_driverel(self) -> None:
        """Even the LAN-allowed backup.folder ONLY relaxes UNC / remote drive, never URL/NT/mixed/ADS/drive-rel."""
        svc = ConfigService()
        non_unc_bad = [
            (lbl, raw) for lbl, raw in self.BAD_CASES if not lbl.startswith("unc_")
        ]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for label, raw in non_unc_bad:
                with self.subTest(case=label, raw=raw):
                    with self.assertRaises(path_allow.PathRejectedError):
                        path_allow.validate_path(raw, base=base, allow_lan=True, svc=svc)


class TestPathAllowFilesystemAndDriveChecks(unittest.TestCase):
    def test_accepts_local_relative_and_absolute_paths(self) -> None:
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            sub = base / "models" / "embedding"
            sub.mkdir(parents=True)
            r1 = path_allow.validate_path("models/embedding", base=base, allow_lan=False, svc=svc)
            r2 = path_allow.validate_path(r"models\embedding", base=base, allow_lan=False, svc=svc)
            r3 = path_allow.validate_path(str(sub), base=base, allow_lan=False, svc=svc)
            self.assertEqual(r1, sub.resolve())
            self.assertEqual(r2, sub.resolve())
            self.assertEqual(r3, sub.resolve())

    def test_relative_containment_escape_rejected(self) -> None:
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "app"
            base.mkdir()
            for raw in ("../outside", r"..\outside", "sub/../../outside", r"sub\..\..\outside"):
                with self.subTest(raw=raw):
                    with self.assertRaises(path_allow.PathRejectedError) as ctx:
                        path_allow.validate_path(raw, base=base, allow_lan=False, svc=svc)
                    self.assertEqual(ctx.exception.reason, "escapes_base")

    def test_mapped_network_drive_rejected_unless_lan_allowed(self) -> None:
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            # DRIVE_REMOTE = 4 on Windows
            with mock.patch.object(path_allow, "_get_drive_type", return_value=4):
                with self.assertRaises(path_allow.PathRejectedError) as ctx:
                    path_allow.validate_path("models/embedding", base=base, allow_lan=False, svc=svc)
                self.assertEqual(ctx.exception.reason, "non_local_drive")
                # backup.folder (allow_lan=True) accepts remote drive / UNC
                ok = path_allow.validate_path("backups", base=base, allow_lan=True, svc=svc)
                self.assertEqual(ok, (base / "backups").resolve())

    def test_backup_folder_accepts_unc_path(self) -> None:
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            # Must NOT reject lexically for allow_lan=True
            res_bs = path_allow.validate_path(r"\\srv\backup\autorag", base=base, allow_lan=True, svc=svc)
            res_fs = path_allow.validate_path("//srv/backup/autorag", base=base, allow_lan=True, svc=svc)
            self.assertIsInstance(res_bs, Path)
            self.assertIsInstance(res_fs, Path)

    def test_junction_rejected(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows junction test")
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "app"
            outside = root / "outside"
            app.mkdir()
            outside.mkdir()
            junc = app / "link_dir"
            proc = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(junc), str(outside)],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                self.skipTest(f"mklink /J unavailable: {proc.stderr.strip()}")
            try:
                with self.assertRaises(path_allow.PathRejectedError) as ctx:
                    path_allow.validate_path("link_dir", base=app, allow_lan=False, svc=svc)
                self.assertEqual(ctx.exception.reason, "reparse_point")
                with self.assertRaises(path_allow.PathRejectedError) as ctx2:
                    path_allow.validate_path(str(junc), base=app, allow_lan=False, svc=svc)
                self.assertEqual(ctx2.exception.reason, "reparse_point")
            finally:
                if junc.exists():
                    os.rmdir(junc)


class TestPathClassificationAndMigration(unittest.TestCase):
    def test_all_15_path_keys_classified_and_only_backup_is_lan(self) -> None:
        svc = ConfigService()
        local_keys = set(svc.engine_setting("config_guards", "local_only_path_keys"))
        lan_keys = set(svc.engine_setting("config_guards", "lan_allowed_path_keys"))
        self.assertEqual(local_keys, EXPECTED_LOCAL_ONLY_KEYS)
        self.assertEqual(lan_keys, EXPECTED_LAN_ALLOWED_KEYS)
        self.assertFalse(local_keys & lan_keys)

    def test_document_folders_reject_unc_in_config_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for key, value in [
                ("sources.documents_watch_folder", r"\\srv\docs"),
                ("documents.authoritative_folder", "//srv/auth"),
                ("documents.folder_scopes", [{"folder": r"\\srv\hr", "roles": ["hr"]}]),
            ]:
                with self.subTest(key=key):
                    grp, kk = key.split(".", 1)
                    target = Path(tmp) / f"{grp}_{kk}.yaml"
                    import yaml
                    target.write_text(yaml.safe_dump({grp: {kk: value}}), encoding="utf-8")
                    with self.assertRaises(ConfigError):
                        ConfigService(user_config_path=target).load()

    def test_backup_folder_allows_unc_in_config_service(self) -> None:
        import yaml
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            target.write_text(yaml.safe_dump({"backup": {"folder": r"\\srv\backups\autorag"}}), encoding="utf-8")
            cfg = ConfigService(user_config_path=target).load()
            self.assertEqual(cfg.get("backup.folder"), r"\\srv\backups\autorag")

    def test_retired_knowledge_embedding_path_migrates_when_only_old_set(self) -> None:
        import yaml
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            target.write_text(
                yaml.safe_dump({"knowledge": {"embedding_model_path": "models/legacy_embed"}}),
                encoding="utf-8",
            )
            cfg = ConfigService(user_config_path=target).load()
            self.assertEqual(cfg.get("retrieval.embedding_model_path"), "models/legacy_embed")

    def test_retired_knowledge_embedding_path_conflict_fails_closed(self) -> None:
        import yaml
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            target.write_text(
                yaml.safe_dump(
                    {
                        "knowledge": {"embedding_model_path": "models/old"},
                        "retrieval": {"embedding_model_path": "models/new"},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                ConfigService(user_config_path=target).load()

    def test_retired_knowledge_embedding_path_same_value_allowed(self) -> None:
        import yaml
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            target.write_text(
                yaml.safe_dump(
                    {
                        "knowledge": {"embedding_model_path": "models/same"},
                        "retrieval": {"embedding_model_path": "models/same"},
                    }
                ),
                encoding="utf-8",
            )
            cfg = ConfigService(user_config_path=target).load()
            self.assertEqual(cfg.get("retrieval.embedding_model_path"), "models/same")

    def test_msg_doc_08_names_refused_setting_all_callers(self) -> None:
        import yaml
        from autorag.engine import doc_index, embedding_adapter
        from autorag.engine.doc_ingest import DocRefusal

        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            bad_docs_cfg = Path(tmp) / "docs_bad.yaml"
            bad_docs_cfg.write_text(
                yaml.safe_dump({"sources": {"documents_watch_folder": r"\\srv\docs"}}),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError) as ctx1:
                ConfigService(user_config_path=bad_docs_cfg).load()
            self.assertNotIn("embedding model folder", str(ctx1.exception).lower())
            self.assertIn("documents", str(ctx1.exception).lower())

            with self.assertRaises(DocRefusal) as ctx2:
                doc_index.load_embedding_provider(r"\\srv\bad_model", expected_hashes={}, svc=svc)
            self.assertEqual(ctx2.exception.message_id, "MSG-DOC-08")
            self.assertIn("embedding model folder", str(ctx2.exception).lower())

            with self.assertRaises(DocRefusal) as ctx3:
                embedding_adapter.verify_model_manifest(r"\\srv\bad_model", expected_hashes={}, svc=svc)
            self.assertEqual(ctx3.exception.message_id, "MSG-DOC-08")
            self.assertIn("embedding model folder", str(ctx3.exception).lower())


if __name__ == "__main__":
    unittest.main()
