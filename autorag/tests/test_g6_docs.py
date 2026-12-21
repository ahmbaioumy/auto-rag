"""WO-G6-DOCS S1-A: plain-text ingestion, chunker, ACL prefilter, FTS5 index, RRF, fail-closed embedding boundary."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from autorag.engine import doc_index, doc_ingest
from autorag.engine.config import ConfigService
from autorag.tests import test_literal_scan

_ENGINE = Path(__file__).resolve().parent.parent / "engine"
_NEW_FILES = ("doc_ingest.py", "doc_index.py")


def _config(tmp: Path, **sections: dict) -> tuple[ConfigService, object]:
    svc = ConfigService()
    if not sections:
        return svc, svc.load()
    path = tmp / "user.yaml"
    path.write_text(yaml.safe_dump(sections), encoding="utf-8")
    svc = ConfigService(user_config_path=path)
    return svc, svc.load()


def _write(tmp: Path, rel: str, body: str | bytes) -> Path:
    path = tmp / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(body, bytes):
        path.write_bytes(body)
    else:
        path.write_text(body, encoding="utf-8")
    return path


class TestChunker(unittest.TestCase):
    def test_offsets_and_stability(self) -> None:
        text = "# Policy\n\nFirst paragraph here.\n\n## Refunds\n\nRefund within thirty days.\n\nSecond refund paragraph."
        a = doc_ingest.chunk_text(text, title="Doc", max_tokens=128, overlap_tokens=0)
        b = doc_ingest.chunk_text(text, title="Doc", max_tokens=128, overlap_tokens=0)
        self.assertEqual(a, b)
        self.assertGreaterEqual(len(a), 2)
        for span in a:
            self.assertEqual(text[span.start : span.end], span.text)
        refund = [s for s in a if "Refund within" in s.text][0]
        self.assertEqual(refund.structure, "Doc > Policy > Refunds")
        self.assertNotIn("Refunds >", refund.text)

    def test_window_split_with_overlap(self) -> None:
        words = [f"w{i}" for i in range(60)]
        text = " ".join(words)
        spans = doc_ingest.chunk_text(text, title="T", max_tokens=20, overlap_tokens=5)
        self.assertGreater(len(spans), 2)
        for span in spans:
            self.assertLessEqual(len(span.text.split()), 20)
            self.assertEqual(text[span.start : span.end], span.text)
        first, second = spans[0].text.split(), spans[1].text.split()
        self.assertEqual(first[-5:], second[:5])
        self.assertEqual(spans[-1].end, len(text))

    def test_overlap_not_smaller_than_size_refused(self) -> None:
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            doc_ingest.chunk_text("a b c", title="T", max_tokens=5, overlap_tokens=5)
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-06")


class TestIngestAndAcl(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def _env(self):
        scopes = [{"folder": "pub", "roles": ["analyst"]}, {"folder": "hr", "roles": ["hr"]}]
        return _config(self.tmp, documents={"folder_scopes": scopes, "authoritative_folder": "pub/official"})

    def test_acl_fields_on_every_chunk_and_default_admin_only(self) -> None:
        svc, cfg = self._env()
        path = _write(self.tmp, "a.md", "# T\n\nalpha beta gamma")
        pub = doc_ingest.ingest_file(path, doc_id="d1", folder="pub/sub", config=cfg, svc=svc)
        self.assertTrue(pub)
        for ch in pub:
            self.assertEqual(ch.allowed_roles, ("analyst",))
            self.assertFalse(ch.admin_only)
        misc = doc_ingest.ingest_file(path, doc_id="d2", folder="misc", config=cfg, svc=svc)
        for ch in misc:
            self.assertTrue(ch.admin_only)
            self.assertEqual(ch.allowed_roles, ())
        auth = doc_ingest.ingest_file(path, doc_id="d3", folder="pub/official", config=cfg, svc=svc)
        self.assertTrue(all(c.authoritative for c in auth))
        self.assertFalse(any(c.authoritative for c in pub))

    def test_acl_filtering_before_ranking(self) -> None:
        svc, cfg = self._env()
        hr = _write(self.tmp, "hr.md", "salary salary salary salary salary bonus")
        pub = _write(self.tmp, "pub.md", "salary policy overview for staff")
        idx = doc_index.DocIndex(":memory:", svc=svc)
        self.addCleanup(idx.close)
        idx.add(doc_ingest.ingest_file(hr, doc_id="hr1", folder="hr", config=cfg, svc=svc))
        idx.add(doc_ingest.ingest_file(pub, doc_id="pub1", folder="pub", config=cfg, svc=svc))
        analyst = doc_index.Principal(user="u1", roles=frozenset({"analyst"}), is_admin=False)
        hits = idx.search("salary", analyst, limit=1)
        self.assertEqual([h.chunk_id.split(":")[0] for h in hits], ["pub1"])
        self.assertEqual(len(idx.search("bonus", analyst, limit=5)), 0)
        admin = doc_index.Principal(user="root", roles=frozenset(), is_admin=True)
        self.assertEqual(idx.search("salary", admin, limit=1)[0].chunk_id.split(":")[0], "hr1")
        nobody = doc_index.Principal(user="x", roles=frozenset(), is_admin=False)
        self.assertEqual(idx.search("salary", nobody, limit=5), [])

    def test_explicit_deny_wins_even_for_admin(self) -> None:
        svc, cfg = self._env()
        path = _write(self.tmp, "d.md", "secret plans")
        idx = doc_index.DocIndex(":memory:", svc=svc)
        self.addCleanup(idx.close)
        idx.add(doc_ingest.ingest_file(path, doc_id="dd", folder="pub", config=cfg, svc=svc, deny_roles=("analyst",)))
        both = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=True)
        self.assertEqual(idx.search("secret", both, limit=5), [])

    def test_masking_before_storage(self) -> None:
        svc, cfg = self._env()
        path = _write(self.tmp, "m.md", "Contact jane.doe@example.com about the refund.")
        chunks = doc_ingest.ingest_file(path, doc_id="m1", folder="pub", config=cfg, svc=svc)
        for ch in chunks:
            self.assertNotIn("jane.doe@example.com", ch.text)
            self.assertNotIn("jane.doe", ch.search_text)
        idx = doc_index.DocIndex(":memory:", svc=svc)
        self.addCleanup(idx.close)
        idx.add(chunks)
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)
        self.assertEqual(idx.search("jane", analyst, limit=5), [])
        self.assertTrue(idx.search("refund", analyst, limit=5))

    def test_masking_off_keeps_original(self) -> None:
        svc, cfg = _config(self.tmp, privacy={"mask_customer_data": False})
        path = _write(self.tmp, "m.md", "Contact jane.doe@example.com now.")
        chunks = doc_ingest.ingest_file(path, doc_id="m2", folder="x", config=cfg, svc=svc)
        self.assertIn("jane.doe@example.com", chunks[0].text)


class TestIndexRanking(unittest.TestCase):
    def test_fts_ranking_and_arabic_digits(self) -> None:
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            svc, cfg = _config(tmp, documents={"folder_scopes": [{"folder": "p", "roles": ["r"]}]})
            idx = doc_index.DocIndex(":memory:", svc=svc)
            self.addCleanup(idx.close)
            for name, body in (
                ("one", "invoice once and lots of other filler words around it"),
                ("two", "invoice invoice invoice overdue"),
                ("three", "nothing relevant here at all"),
                ("four", "revenue for \u0662\u0660\u0662\u0664 was high"),
            ):
                p = _write(tmp, f"{name}.md", body)
                idx.add(doc_ingest.ingest_file(p, doc_id=name, folder="p", config=cfg, svc=svc))
            user = doc_index.Principal(user="u", roles=frozenset({"r"}), is_admin=False)
            hits = idx.search("invoice", user, limit=5)
            self.assertEqual([h.chunk_id.split(":")[0] for h in hits], ["two", "one"])
            self.assertEqual([h.rank for h in hits], [1, 2])
            self.assertGreaterEqual(hits[0].score, hits[1].score)
            digits = idx.search("2024", user, limit=5)
            self.assertEqual([h.chunk_id.split(":")[0] for h in digits], ["four"])
            self.assertIn("\u0662\u0660\u0662\u0664", idx.chunk_text(digits[0].chunk_id))
            self.assertEqual(idx.search('invoice" OR ("', user, limit=5)[0].chunk_id.split(":")[0], "two")
            self.assertEqual(idx.search("   ", user, limit=5), [])

    def test_fts5_unavailable_fails_closed(self) -> None:
        with mock.patch.object(doc_index, "_fts5_available", return_value=False):
            with self.assertRaises(doc_ingest.DocRefusal) as ctx:
                doc_index.DocIndex(":memory:")
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-07")


class TestRrf(unittest.TestCase):
    def test_hand_computed_example(self) -> None:
        fused = doc_index.rrf_fuse([["a", "b", "c"], ["b", "c", "d"]], k=1)
        self.assertEqual([i for i, _ in fused], ["b", "c", "a", "d"])
        scores = dict(fused)
        self.assertAlmostEqual(scores["a"], 1 / 2)
        self.assertAlmostEqual(scores["b"], 1 / 3 + 1 / 2)
        self.assertAlmostEqual(scores["c"], 1 / 4 + 1 / 3)
        self.assertAlmostEqual(scores["d"], 1 / 4)

    def test_tie_is_stable_and_empty_ok(self) -> None:
        self.assertEqual([i for i, _ in doc_index.rrf_fuse([["x"], ["y"]], k=60)], ["x", "y"])
        self.assertEqual(doc_index.rrf_fuse([], k=60), [])


class TestEmbeddingBoundary(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_interface_is_abstract(self) -> None:
        with self.assertRaises(TypeError):
            doc_index.EmbeddingProvider()  # type: ignore[abstract]

    def test_missing_folder_refused(self) -> None:
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            doc_index.load_embedding_provider(self.tmp / "nope")
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_empty_folder_refused(self) -> None:
        (self.tmp / "emb").mkdir()
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            doc_index.load_embedding_provider(self.tmp / "emb")
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_present_files_still_refused_no_engine(self) -> None:
        emb = self.tmp / "emb"
        emb.mkdir()
        (emb / "manifest.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            doc_index.load_embedding_provider(emb)
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-09")

    def test_web_and_network_paths_rejected(self) -> None:
        for bad in ("https://host/model", "\\\\server\\share\\model", "//server/share"):
            with self.assertRaises(doc_ingest.DocRefusal) as ctx:
                doc_index.load_embedding_provider(bad)
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-08")


class TestRefusals(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_unsupported_and_image_files(self) -> None:
        svc, cfg = _config(self.tmp)
        pdf = _write(self.tmp, "a.pdf", b"%PDF-1.4")
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            doc_ingest.ingest_file(pdf, doc_id="x", folder="f", config=cfg, svc=svc)
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-01")
        png = _write(self.tmp, "scan.PNG", b"\x89PNG")
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            doc_ingest.ingest_file(png, doc_id="x", folder="f", config=cfg, svc=svc)
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-02")
        self.assertIn("OCR", str(ctx.exception))

    def test_too_large_and_undecodable(self) -> None:
        svc, cfg = _config(self.tmp, documents={"max_file_mb": 1})
        big = _write(self.tmp, "big.txt", b"a" * (1048576 + 1))
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            doc_ingest.ingest_file(big, doc_id="x", folder="f", config=cfg, svc=svc)
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-04")
        bad = _write(self.tmp, "bad.txt", b"\xff\xfe\x00\x80\x81")
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            doc_ingest.ingest_file(bad, doc_id="x", folder="f", config=cfg, svc=svc)
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-05")

    def test_deferred_settings_cannot_be_enabled(self) -> None:
        for section, key in (("documents", "ocr_enabled"), ("documents", "extract_rules"), ("retrieval", "contextual_prefix")):
            with self.assertRaises(Exception) as ctx:
                _config(self.tmp, **{section: {key: True}})
            self.assertIn(f"{section}.{key}", str(ctx.exception))
        _, cfg = _config(self.tmp)
        self.assertEqual(cfg.get("retrieval.embedding_model_path"), "models/embedding")
        self.assertFalse(cfg.get("documents.ocr_enabled"))


class TestLiteralScanCoversNewFiles(unittest.TestCase):
    def test_new_files_exist_and_are_clean(self) -> None:
        scanned = {p.name for p in _ENGINE.glob("*.py")}
        for name in _NEW_FILES:
            self.assertIn(name, scanned)
            self.assertEqual(test_literal_scan.scan_python_file(_ENGINE / name), [], name)


if __name__ == "__main__":
    unittest.main()
