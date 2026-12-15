"""Unit tests for trust-anchored offline manifest, tree-hash & licence verifier."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autorag.tools import manifest as manifest_mod


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


class TestManifestVerifier(unittest.TestCase):
    def _create_fixture(
        self,
        root: Path,
        *,
        pkg_name: str = "psutil",
        licence: str = "BSD-3-Clause",
        extra_fields: dict | None = None,
        include_tree: bool = False,
    ):
        staging = root / "staging"
        staging.mkdir(parents=True, exist_ok=True)
        artifact = staging / f"{pkg_name}.whl"
        content = b"wheel-binary-content-12345"
        artifact.write_bytes(content)

        asset_entry = {
            "asset_id": pkg_name,
            "category": "wheel",
            "entry_type": "file",
            "version": "1.0.0",
            "local_path": f"{pkg_name}.whl",
            "sha256": _sha256_bytes(content),
            "size_bytes": len(content),
            "code_licence": licence,
            "weight_licence": None,
            "source_origin": "https://pypi.org/simple",
        }
        if extra_fields:
            asset_entry.update(extra_fields)
        assets = [asset_entry]

        dll_file = None
        if include_tree:
            dll_dir = staging / "llama_cpp"
            dll_dir.mkdir(parents=True, exist_ok=True)
            dll_file = dll_dir / "llama-server-impl.dll"
            dll_file.write_bytes(b"fake-dll-binary")
            tree_sha, fcount, tbytes = manifest_mod.sha256_directory_tree(dll_dir)
            assets.append(
                {
                    "asset_id": "llama-cpp-runtime-tree",
                    "category": "llm_runtime_tree",
                    "entry_type": "directory_tree",
                    "version": "b13269",
                    "local_path": "llama_cpp",
                    "sha256": tree_sha,
                    "file_count": fcount,
                    "size_bytes": tbytes,
                    "code_licence": "MIT",
                    "weight_licence": None,
                    "source_origin": "https://github.com/ggml-org/llama.cpp",
                }
            )

        manifest_data = {
            "schema_version": 1,
            "generated_utc": "2026-12-15T00:00:00+00:00",
            "assets": assets,
        }
        manifest_path = root / "offline_manifest.json"
        manifest_bytes = (json.dumps(manifest_data, indent=2) + "\n").encode("utf-8")
        manifest_path.write_bytes(manifest_bytes)

        anchor_path = root / "manifest_anchor.sha256"
        anchor_path.write_text(_sha256_bytes(manifest_bytes) + "\n", encoding="utf-8")
        return staging, artifact, dll_file, manifest_path, anchor_path

    def test_positive_manifest_tree_and_anchor_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging, _, _, manifest_path, anchor_path = self._create_fixture(Path(tmp), include_tree=True)
            result = manifest_mod.verify_manifest(manifest_path, anchor_path, staging)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["verified_assets"], 2)

    def test_single_file_one_byte_tamper_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging, artifact, _, manifest_path, anchor_path = self._create_fixture(Path(tmp))
            raw = bytearray(artifact.read_bytes())
            raw[0] ^= 0xFF
            artifact.write_bytes(bytes(raw))
            with self.assertRaises(manifest_mod.ManifestVerificationError) as ctx:
                manifest_mod.verify_manifest(manifest_path, anchor_path, staging)
            self.assertIn("OFF-CHK-006", str(ctx.exception))

    def test_directory_tree_dll_tamper_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging, _, dll_file, manifest_path, anchor_path = self._create_fixture(Path(tmp), include_tree=True)
            raw = bytearray(dll_file.read_bytes())
            raw[0] ^= 0xFF
            dll_file.write_bytes(bytes(raw))
            with self.assertRaises(manifest_mod.ManifestVerificationError) as ctx:
                manifest_mod.verify_manifest(manifest_path, anchor_path, staging)
            self.assertIn("OFF-CHK-006", str(ctx.exception))

    def test_simultaneous_artifact_and_manifest_tamper_rejected_by_anchor(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging, artifact, _, manifest_path, anchor_path = self._create_fixture(Path(tmp))
            tampered = b"tampered-wheel-binary"
            artifact.write_bytes(tampered)
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            data["assets"][0]["sha256"] = _sha256_bytes(tampered)
            data["assets"][0]["size_bytes"] = len(tampered)
            manifest_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

            with self.assertRaises(manifest_mod.ManifestVerificationError) as ctx:
                manifest_mod.verify_manifest(manifest_path, anchor_path, staging)
            self.assertIn("OFF-TAMP-014", str(ctx.exception))

    def test_licence_allow_list_scoped_mpl_lgpl_and_empty_string_rejected(self):
        for lic in ("MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "PSF-2.0"):
            with tempfile.TemporaryDirectory() as tmp:
                staging, _, _, manifest_path, anchor_path = self._create_fixture(Path(tmp), pkg_name="httpx", licence=lic)
                res = manifest_mod.verify_manifest(manifest_path, anchor_path, staging)
                self.assertEqual(res["status"], "PASS")

        # MPL-2.0 allowed ONLY for exact asset names (reject startswith bypass like certifi-evil)
        for allowed_mpl in ("python-build-standalone", "certifi==2026.11.20"):
            with tempfile.TemporaryDirectory() as tmp:
                staging, _, _, manifest_path, anchor_path = self._create_fixture(Path(tmp), pkg_name=allowed_mpl, licence="MPL-2.0")
                res = manifest_mod.verify_manifest(manifest_path, anchor_path, staging)
                self.assertEqual(res["status"], "PASS")

        for disallowed_mpl in ("otherpkg", "certifi-evil==1.0.0", "python-build-standalone-fork"):
            with tempfile.TemporaryDirectory() as tmp:
                staging, _, _, manifest_path, anchor_path = self._create_fixture(Path(tmp), pkg_name=disallowed_mpl, licence="MPL-2.0")
                with self.assertRaises(manifest_mod.ManifestVerificationError):
                    manifest_mod.verify_manifest(manifest_path, anchor_path, staging)

        # LGPL-2.1 allowed ONLY for exact pymssql with strict booleans dynamically_replaceable/dynamic_link/unmodified=True
        with tempfile.TemporaryDirectory() as tmp:
            staging, _, _, manifest_path, anchor_path = self._create_fixture(
                Path(tmp),
                pkg_name="pymssql==2.4.8",
                licence="LGPL-2.1",
                extra_fields={"dynamically_replaceable": True, "dynamic_link": True, "unmodified": True},
            )
            res = manifest_mod.verify_manifest(manifest_path, anchor_path, staging)
            self.assertEqual(res["status"], "PASS")

        # Missing, non-boolean, or False dynamically_replaceable / dynamic_link / unmodified -> FAIL
        bad_lgpl_cases = [
            ("pymssql==2.4.8", {}),
            ("pymssql==2.4.8", {"dynamic_link": True, "unmodified": True}),
            ("pymssql==2.4.8", {"dynamically_replaceable": False, "dynamic_link": True, "unmodified": True}),
            ("pymssql==2.4.8", {"dynamically_replaceable": "true", "dynamic_link": True, "unmodified": True}),
            ("pymssql==2.4.8", {"dynamically_replaceable": 1, "dynamic_link": True, "unmodified": True}),
            ("pymssql==2.4.8", {"dynamically_replaceable": True, "dynamic_link": False, "unmodified": True}),
            ("pymssql==2.4.8", {"dynamically_replaceable": True, "dynamic_link": "true", "unmodified": True}),
            ("pymssql==2.4.8", {"dynamically_replaceable": True, "dynamic_link": 1, "unmodified": True}),
            ("pymssql==2.4.8", {"dynamically_replaceable": True, "dynamic_link": True}),
            ("pymssql==2.4.8", {"dynamically_replaceable": True, "dynamic_link": True, "unmodified": "true"}),
            ("pymssql-evil==1.0.0", {"dynamically_replaceable": True, "dynamic_link": True, "unmodified": True}),
            ("otherpkg==1.0.0", {"dynamically_replaceable": True, "dynamic_link": True, "unmodified": True}),
        ]
        for pkg, fields in bad_lgpl_cases:
            with tempfile.TemporaryDirectory() as tmp:
                staging, _, _, manifest_path, anchor_path = self._create_fixture(
                    Path(tmp), pkg_name=pkg, licence="LGPL-2.1", extra_fields=fields
                )
                with self.assertRaises(manifest_mod.ManifestVerificationError):
                    manifest_mod.verify_manifest(manifest_path, anchor_path, staging)

        # Punctuation-only, unlisted, copyleft, and non-commercial licences rejected
        for bad_lic in ("/", "///", "Unlicense", "GPL-3.0", "AGPL-3.0", "CC-BY-SA-4.0", "Non-Commercial"):
            with tempfile.TemporaryDirectory() as tmp:
                staging, _, _, manifest_path, anchor_path = self._create_fixture(Path(tmp), pkg_name="badpkg", licence=bad_lic)
                with self.assertRaises(manifest_mod.ManifestVerificationError):
                    manifest_mod.verify_manifest(manifest_path, anchor_path, staging)

    def test_dpapi_weight_anchor_verification(self):
        with mock.patch("keyring.get_password", return_value="ABCDEF"):
            self.assertTrue(manifest_mod.verify_dpapi_weight_anchor("svc", "k", "abcdef"))
        with mock.patch("keyring.get_password", return_value="WRONG"):
            with self.assertRaises(manifest_mod.ManifestVerificationError):
                manifest_mod.verify_dpapi_weight_anchor("svc", "k", "abcdef")


if __name__ == "__main__":
    unittest.main()
