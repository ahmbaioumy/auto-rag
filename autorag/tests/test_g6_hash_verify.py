"""WO-G6-DOCS S-B1 Step 0 part (b): failing-first tests for pinned SHA-256 model verification.

Tests:
- Valid manifest + matching model/tokenizer/ONNX SHA-256 hashes pass verification.
- Missing manifest, missing file, tampered ONNX bytes, tampered tokenizer bytes,
  tampered manifest vs pinned expected_hashes, incompatible format/dimension,
  and path traversal inside manifest all refuse with DocRefusal(MSG-DOC-03) and
  never attempt any download.
- Forbidden network clients (huggingface_hub, hf_xet) are absent in the isolated venv.
- Tokenizer.from_pretrained fails closed without sending.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autorag.engine.config import ConfigService
from autorag.engine.doc_ingest import DocRefusal
from autorag.engine import embedding_adapter


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_model_fixture(root: Path, *, dimension: int = 384, model_format: str = "onnx") -> dict[str, str]:
    onnx_bytes = b"fake-onnx-model-bytes-v1"
    tok_bytes = b'{"model": {"type": "WordPiece"}}'
    cfg_bytes = b'{"hidden_size": 384}'
    (root / "model_qint8.onnx").write_bytes(onnx_bytes)
    (root / "tokenizer.json").write_bytes(tok_bytes)
    (root / "config.json").write_bytes(cfg_bytes)
    pins = {
        "model_qint8.onnx": _sha256(onnx_bytes),
        "tokenizer.json": _sha256(tok_bytes),
        "config.json": _sha256(cfg_bytes),
    }
    manifest = {
        "model_file": "model_qint8.onnx",
        "tokenizer_file": "tokenizer.json",
        "format": model_format,
        "dimension": dimension,
        "files": {name: {"sha256": digest, "size": len((root / name).read_bytes())} for name, digest in pins.items()},
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return pins


class TestModelHashVerify(unittest.TestCase):
    def setUp(self) -> None:
        self.svc = ConfigService()

    def test_valid_files_and_pins_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pins = _write_model_fixture(root)
            info = embedding_adapter.verify_model_manifest(
                root, expected_hashes=pins, svc=self.svc
            )
            self.assertEqual(info.model_file, (root / "model_qint8.onnx").resolve())
            self.assertEqual(info.tokenizer_file, (root / "tokenizer.json").resolve())
            self.assertEqual(info.dimension, 384)
            self.assertEqual(info.file_hashes, pins)

    def test_missing_folder_refuses_msg_doc_03(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does_not_exist"
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(missing, svc=self.svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_missing_manifest_refuses_msg_doc_03(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "model_qint8.onnx").write_bytes(b"abc")
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(root, svc=self.svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_missing_onnx_file_refuses_msg_doc_03(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pins = _write_model_fixture(root)
            (root / "model_qint8.onnx").unlink()
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(root, expected_hashes=pins, svc=self.svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_tampered_onnx_file_refuses_msg_doc_03(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pins = _write_model_fixture(root)
            (root / "model_qint8.onnx").write_bytes(b"TAMPERED-onnx-bytes")
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(root, expected_hashes=pins, svc=self.svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_tampered_tokenizer_file_refuses_msg_doc_03(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pins = _write_model_fixture(root)
            (root / "tokenizer.json").write_bytes(b'{"tampered": true}')
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(root, expected_hashes=pins, svc=self.svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_tampered_manifest_against_pinned_hash_refuses_msg_doc_03(self) -> None:
        """A self-consistent tampered manifest + tampered file must still fail against expected_hashes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original_pins = _write_model_fixture(root)
            bad = b"evil-replacement-onnx"
            (root / "model_qint8.onnx").write_bytes(bad)
            manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
            manifest["files"]["model_qint8.onnx"]["sha256"] = _sha256(bad)
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(root, expected_hashes=original_pins, svc=self.svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_incompatible_format_refuses_msg_doc_03(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pins = _write_model_fixture(root, model_format="pytorch")
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(root, expected_hashes=pins, svc=self.svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_incompatible_dimension_refuses_msg_doc_03(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pins = _write_model_fixture(root, dimension=0)
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(root, expected_hashes=pins, svc=self.svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_manifest_path_traversal_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_model_fixture(root)
            manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
            manifest["model_file"] = "../escape.onnx"
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(root, require_trusted_pins=False, svc=self.svc)
            self.assertIn(ctx.exception.message_id, ("MSG-DOC-03", "MSG-DOC-08"))

    def test_no_fallback_download_on_missing_or_tampered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing"
            with mock.patch("urllib.request.urlopen", side_effect=AssertionError("download attempted")):
                with self.assertRaises(DocRefusal) as ctx:
                    embedding_adapter.verify_model_manifest(missing, svc=self.svc)
                self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_isolated_venv_excludes_forbidden_clients_and_from_pretrained_fails_closed(self) -> None:
        venv_py = Path(r"%TEMP%\g6-step0-venv\Scripts\python.exe")
        import os

        py = Path(os.path.expandvars(str(venv_py)))
        if not py.is_file():
            self.skipTest("Isolated venv not present")
        code = (
            "import importlib.util\n"
            "for mod in ('huggingface_hub', 'hf_xet', 'httpx', 'httpcore', 'requests', 'urllib3', 'aiohttp', 'anyio'):\n"
            "    assert importlib.util.find_spec(mod) is None, f'forbidden module present: {mod}'\n"
            "from tokenizers import Tokenizer\n"
            "try:\n"
            "    Tokenizer.from_pretrained('invalid/offline-test-model')\n"
            "    raise SystemExit('from_pretrained unexpectedly succeeded')\n"
            "except Exception as exc:\n"
            "    print('from_pretrained_failed_closed:', type(exc).__name__)\n"
        )
        proc = subprocess.run([str(py), "-B", "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        self.assertIn("from_pretrained_failed_closed:", proc.stdout)


if __name__ == "__main__":
    unittest.main()
