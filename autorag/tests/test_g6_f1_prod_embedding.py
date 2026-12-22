"""WO-G6-DOCS S-B1 Step 0 FIX1 F1: failing-first tests for production embedding load path."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autorag.engine import doc_index, embedding_adapter
from autorag.engine.config import ConfigService
from autorag.engine.doc_ingest import DocRefusal
from autorag.tests.g6_tokenizer_fixture import ONNX_CI_SKIP_REASON, is_ci, pinned_tokenizer_path

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_real_model_dir() -> Path | None:
    env_dir = os.environ.get("AUTORAG_G6_MODEL_DIR", "").strip()
    if env_dir:
        cand = Path(env_dir)
        if cand.is_dir():
            return cand
    cache = (
        Path(tempfile.gettempdir())
        / "g6-measure"
        / "models_cache"
        / "models--Qdrant--paraphrase-multilingual-MiniLM-L12-v2-onnx-Q"
        / "snapshots"
    )
    if cache.is_dir():
        snaps = sorted(p for p in cache.iterdir() if p.is_dir())
        if snaps:
            return snaps[0]
    return None


class TestF1ProductionEmbeddingLoad(unittest.TestCase):
    def test_load_embedding_provider_requires_trusted_pins(self) -> None:
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            onnx = root / "model_optimized.onnx"
            tok = root / "tokenizer.json"
            onnx.write_bytes(b"fake-onnx")
            tok.write_bytes(b"{}")
            manifest = {
                "model_file": "model_optimized.onnx",
                "tokenizer_file": "tokenizer.json",
                "format": "onnx",
                "dimension": 384,
                "files": {
                    "model_optimized.onnx": {"sha256": _sha256_file(onnx)},
                    "tokenizer.json": {"sha256": _sha256_file(tok)},
                },
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(DocRefusal) as ctx:
                doc_index.load_embedding_provider(root, svc=svc, expected_hashes=None)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_verify_model_manifest_rejects_missing_trusted_pins_by_default(self) -> None:
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            onnx = root / "model_optimized.onnx"
            tok = root / "tokenizer.json"
            onnx.write_bytes(b"fake-onnx")
            tok.write_bytes(b"{}")
            manifest = {
                "model_file": "model_optimized.onnx",
                "tokenizer_file": "tokenizer.json",
                "format": "onnx",
                "dimension": 384,
                "files": {
                    "model_optimized.onnx": {"sha256": _sha256_file(onnx)},
                    "tokenizer.json": {"sha256": _sha256_file(tok)},
                },
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(root, svc=svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_verify_model_manifest_rejects_empty_pins(self) -> None:
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            onnx = root / "model_optimized.onnx"
            tok = root / "tokenizer.json"
            onnx.write_bytes(b"fake-onnx")
            tok.write_bytes(b"{}")
            manifest = {
                "model_file": "model_optimized.onnx",
                "tokenizer_file": "tokenizer.json",
                "format": "onnx",
                "dimension": 384,
                "files": {
                    "model_optimized.onnx": {"sha256": _sha256_file(onnx)},
                    "tokenizer.json": {"sha256": _sha256_file(tok)},
                },
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(root, expected_hashes={}, svc=svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_verify_model_manifest_rejects_partial_pins_missing_model_hash(self) -> None:
        """Tokenizer-only pin set leaves model unpinned and must FAIL closed."""
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            onnx = root / "model_optimized.onnx"
            tok = root / "tokenizer.json"
            onnx.write_bytes(b"fake-onnx")
            tok.write_bytes(b"{}")
            tok_hash = _sha256_file(tok)
            manifest = {
                "model_file": "model_optimized.onnx",
                "tokenizer_file": "tokenizer.json",
                "format": "onnx",
                "dimension": 384,
                "files": {
                    "model_optimized.onnx": {"sha256": _sha256_file(onnx)},
                    "tokenizer.json": {"sha256": tok_hash},
                },
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(
                    root, expected_hashes={"tokenizer.json": tok_hash}, svc=svc
                )
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_verify_model_manifest_rejects_extra_unpinned_file_on_disk(self) -> None:
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            onnx = root / "model_optimized.onnx"
            tok = root / "tokenizer.json"
            extra = root / "extra_unpinned.bin"
            onnx.write_bytes(b"fake-onnx")
            tok.write_bytes(b"{}")
            extra.write_bytes(b"sneaky")
            pins = {
                "model_optimized.onnx": _sha256_file(onnx),
                "tokenizer.json": _sha256_file(tok),
            }
            manifest = {
                "model_file": "model_optimized.onnx",
                "tokenizer_file": "tokenizer.json",
                "format": "onnx",
                "dimension": 384,
                "files": {k: {"sha256": v} for k, v in pins.items()},
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(root, expected_hashes=pins, svc=svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_verify_model_manifest_rejects_missing_pinned_file_on_disk(self) -> None:
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            onnx = root / "model_optimized.onnx"
            tok = root / "tokenizer.json"
            onnx.write_bytes(b"fake-onnx")
            tok.write_bytes(b"{}")
            pins = {
                "model_optimized.onnx": _sha256_file(onnx),
                "tokenizer.json": _sha256_file(tok),
                "missing.json": "0" * 64,
            }
            manifest = {
                "model_file": "model_optimized.onnx",
                "tokenizer_file": "tokenizer.json",
                "format": "onnx",
                "dimension": 384,
                "files": {k: {"sha256": v} for k, v in pins.items()},
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(DocRefusal) as ctx:
                embedding_adapter.verify_model_manifest(root, expected_hashes=pins, svc=svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_real_cold_and_warm_embedding_via_production_entry_point(self) -> None:
        venv_py = Path(tempfile.gettempdir()) / "g6-step0-venv" / "Scripts" / "python.exe"
        model_dir = _find_real_model_dir()
        if not venv_py.is_file() or model_dir is None:
            if is_ci():
                self.skipTest(ONNX_CI_SKIP_REASON)
            self.fail(f"Real ONNX test prerequisites missing locally: venv_py={venv_py} model_dir={model_dir}")

        repo_root = Path(__file__).resolve().parent.parent.parent
        # Copy minimal model metadata + symlink/copy? Use real model files in temp dir with manifest.
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "model"
            stage.mkdir()
            onnx_src = model_dir / "model_optimized.onnx"
            tok_src = pinned_tokenizer_path()
            if not onnx_src.is_file():
                if is_ci():
                    self.skipTest(ONNX_CI_SKIP_REASON)
                self.fail(f"Expected ONNX model missing: {onnx_src}")
            # Hardlink or copy? Copy avoids touching cache metadata; use os.link for speed (same drive)
            onnx_dst = stage / "model_optimized.onnx"
            tok_dst = stage / "tokenizer.json"
            os.link(onnx_src.resolve(), onnx_dst)
            os.link(tok_src.resolve(), tok_dst)
            pins = {
                "model_optimized.onnx": _sha256_file(onnx_dst),
                "tokenizer.json": _sha256_file(tok_dst),
            }
            manifest = {
                "model_file": "model_optimized.onnx",
                "tokenizer_file": "tokenizer.json",
                "format": "onnx",
                "dimension": 384,
                "files": {k: {"sha256": v} for k, v in pins.items()},
            }
            (stage / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            # Run inside isolated venv using PYTHONPATH=repo_root + site-packages from autorag_staging for yaml/pydantic
            staging_sp = Path(r"C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\python\Lib\site-packages")
            code = (
                "import importlib.util, json, math, sys\n"
                "for m in ('huggingface_hub','hf_xet','httpx','httpcore','requests','urllib3','aiohttp','anyio'):\n"
                "    assert importlib.util.find_spec(m) is None, f'venv has forbidden {m}'\n"
                # Pre-load yaml/pydantic from staging then drop staging from sys.path so the real guard checks only the isolated venv.
                f"sys.path.append({str(staging_sp)!r})\n"
                f"sys.path.insert(0, {str(repo_root)!r})\n"
                "from autorag.engine import doc_index, embedding_adapter\n"
                # Warm ConfigService while staging deps are available, then drop staging so the forbidden-client check inspects ONLY the isolated venv.
                "svc = doc_index.ConfigService()\n"
                "svc.engine_setting('embedding_verify', 'forbidden_network_modules')\n"
                f"sys.path.remove({str(staging_sp)!r})\n"
                "import onnxruntime as ort\n"
                "events = []\n"
                "orig_disable = ort.disable_telemetry_events\n"
                "orig_sess = ort.InferenceSession\n"
                "def wrap_disable(): events.append('disable_telemetry_events'); return orig_disable()\n"
                "def wrap_sess(*a, **kw): events.append('InferenceSession'); return orig_sess(*a, **kw)\n"
                "ort.disable_telemetry_events = wrap_disable\n"
                "ort.InferenceSession = wrap_sess\n"
                f"pins = {pins!r}\n"
                f"provider = doc_index.load_embedding_provider({str(stage)!r}, svc=svc, expected_hashes=pins)\n"
                "embedding_adapter.assert_telemetry_disabled_first(events)\n"
                "v1 = provider.embed(['hello local offline retrieval'])\n"
                "v2 = provider.embed(['hello local offline retrieval'])\n"
                "assert provider.dimension == 384\n"
                "assert len(v1) == 1 and len(v1[0]) == 384\n"
                "norm = math.sqrt(sum(x*x for x in v1[0]))\n"
                "assert 0.99 <= norm <= 1.01, f'bad norm {norm}'\n"
                "assert max(abs(a-b) for a,b in zip(v1[0], v2[0])) < 1e-5\n"
                "print(json.dumps({'events': events, 'dim': len(v1[0]), 'norm': round(norm, 6)}))\n"
            )
            proc = subprocess.run([str(venv_py), "-B", "-c", code], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(data["events"], ["disable_telemetry_events", "InferenceSession"])
            self.assertEqual(data["dim"], 384)


class TestStep3DirectRuntimeAndPadFix(unittest.TestCase):
    @staticmethod
    def _minimal_tokenizer_json(*, max_length: int = 128, pad_id: int = 1, pad_token: str = "<pad>", include_limits: bool = True) -> str:
        data: dict[str, object] = {
            "version": "1.0",
            "model": {
                "type": "WordLevel",
                "vocab": {"[UNK]": 0, "<pad>": 1, "<s>": 2, "</s>": 3, "short": 4, "a": 5, "much": 6, "longer": 7, "sentence": 8},
                "unk_token": "[UNK]",
            },
            "pre_tokenizer": {"type": "Whitespace"},
        }
        if include_limits:
            data["truncation"] = {
                "direction": "Right",
                "max_length": max_length,
                "strategy": "LongestFirst",
                "stride": 0,
            }
            data["padding"] = {
                "strategy": "BatchLongest",
                "direction": "Right",
                "pad_to_multiple_of": None,
                "pad_id": pad_id,
                "pad_type_id": 0,
                "pad_token": pad_token,
            }
        return json.dumps(data)

    def test_tokenizers_no_deps_offline_without_hf_hub(self) -> None:
        nodeps_path = _REPO_ROOT / "autorag" / "requirements-nodeps.txt"
        self.assertTrue(nodeps_path.is_file())
        text = nodeps_path.read_text(encoding="utf-8")
        self.assertIn("tokenizers==0.23.3", text)
        self.assertNotIn("huggingface_hub", "\n".join(l for l in text.splitlines() if not l.strip().startswith("#")))

        from tokenizers import Tokenizer

        with tempfile.TemporaryDirectory() as tmp:
            tok_path = Path(tmp) / "tokenizer.json"
            tok_path.write_text(self._minimal_tokenizer_json(), encoding="utf-8")
            tok = Tokenizer.from_file(str(tok_path))
            enc = tok.encode("short sentence")
            self.assertEqual(enc.ids, [4, 8])

    def test_embed_batch_padding_varied_lengths_matches_single_vectors(self) -> None:
        import hashlib
        import numpy as np
        from autorag.engine import embedding_adapter

        class _FakeInp:
            def __init__(self, name: str) -> None:
                self.name = name

        class _FakeSession:
            def get_inputs(self):
                return [_FakeInp("input_ids"), _FakeInp("attention_mask")]

            def run(self, _out, feeds):
                ids = feeds["input_ids"]
                # Deterministic non-trivial hidden state per token id (shape [B, T, 4])
                hidden = np.stack(
                    [
                        (ids + 1).astype(np.float32),
                        ((ids * 2) + 3).astype(np.float32),
                        ((ids % 5) + 1).astype(np.float32),
                        ((ids + 7) * 0.5).astype(np.float32),
                    ],
                    axis=-1,
                )
                return [hidden]

        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "model"
            mdir.mkdir()
            tok_path = mdir / "tokenizer.json"
            tok_path.write_text(self._minimal_tokenizer_json(max_length=128, pad_id=1, pad_token="<pad>"), encoding="utf-8")
            onnx_path = mdir / "model_optimized.onnx"
            onnx_path.write_bytes(b"fake-onnx")
            pins = {
                "tokenizer.json": hashlib.sha256(tok_path.read_bytes()).hexdigest(),
                "model_optimized.onnx": hashlib.sha256(onnx_path.read_bytes()).hexdigest(),
            }
            (mdir / "manifest.json").write_text(
                json.dumps(
                    {
                        "format": "onnx",
                        "dimension": 4,
                        "model_file": "model_optimized.onnx",
                        "tokenizer_file": "tokenizer.json",
                        "files": pins,
                    }
                ),
                encoding="utf-8",
            )
            svc = ConfigService()
            artifacts = embedding_adapter.verify_model_manifest(mdir, expected_hashes=pins, svc=svc)
            with (
                mock.patch.object(embedding_adapter, "check_forbidden_network_clients", return_value=[]),
                mock.patch.object(embedding_adapter, "create_ort_session", return_value=_FakeSession()),
            ):
                adapter = embedding_adapter.load_onnx_adapter(artifacts, svc=svc)

            s_short = "short"
            s_long = "a much longer sentence"
            v_short = adapter.embed([s_short])[0]
            v_long = adapter.embed([s_long])[0]
            v_batch = adapter.embed([s_short, s_long])
            for a, b in zip(v_short, v_batch[0]):
                self.assertAlmostEqual(a, b, places=5)
            for a, b in zip(v_long, v_batch[1]):
                self.assertAlmostEqual(a, b, places=5)

    def test_load_time_truncation_128_from_pinned_tokenizer_json(self) -> None:
        import hashlib
        from autorag.engine import embedding_adapter

        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "model"
            mdir.mkdir()
            tok_path = mdir / "tokenizer.json"
            tok_path.write_text(self._minimal_tokenizer_json(max_length=128, pad_id=1, pad_token="<pad>"), encoding="utf-8")
            onnx_path = mdir / "model_optimized.onnx"
            onnx_path.write_bytes(b"fake-onnx")
            pins = {
                "tokenizer.json": hashlib.sha256(tok_path.read_bytes()).hexdigest(),
                "model_optimized.onnx": hashlib.sha256(onnx_path.read_bytes()).hexdigest(),
            }
            (mdir / "manifest.json").write_text(
                json.dumps(
                    {
                        "format": "onnx",
                        "dimension": 4,
                        "model_file": "model_optimized.onnx",
                        "tokenizer_file": "tokenizer.json",
                        "files": pins,
                    }
                ),
                encoding="utf-8",
            )
            svc = ConfigService()
            artifacts = embedding_adapter.verify_model_manifest(mdir, expected_hashes=pins, svc=svc)
            with (
                mock.patch.object(embedding_adapter, "check_forbidden_network_clients", return_value=[]),
                mock.patch.object(embedding_adapter, "create_ort_session", return_value=mock.MagicMock()),
            ):
                adapter = embedding_adapter.load_onnx_adapter(artifacts, svc=svc)
            self.assertEqual(adapter._max_seq_length, 128)  # noqa: SLF001
            self.assertEqual(adapter._tokenizer.truncation["max_length"], 128)  # noqa: SLF001
            self.assertEqual(adapter._tokenizer.padding["pad_id"], 1)  # noqa: SLF001
            self.assertEqual(adapter._tokenizer.padding["pad_token"], "<pad>")  # noqa: SLF001

            # Missing truncation/padding in pinned tokenizer.json must fail closed with MSG-DOC-03
            tok_path.write_text(self._minimal_tokenizer_json(include_limits=False), encoding="utf-8")
            pins["tokenizer.json"] = hashlib.sha256(tok_path.read_bytes()).hexdigest()
            (mdir / "manifest.json").write_text(
                json.dumps(
                    {
                        "format": "onnx",
                        "dimension": 4,
                        "model_file": "model_optimized.onnx",
                        "tokenizer_file": "tokenizer.json",
                        "files": pins,
                    }
                ),
                encoding="utf-8",
            )
            bad_artifacts = embedding_adapter.verify_model_manifest(mdir, expected_hashes=pins, svc=svc)
            with (
                mock.patch.object(embedding_adapter, "check_forbidden_network_clients", return_value=[]),
                self.assertRaises(embedding_adapter.DocRefusal) as ctx,
            ):
                embedding_adapter.load_onnx_adapter(bad_artifacts, svc=svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def _fake_adapter(self, root: Path, name: str, onnx_bytes: bytes, svc: ConfigService):
        """A real OnnxEmbeddingAdapter (mocked session) over verified artifacts; dimension 4."""
        import numpy as np

        class _FakeInp:
            def __init__(self, n: str) -> None:
                self.name = n

        class _FakeSession:
            def get_inputs(self):
                return [_FakeInp("input_ids"), _FakeInp("attention_mask")]

            def run(self, _out, feeds):
                ids = feeds["input_ids"]
                hidden = np.stack([ids + 1.0, ids * 2.0 + 3.0, ids % 5 + 1.0, ids + 7.0], axis=-1).astype(np.float32)
                return [hidden]

        mdir = root / name
        mdir.mkdir()
        tok_path = mdir / "tokenizer.json"
        tok_path.write_text(self._minimal_tokenizer_json(), encoding="utf-8")
        onnx_path = mdir / "model_optimized.onnx"
        onnx_path.write_bytes(onnx_bytes)
        pins = {
            "tokenizer.json": hashlib.sha256(tok_path.read_bytes()).hexdigest(),
            "model_optimized.onnx": hashlib.sha256(onnx_path.read_bytes()).hexdigest(),
        }
        (mdir / "manifest.json").write_text(
            json.dumps(
                {
                    "format": "onnx",
                    "dimension": 4,
                    "model_file": "model_optimized.onnx",
                    "tokenizer_file": "tokenizer.json",
                    "files": pins,
                }
            ),
            encoding="utf-8",
        )
        artifacts = embedding_adapter.verify_model_manifest(mdir, expected_hashes=pins, svc=svc)
        with (
            mock.patch.object(embedding_adapter, "check_forbidden_network_clients", return_value=[]),
            mock.patch.object(embedding_adapter, "create_ort_session", return_value=_FakeSession()),
        ):
            return embedding_adapter.load_onnx_adapter(artifacts, svc=svc)

    def test_index_and_query_must_use_the_same_model_hash_msg_doc_16(self) -> None:
        """Two real adapters of the same dimension but different model bytes: only the index's own model may query."""
        from autorag.engine import doc_ingest

        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model_a = self._fake_adapter(root, "a", b"fake-onnx-A", svc)
            model_b = self._fake_adapter(root, "b", b"fake-onnx-B", svc)
            self.assertEqual(model_a.dimension, model_b.dimension)
            self.assertRegex(model_a.model_hash, r"^[0-9a-f]{64}$")
            self.assertNotEqual(model_a.model_hash, model_b.model_hash)

            text = "short sentence"
            parent = doc_ingest.ParentPassage(
                parent_id="d1:s:0", doc_id="d1", section_label="S", ordinal=0, text=text,
                allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
            )
            piece = doc_ingest.PieceItem(
                piece_id="d1:s:0#p0", parent_id="d1:s:0", doc_id="d1", ordinal=0, text=text, search_text=text,
                structure="S", token_count=2, allowed_roles=("analyst",), deny_roles=(), admin_only=False,
                authoritative=False, start_offset=0, end_offset=len(text),
            )
            cut = doc_ingest.CutResult(mode="tokens", parents=(parent,), pieces=(piece,), gated_sha256="1" * 64)
            vec = model_a.embed([text])
            analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)

            idx = doc_index.DocIndex(":memory:", svc=svc)
            self.addCleanup(idx.close)
            idx.add_passages_and_pieces(cut, vectors=vec, model_hash=model_a.model_hash)
            self.assertEqual(idx.index_status()["model_hash"], model_a.model_hash)

            self.assertEqual([h.doc_id for h in idx.grouped_search("short", analyst, limit=5, provider=model_a)], ["d1"])

            with mock.patch.object(model_b, "embed", wraps=model_b.embed) as b_embed:
                with self.assertRaises(DocRefusal) as ctx_b:
                    idx.grouped_search("short", analyst, limit=5, provider=model_b)
            self.assertEqual(ctx_b.exception.message_id, "MSG-DOC-16")
            b_embed.assert_not_called()

            # A ready query vector needs its model hash too.
            with self.assertRaises(DocRefusal) as ctx_none:
                idx.grouped_search("short", analyst, limit=5, query_vector=vec[0])
            self.assertEqual(ctx_none.exception.message_id, "MSG-DOC-16")
            with self.assertRaises(DocRefusal) as ctx_other:
                idx.grouped_search("short", analyst, limit=5, query_vector=vec[0], query_model_hash=model_b.model_hash)
            self.assertEqual(ctx_other.exception.message_id, "MSG-DOC-16")
            self.assertEqual(
                [h.doc_id for h in idx.grouped_search(
                    "short", analyst, limit=5, query_vector=vec[0], query_model_hash=model_a.model_hash)],
                ["d1"],
            )

            # A provider without a hash is refused.
            class _NoHashProvider(doc_index.EmbeddingProvider):
                @property
                def dimension(self) -> int:
                    return 4

                def embed(self, texts):
                    return model_a.embed(list(texts))

            with self.assertRaises(DocRefusal) as ctx_nohash:
                idx.grouped_search("short", analyst, limit=5, provider=_NoHashProvider())
            self.assertEqual(ctx_nohash.exception.message_id, "MSG-DOC-16")

            # A tokens index that stored no hash cannot be queried with a vector at all.
            idx_nohash = doc_index.DocIndex(":memory:", svc=svc)
            self.addCleanup(idx_nohash.close)
            # fix 2p: vectors without the hash of their model are refused on WRITE already ...
            with self.assertRaises(DocRefusal) as ctx_add:
                idx_nohash.add_passages_and_pieces(cut, vectors=vec)
            self.assertEqual(ctx_add.exception.message_id, "MSG-DOC-16")
            # ... so a tokens index without a stored hash can only hold pieces without vectors.
            idx_nohash.add_passages_and_pieces(cut)
            with self.assertRaises(DocRefusal) as ctx_stored:
                idx_nohash.grouped_search("short", analyst, limit=5, provider=model_a)
            self.assertEqual(ctx_stored.exception.message_id, "MSG-DOC-16")

    def test_incremental_write_never_mixes_two_models_without_config(self) -> None:
        """Fix 2p (Sol finding 4): two real adapters of the same dimension, `config` omitted on every call."""
        from autorag.engine import doc_ingest

        def tok_cut(doc_id: str, text: str, sha: str) -> doc_ingest.CutResult:
            parent = doc_ingest.ParentPassage(
                parent_id=f"{doc_id}:s:0", doc_id=doc_id, section_label="S", ordinal=0, text=text,
                allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
            )
            piece = doc_ingest.PieceItem(
                piece_id=f"{doc_id}:s:0#p0", parent_id=f"{doc_id}:s:0", doc_id=doc_id, ordinal=0, text=text,
                search_text=text, structure="S", token_count=2, allowed_roles=("analyst",), deny_roles=(),
                admin_only=False, authoritative=False, start_offset=0, end_offset=len(text),
            )
            return doc_ingest.CutResult(mode="tokens", parents=(parent,), pieces=(piece,), gated_sha256=sha)

        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model_a = self._fake_adapter(root, "a", b"fake-onnx-A", svc)
            model_b = self._fake_adapter(root, "b", b"fake-onnx-B", svc)
            self.assertEqual(model_a.dimension, model_b.dimension)
            cut_a = tok_cut("dA", "short sentence", "1" * 64)
            cut_b = tok_cut("dB", "a much longer sentence", "2" * 64)

            idx = doc_index.DocIndex(":memory:", svc=svc)
            self.addCleanup(idx.close)
            idx.add_passages_and_pieces(cut_a, vectors=model_a.embed([cut_a.pieces[0].text]), model_hash=model_a.model_hash)

            def rows() -> list[str]:
                return [str(r[0]) for r in idx._conn.execute("SELECT doc_id FROM doc_vectors ORDER BY doc_id")]  # noqa: SLF001

            # Different model, other document: refused BEFORE any change.
            with self.assertRaises(DocRefusal) as ctx_mix:
                idx.add_passages_and_pieces(
                    cut_b, vectors=model_b.embed([cut_b.pieces[0].text]), model_hash=model_b.model_hash
                )
            self.assertEqual(ctx_mix.exception.message_id, "MSG-DOC-16")
            self.assertEqual(idx.index_status()["model_hash"], model_a.model_hash)
            self.assertEqual(rows(), ["dA"])
            self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001

            # Vectors without a hash: refused.
            with self.assertRaises(DocRefusal) as ctx_nohash:
                idx.add_passages_and_pieces(cut_b, vectors=model_a.embed([cut_b.pieces[0].text]))
            self.assertEqual(ctx_nohash.exception.message_id, "MSG-DOC-16")
            self.assertEqual(rows(), ["dA"])

            # The same model may add more documents.
            idx.add_passages_and_pieces(
                cut_b, vectors=model_a.embed([cut_b.pieces[0].text]), model_hash=model_a.model_hash
            )
            self.assertEqual(rows(), ["dA", "dB"])

            # A tokens index with rows but no stored hash refuses vectors.
            idx_bare = doc_index.DocIndex(":memory:", svc=svc)
            self.addCleanup(idx_bare.close)
            idx_bare.add_passages_and_pieces(cut_a)
            with self.assertRaises(DocRefusal) as ctx_bare:
                idx_bare.add_passages_and_pieces(
                    cut_b, vectors=model_a.embed([cut_b.pieces[0].text]), model_hash=model_a.model_hash
                )
            self.assertEqual(ctx_bare.exception.message_id, "MSG-DOC-16")

            # A full rebuild into the empty shadow index may switch the model.
            idx.rebuild_index_atomic(
                [
                    (cut_a, model_b.embed([cut_a.pieces[0].text]), "a.md", "1" * 64),
                    (cut_b, model_b.embed([cut_b.pieces[0].text]), "b.md", "2" * 64),
                ],
                config=svc.load(),
                start_seq=idx.current_change_seq(),
                model_hash=model_b.model_hash,
            )
            self.assertEqual(idx.index_status()["model_hash"], model_b.model_hash)
            self.assertEqual(rows(), ["dA", "dB"])

    def test_no_fastembed_or_network_clients(self) -> None:
        from autorag.engine import embedding_adapter

        svc = ConfigService()
        forbidden = svc.engine_setting("embedding_verify", "forbidden_network_modules")
        self.assertIn("fastembed", forbidden)
        self.assertIn("huggingface_hub", forbidden)
        with mock.patch.object(embedding_adapter, "check_forbidden_network_clients", return_value=["fastembed"]):
            with self.assertRaises(embedding_adapter.DocRefusal) as ctx:
                embedding_adapter.load_onnx_adapter(mock.MagicMock(), svc=svc)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-09")


if __name__ == "__main__":
    unittest.main()
