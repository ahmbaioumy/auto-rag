"""Unit tests for trust-anchored offline manifest & licence verifier (WO-G0 Step 4)."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from autorag.tools import manifest as manifest_mod


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


class TestManifestVerifier(unittest.TestCase):
    def _create_fixture(self, root: Path, *, pkg_name: str = "psutil", licence: str = "BSD-3-Clause"):
        staging = root / "staging"
        staging.mkdir(parents=True, exist_ok=True)
        artifact = staging / f"{pkg_name}.whl"
        content = b"wheel-binary-content-12345"
        artifact.write_bytes(content)

        manifest_data = {
            "schema_version": 1,
            "generated_utc": "2026-12-15T00:00:00+00:00",
            "assets": [
                {
                    "asset_id": pkg_name,
                    "category": "wheel",
                    "version": "1.0.0",
                    "local_path": f"{pkg_name}.whl",
                    "sha256": _sha256_bytes(content),
                    "size_bytes": len(content),
                    "code_licence": licence,
                    "weight_licence": None,
                    "source_origin": "https://pypi.org/simple",
                }
            ],
        }
        manifest_path = root / "offline_manifest.json"
        manifest_bytes = (json.dumps(manifest_data, indent=2) + "\n").encode("utf-8")
        manifest_path.write_bytes(manifest_bytes)

        anchor_path = root / "manifest_anchor.sha256"
        anchor_path.write_text(_sha256_bytes(manifest_bytes) + "\n", encoding="utf-8")
        return staging, artifact, manifest_path, anchor_path

    def test_positive_manifest_and_anchor_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging, _, manifest_path, anchor_path = self._create_fixture(Path(tmp))
            result = manifest_mod.verify_manifest(manifest_path, anchor_path, staging)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["verified_assets"], 1)

    def test_single_file_one_byte_tamper_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging, artifact, manifest_path, anchor_path = self._create_fixture(Path(tmp))
            raw = bytearray(artifact.read_bytes())
            raw[0] ^= 0xFF
            artifact.write_bytes(bytes(raw))
            with self.assertRaises(manifest_mod.ManifestVerificationError) as ctx:
                manifest_mod.verify_manifest(manifest_path, anchor_path, staging)
            self.assertIn("OFF-CHK-006", str(ctx.exception))

    def test_simultaneous_artifact_and_manifest_tamper_rejected_by_anchor(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging, artifact, manifest_path, anchor_path = self._create_fixture(Path(tmp))
            tampered = b"tampered-wheel-binary"
            artifact.write_bytes(tampered)
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            data["assets"][0]["sha256"] = _sha256_bytes(tampered)
            data["assets"][0]["size_bytes"] = len(tampered)
            manifest_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

            with self.assertRaises(manifest_mod.ManifestVerificationError) as ctx:
                manifest_mod.verify_manifest(manifest_path, anchor_path, staging)
            self.assertIn("OFF-TAMP-014", str(ctx.exception))

    def test_licence_allow_list_passes_and_rejects(self):
        for lic in ("MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "PSF-2.0", "MPL-2.0"):
            with tempfile.TemporaryDirectory() as tmp:
                staging, _, manifest_path, anchor_path = self._create_fixture(Path(tmp), pkg_name="httpx", licence=lic)
                res = manifest_mod.verify_manifest(manifest_path, anchor_path, staging)
                self.assertEqual(res["status"], "PASS")

        # LGPL-2.1 allowed ONLY for pymssql (D22)
        with tempfile.TemporaryDirectory() as tmp:
            staging, _, manifest_path, anchor_path = self._create_fixture(Path(tmp), pkg_name="pymssql", licence="LGPL-2.1")
            res = manifest_mod.verify_manifest(manifest_path, anchor_path, staging)
            self.assertEqual(res["status"], "PASS")

        with tempfile.TemporaryDirectory() as tmp:
            staging, _, manifest_path, anchor_path = self._create_fixture(Path(tmp), pkg_name="otherpkg", licence="LGPL-2.1")
            with self.assertRaises(manifest_mod.ManifestVerificationError):
                manifest_mod.verify_manifest(manifest_path, anchor_path, staging)

        for bad_lic in ("GPL-3.0", "AGPL-3.0", "CC-BY-SA-4.0", "Non-Commercial"):
            with tempfile.TemporaryDirectory() as tmp:
                staging, _, manifest_path, anchor_path = self._create_fixture(Path(tmp), pkg_name="badpkg", licence=bad_lic)
                with self.assertRaises(manifest_mod.ManifestVerificationError):
                    manifest_mod.verify_manifest(manifest_path, anchor_path, staging)


if __name__ == "__main__":
    unittest.main()
