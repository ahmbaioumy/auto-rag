"""WO-G6-DOCS S1-A: plain-text ingestion, chunker, ACL prefilter, FTS5 index, RRF, fail-closed embedding boundary."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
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


class _RecordingGate:
    """Test-only recording gate that replaces a planted secret with '[hidden]' (never an identity pass-through)."""

    def __init__(self, secret: str = "__PLANTED_SECRET__") -> None:
        self.secret = secret
        self.seen_texts: list[str] = []

    def __call__(self, text: str) -> str:
        self.seen_texts.append(text)
        return text.replace(self.secret, "[hidden]")


def _gate_doc(doc: doc_ingest.ExtractedDocument, *, svc: ConfigService, secret: str = "__PLANTED_SECRET__") -> doc_ingest.GatedDocument:
    return doc_ingest.gate_extracted_document(doc, gate=_RecordingGate(secret=secret), svc=svc)


class TestChunker(unittest.TestCase):
    def test_canonical_line_boundaries_cover_all_splitlines_separators(self) -> None:
        svc = ConfigService()
        for separator in ("\n", "\r", "\r\n", "\v", "\x0b", "\u2028", "\u2029"):
            text = f"head{separator}row"
            self.assertEqual(doc_ingest._line_count(text), 2)
            self.assertEqual(
                doc_ingest._line_regions_to_offsets(text, ((0, 1, 2),), svc),
                ((0, len(f"head{separator}"), len(text)),),
            )

    def test_real_masking_preserves_cells_for_two_hundred_seeded_tables(self) -> None:
        import random
        from autorag.engine.sensitive import build_policy

        svc = ConfigService()
        policy = build_policy(svc.load(), svc)
        rng = random.Random(6_202_312_23)
        mask_token = str(svc.engine_setting("discovery_catalog", "mask_token"))
        for table_index in range(200):
            row_count = rng.randint(2, 5)
            col_count = rng.randint(2, 5)
            original_rows = [[f"v{table_index}_{r}_{c}" for c in range(col_count)] for r in range(row_count)]
            original_rows[0] = [f"Head{c}" for c in range(col_count)]
            touched: set[tuple[int, int]] = set()
            if rng.random() < 0.7:
                row_index = rng.randrange(1, row_count)
                col_index = rng.randrange(col_count - 1)
                original_rows[row_index][col_index] = "+971"
                original_rows[row_index][col_index + 1] = "501234567"
                touched.update(((row_index, col_index), (row_index, col_index + 1)))
            elif rng.random() < 0.5:
                row_index = rng.randrange(1, row_count)
                col_index = rng.randrange(col_count)
                original_rows[row_index][col_index] = "+971501234567"
            text = "\n".join("\t".join(row) for row in original_rows)
            doc = doc_ingest.ExtractedDocument(
                source_path=Path(f"table-{table_index}.txt"), format_name="xlsx",
                sections=(doc_ingest.ExtractedSection("S", text, table_regions_lines=((0, 1, row_count),)),),
                text=text, raw_sha256="p" * 64,
            )
            gated = doc_ingest.gate_extracted_document(doc, gate=policy.mask_text, svc=svc).sections[0].text
            gated_rows = [line.split("\t") for line in gated.splitlines()]
            self.assertEqual([len(row) for row in gated_rows], [col_count] * row_count)
            for row_index, row in enumerate(original_rows):
                for col_index, cell in enumerate(row):
                    expected = mask_token if (row_index, col_index) in touched else policy.mask_text(cell)
                    self.assertEqual(gated_rows[row_index][col_index], expected)

    def test_table_gate_repairs_masking_that_changes_line_count(self) -> None:
        from autorag.engine.sensitive import build_policy

        svc = ConfigService()
        policy = build_policy(svc.load(), svc)
        across_line = "+1 (234)\n567-8901"
        across_cell = "+1 (234)\t567-8901"
        self.assertNotIn("+1", policy.mask_text(across_line))
        # Fix 2r follow-up: phone_plus crosses a tab again (prose / one SQL value), as on 3913cfd: Luna's assert restored.
        self.assertNotIn("+1", policy.mask_text(across_cell))
        text = "Phone\n" + across_line
        doc = doc_ingest.ExtractedDocument(
            source_path=Path("masked-table.txt"), format_name="txt",
            sections=(doc_ingest.ExtractedSection("S", text, table_regions_lines=((0, 2, 3),)),),
            text=text, raw_sha256="m" * 64,
        )
        gated_text = doc_ingest.gate_extracted_document(doc, gate=policy.mask_text, svc=svc).sections[0].text
        self.assertEqual(doc_ingest._line_count(gated_text), doc_ingest._line_count(text))
        # Fix 2r rule 2: table lines are masked row by row, no match runs over a row border; each half alone is no
        # number (old: "Phone\n[hidden]\n[hidden]"). Accepted by the PM, see BL-G6-13.
        self.assertEqual(gated_text, text)
        with self.assertRaises(doc_ingest.DocRefusal) as invalid_ctx:
            doc_ingest._line_regions_to_offsets("head\nrow", ((0, 1, 3),), svc)
        self.assertEqual(invalid_ctx.exception.message_id, "MSG-DOC-06")

    def test_real_sensitive_patterns_cannot_cross_markdown_pipe_cells(self) -> None:
        from autorag.engine.sensitive import build_policy

        svc = ConfigService()
        policy = build_policy(svc.load(), svc)
        text = "| Dial | Subscriber |\n| +971 | 501234567 |"
        masked = policy.mask_text(text)
        self.assertIn("+971", masked)
        self.assertIn("[hidden]", masked)
        self.assertEqual(masked.count("|"), text.count("|"))
        self.assertEqual(doc_ingest._line_count(masked), doc_ingest._line_count(text))

    def test_prose_visible_and_hidden_prefix_render_identically(self) -> None:
        text = " ".join(f"w{i}" for i in range(32)) + " needle"
        needle = text.index("needle")
        visible = doc_index._render_parent_ranges(text, [(needle, len(text))], [(needle, len(text))], [], [], (), "\n[...]\n")
        hidden_prefix = doc_index._render_parent_ranges(
            text, [(needle, len(text))], [(needle, len(text))], [(0, needle)], [], (), "\n[...]\n"
        )
        self.assertEqual(visible, "needle")
        self.assertEqual(hidden_prefix, visible)

    def test_extend_ranges_keeps_head_and_full_matching_rows(self) -> None:
        text = "note\n| Region | Value |\n| North | 1 |\n| South | 2 |\ntrailer"
        header_end = len("note\n| Region | Value |")
        region = (0, header_end, len(text) - len("trailer"))
        start = text.index("South") + 1
        ranges = doc_index.extend_ranges_to_rows(text, [(start, start + 2)], [region])
        rendered = "".join(text[a:b] for a, b in ranges)
        self.assertIn("note\n| Region | Value |", rendered)
        self.assertIn("| South | 2 |", rendered)
        self.assertNotIn("| North | 1 |", rendered)

    def test_expansion_then_rights_subtraction_hides_header_and_row_canaries(self) -> None:
        text = "SECRET_HEAD | Value |\n| safe | 110 |\n| HIDDEN_ROW | 999 |"
        region = (0, len("SECRET_HEAD | Value |"), len(text))
        start = text.index("110")
        expanded = doc_index.extend_ranges_to_rows(text, [(start, start + 3)], [region])
        hidden = [(0, region[1]), (text.index("HIDDEN_ROW"), len(text))]
        visible = doc_index._subtract_intervals(expanded, hidden)
        output = doc_index._render_parent_ranges(text, expanded, visible, hidden, [region], (), "\n[...]\n")
        self.assertIn("110", output)
        self.assertNotIn("SECRET_HEAD", output)
        self.assertNotIn("HIDDEN_ROW", output)
        self.assertTrue(output.startswith("\n[...]\n"))

    def test_table_line_regions_stop_at_blank_and_ignore_fences(self) -> None:
        svc = ConfigService()
        text = "before\n| A | B |\n| 1 | 2 |\n\n```md\n| fake | row |\n```\n| C | D |\n| 3 | 4 |"
        regions = doc_ingest._table_line_regions(text, svc)
        self.assertEqual(len(regions), 2)
        self.assertEqual(text[regions[0][0]:regions[0][2]], "before\n| A | B |\n| 1 | 2 |\n")
        self.assertEqual(text[regions[1][0]:regions[1][2]], "| C | D |\n| 3 | 4 |")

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
    def test_table_context_keeps_piece_rights_for_users_and_admin(self) -> None:
        svc = ConfigService()
        cfg = svc.load()
        idx = doc_index.DocIndex(":memory:", svc=svc)
        self.addCleanup(idx.close)
        text = "Intro line\nSECRET_HEAD | Value\nR10 | 110\nHIDDEN_NEIGHBOR | 999\nR11 | 111"
        table_start = text.index("SECRET_HEAD")
        head_end = text.index("\n", table_start)
        row1_start = head_end + 1
        row1_end = text.index("\n", row1_start)
        row2_start = row1_end + 1
        row2_end = text.index("\n", row2_start)
        row3_start = row2_end + 1
        pieces = []
        for i, (start, end, role) in enumerate(
            ((0, table_start, "analyst"), (table_start, head_end, "hr"), (row1_start, row1_end, "analyst"), (row2_start, row2_end, "hr"), (row3_start, len(text), "analyst"))
        ):
            body = text[start:end]
            pieces.append(doc_ingest.PieceItem(
                piece_id=f"rights:s:0#p{i}", parent_id="rights:s:0", doc_id="rights", ordinal=i,
                text=body, search_text=body, structure="S", token_count=len(body.split()),
                allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
                own_allowed_roles=(role,), start_offset=start, end_offset=end,
            ))
        parent = doc_ingest.ParentPassage(
            parent_id="rights:s:0", doc_id="rights", section_label="S", ordinal=0, text=text,
            allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
            table_regions=((table_start, head_end, len(text)),),
        )
        idx.add_passages_and_pieces(
            doc_ingest.CutResult(mode="words", parents=(parent,), pieces=tuple(pieces), gated_sha256="b" * 64),
            config=cfg,
        )
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        hr = doc_index.Principal(user="h", roles=frozenset({"hr"}), is_admin=False)
        admin = doc_index.Principal(user="root", roles=frozenset(), is_admin=True)
        visible = idx.grouped_search("110", analyst, limit=1)[0].text
        self.assertTrue(visible.startswith("\n[...]\n"))
        self.assertFalse(visible.startswith("\n[...]\n\n[...]\n"))
        self.assertIn("R10 | 110", visible)
        self.assertNotIn("SECRET_HEAD", visible)
        self.assertNotIn("HIDDEN_NEIGHBOR", visible)
        parent_visible = idx.parent_text("rights:s:0", analyst)
        self.assertIn("\n[...]\n", parent_visible)
        self.assertNotIn("SECRET_HEAD", parent_visible)
        self.assertNotIn("HIDDEN_NEIGHBOR", parent_visible)
        self.assertEqual(idx.grouped_search("110", hr, limit=1), [])
        self.assertEqual(idx.grouped_search("SECRET_HEAD", analyst, limit=1), [])
        admin_text = idx.grouped_search("110 999", admin, limit=1)[0].text
        self.assertIn("SECRET_HEAD", admin_text)
        self.assertIn("HIDDEN_NEIGHBOR", admin_text)

    def test_hidden_half_row_is_marked_and_never_rendered(self) -> None:
        svc = ConfigService()
        cfg = svc.load()
        idx = doc_index.DocIndex(":memory:", svc=svc)
        self.addCleanup(idx.close)
        text = "Region | Value\nR10 | 110 SECRET_HALF_CANARY"
        head_end = text.index("\n")
        row_start = head_end + 1
        secret_start = text.index("SECRET_HALF_CANARY")
        spans = ((0, head_end, "analyst"), (row_start, secret_start, "analyst"), (secret_start, len(text), "hr"))
        pieces = tuple(doc_ingest.PieceItem(
            piece_id=f"half:s:0#p{i}", parent_id="half:s:0", doc_id="half", ordinal=i,
            text=text[start:end], search_text=text[start:end], structure="S", token_count=1,
            allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
            own_allowed_roles=(role,), start_offset=start, end_offset=end,
        ) for i, (start, end, role) in enumerate(spans))
        parent = doc_ingest.ParentPassage(
            parent_id="half:s:0", doc_id="half", section_label="S", ordinal=0, text=text,
            allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
            table_regions=((0, head_end, len(text)),),
        )
        idx.add_passages_and_pieces(
            doc_ingest.CutResult(mode="words", parents=(parent,), pieces=pieces, gated_sha256="c" * 64), config=cfg
        )
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        hr = doc_index.Principal(user="h", roles=frozenset({"hr"}), is_admin=False)
        admin = doc_index.Principal(user="root", roles=frozenset(), is_admin=True)
        result = idx.grouped_search("110", analyst, limit=1)[0].text
        self.assertIn("R10 | 110", result)
        self.assertTrue(result.endswith("\n[...]\n"))
        self.assertNotIn("SECRET_HALF_CANARY", result)
        self.assertEqual(idx.grouped_search("110", hr, limit=1), [])
        self.assertIn("SECRET_HALF_CANARY", idx.grouped_search("110", admin, limit=1)[0].text)

    def test_grouped_search_expands_two_table_hits_once(self) -> None:
        svc = ConfigService()
        cfg = svc.load()
        idx = doc_index.DocIndex(":memory:", svc=svc)
        self.addCleanup(idx.close)
        text = "Region | Month\nR10 | 110\nR11 | 111"
        parent_id = "table:s:0"
        parent = doc_ingest.ParentPassage(
            parent_id=parent_id, doc_id="table", section_label="S", ordinal=0, text=text,
            allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
            table_regions=((0, len("Region | Month"), len(text)),),
        )
        split = text.index("\n", text.index("110")) + 1
        pieces = tuple(
            doc_ingest.PieceItem(
                piece_id=f"{parent_id}#p{i}", parent_id=parent_id, doc_id="table", ordinal=i,
                text=text[start:end], search_text=value, structure="S", token_count=1,
                allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
                start_offset=start, end_offset=end,
            )
            for i, (start, end, value) in enumerate(((0, split, "110"), (split, len(text), "111")))
        )
        idx.add_passages_and_pieces(
            doc_ingest.CutResult(mode="words", parents=(parent,), pieces=pieces, gated_sha256="a" * 64),
            config=cfg,
        )
        user = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)
        hit = idx.grouped_search("110 111", user, limit=1)[0]
        self.assertIn("Region | Month", hit.text)
        self.assertIn("R10 | 110", hit.text)
        self.assertIn("R11 | 111", hit.text)
        self.assertEqual(hit.text.count("Region | Month"), 1)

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
            self.assertIn("\u0662\u0660\u0662\u0664", idx.chunk_text(digits[0].chunk_id, user))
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

    def test_present_files_empty_manifest_refused_incomplete(self) -> None:
        emb = self.tmp / "emb"
        emb.mkdir()
        (emb / "manifest.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            doc_index.load_embedding_provider(emb)
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")

    def test_present_files_still_refused_no_engine(self) -> None:
        emb = self.tmp / "emb_no_engine"
        emb.mkdir()
        onnx_bytes = b"fake-onnx-model-bytes"
        tok_bytes = b'{"model": {"type": "WordPiece"}}'
        (emb / "model_qint8.onnx").write_bytes(onnx_bytes)
        (emb / "tokenizer.json").write_bytes(tok_bytes)
        pins = {
            "model_qint8.onnx": hashlib.sha256(onnx_bytes).hexdigest(),
            "tokenizer.json": hashlib.sha256(tok_bytes).hexdigest(),
        }
        manifest = {
            "model_file": "model_qint8.onnx",
            "tokenizer_file": "tokenizer.json",
            "format": "onnx",
            "dimension": 384,
            "files": {name: {"sha256": digest, "size": len((emb / name).read_bytes())} for name, digest in pins.items()},
        }
        (emb / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        with mock.patch.dict(sys.modules, {"onnxruntime": None}):
            with self.assertRaises(doc_ingest.DocRefusal) as ctx:
                doc_index.load_embedding_provider(emb, expected_hashes=pins)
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


_FILLER = " ".join(f"filler{i}" for i in range(126))
_CARD = "4532 0151 1283 0366"


class TestFix1Masking(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def _index(self, svc, cfg, path, folder="p"):
        idx = doc_index.DocIndex(":memory:", svc=svc)
        self.addCleanup(idx.close)
        chunks = doc_ingest.ingest_file(path, doc_id="d", folder=folder, config=cfg, svc=svc)
        idx.add(chunks)
        return idx, chunks

    def test_title_and_headings_masked_in_structure_and_index(self) -> None:
        svc, cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "p", "roles": ["r"]}]})
        path = _write(self.tmp, "call_jane.doe@example.com" + ".md", "# Ticket for bob.smith@example.com\n\nRefund approved.")
        idx, chunks = self._index(svc, cfg, path)
        for ch in chunks:
            for field in (ch.structure, ch.search_text, ch.text):
                self.assertNotIn("jane.doe", field)
                self.assertNotIn("bob.smith", field)
        user = doc_index.Principal(user="u", roles=frozenset({"r"}), is_admin=False)
        self.assertEqual(idx.search("jane", user, limit=5), [])
        self.assertEqual(idx.search("bob", user, limit=5), [])
        self.assertTrue(idx.search("refund", user, limit=5))

    def test_card_across_chunk_boundary_never_stored_or_indexed(self) -> None:
        svc, cfg = _config(
            self.tmp,
            documents={"folder_scopes": [{"folder": "p", "roles": ["r"]}]},
            retrieval={"chunk_max_tokens": 128, "chunk_overlap_tokens": 0},
        )
        path = _write(self.tmp, "c.md", f"{_FILLER} {_CARD} " + " ".join(f"tail{i}" for i in range(200)))
        idx, chunks = self._index(svc, cfg, path)
        self.assertGreaterEqual(len(chunks), 2)
        for ch in chunks:
            for field in (ch.text, ch.search_text, ch.structure):
                for part in _CARD.split():
                    self.assertNotIn(part, field)
        user = doc_index.Principal(user="u", roles=frozenset({"r"}), is_admin=False)
        for part in _CARD.split():
            self.assertEqual(idx.search(part, user, limit=5), [])
        for chunk_id in (c.chunk_id for c in chunks):
            for part in _CARD.split():
                self.assertNotIn(part, idx.chunk_text(chunk_id, user))

    def test_offsets_refer_to_masked_text(self) -> None:
        svc, cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "p", "roles": ["r"]}]})
        path = _write(self.tmp, "o.md", "Mail jane.doe@example.com then proceed with the plan.")
        chunks = doc_ingest.ingest_file(path, doc_id="d", folder="p", config=cfg, svc=svc)
        masked = "".join(c.text for c in chunks)
        self.assertEqual(chunks[0].start, 0)
        self.assertEqual(chunks[-1].end, len(masked))


class TestFix3UnsafePaths(unittest.TestCase):
    FORMS = (
        "/\\evilhost\\share\\model",
        "\\/evilhost/share/model",
        "//evilhost/share\\model",
        "\\\\evilhost\\share\\model",
        "\\\\?\\UNC\\evilhost\\share",
        "\\\\.\\evilhost\\pipe",
        "  \\\\evilhost\\share",
        "file://evilhost/share",
        "file:\\\\evilhost\\share",
        "file:///evilhost/share",
        "FILE:/evilhost/share",
        "HTTPS://evilhost/model",
        "https:\\evilhost\\model",
    )

    def test_rejected_before_any_filesystem_call(self) -> None:
        import os
        import pathlib

        seen: list[str] = []
        patches = []

        def spy(orig):
            def wrapper(self_or_path, *a, **k):
                if "evilhost" in str(self_or_path).lower():
                    seen.append(str(self_or_path))
                    raise AssertionError("filesystem touched before rejection")
                return orig(self_or_path, *a, **k)

            return wrapper

        for name in ("is_dir", "is_file", "exists", "stat", "resolve", "absolute"):
            patches.append(mock.patch.object(pathlib.Path, name, spy(getattr(pathlib.Path, name))))
        for name in ("isdir", "isfile", "exists"):
            patches.append(mock.patch.object(os.path, name, spy(getattr(os.path, name))))
        patches.append(mock.patch.object(os, "stat", spy(os.stat)))
        svc = ConfigService()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        for form in self.FORMS:
            with self.subTest(form=form):
                with self.assertRaises(doc_ingest.DocRefusal) as ctx:
                    doc_index.load_embedding_provider(form, svc)
                self.assertEqual(ctx.exception.message_id, "MSG-DOC-08")
        self.assertEqual(seen, [])

    def test_safe_relative_and_drive_paths_not_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as t:
            for ok in (str(Path(t) / "x"), "models/embedding", "C:\\models\\embedding"):
                with self.assertRaises(doc_ingest.DocRefusal) as ctx:
                    doc_index.load_embedding_provider(ok)
                self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")


class TestFix4FolderNormalisation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        scopes = [{"folder": "pub", "roles": ["analyst"]}, {"folder": "hr", "roles": ["hr"]}]
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": scopes, "authoritative_folder": "pub/official"})
        self.path = _write(self.tmp, "a.md", "alpha beta")

    def _ingest(self, folder: str):
        return doc_ingest.ingest_file(self.path, doc_id="d", folder=folder, config=self.cfg, svc=self.svc)

    def test_dotdot_resolves_to_real_folder_not_looser_parent(self) -> None:
        ch = self._ingest("pub/../hr")[0]
        self.assertEqual(ch.allowed_roles, ("hr",))
        self.assertEqual(ch.folder, "hr")
        self.assertFalse(self._ingest("pub/official/../unofficial")[0].authoritative)
        self.assertTrue(self._ingest("./pub/./official/x")[0].authoritative)

    def test_case_and_separators_normalised(self) -> None:
        ch = self._ingest("PUB\\\\Sub//deep")[0]
        self.assertEqual(ch.allowed_roles, ("analyst",))
        self.assertEqual(ch.folder, "pub/sub/deep")

    def test_escape_from_root_refused(self) -> None:
        for bad in ("../hr", "pub/../../hr", "..", "/abs/pub", "C:/pub", "\\\\srv\\pub", "pub/../.."):
            with self.subTest(folder=bad):
                with self.assertRaises(doc_ingest.DocRefusal) as ctx:
                    self._ingest(bad)
                self.assertEqual(ctx.exception.message_id, "MSG-DOC-10")


class TestFix5ChunkTextAcl(unittest.TestCase):
    def test_restricted_chunk_text_refused(self) -> None:
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            scopes = [{"folder": "pub", "roles": ["analyst"]}, {"folder": "hr", "roles": ["hr"]}]
            svc, cfg = _config(tmp, documents={"folder_scopes": scopes})
            idx = doc_index.DocIndex(":memory:", svc=svc)
            self.addCleanup(idx.close)
            hr = doc_ingest.ingest_file(_write(tmp, "h.md", "salary data"), doc_id="h", folder="hr", config=cfg, svc=svc)
            idx.add(hr)
            analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)
            admin = doc_index.Principal(user="a", roles=frozenset(), is_admin=True)
            hr_user = doc_index.Principal(user="h", roles=frozenset({"hr"}), is_admin=False)
            for cid in (hr[0].chunk_id, "missing:0"):
                with self.assertRaises(doc_ingest.DocRefusal) as ctx:
                    idx.chunk_text(cid, analyst)
                self.assertEqual(ctx.exception.message_id, "MSG-DOC-11")
            self.assertEqual(idx.chunk_text(hr[0].chunk_id, admin), "salary data")
            self.assertEqual(idx.chunk_text(hr[0].chunk_id, hr_user), "salary data")


class TestFix6ConfigPathValidation(unittest.TestCase):
    BAD = ("\\\\srv\\share\\m", "//srv/share/m", "/\\srv\\share", "https://host/m", "file:///x", "\\\\?\\UNC\\srv\\s")

    def test_load_rejects_unsafe_embedding_path(self) -> None:
        with tempfile.TemporaryDirectory() as t:
            for bad in self.BAD:
                with self.subTest(value=bad):
                    with self.assertRaises(Exception) as ctx:
                        _config(Path(t), retrieval={"embedding_model_path": bad})
                    self.assertIn("embedding model folder", str(ctx.exception).lower())

    def test_save_rejects_and_accepts_local(self) -> None:
        with tempfile.TemporaryDirectory() as t:
            svc = ConfigService()
            target = Path(t) / "cfg.yaml"
            with self.assertRaises(Exception):
                svc.save({"retrieval": {"embedding_model_path": "\\\\srv\\share"}}, target_path=target)
            self.assertFalse(target.exists())
            ok = svc.save({"retrieval": {"embedding_model_path": "models/other"}}, target_path=target)
            self.assertEqual(ok.get("retrieval.embedding_model_path"), "models/other")


class TestLiteralScanCoversNewFiles(unittest.TestCase):
    def test_new_files_exist_and_are_clean(self) -> None:
        scanned = {p.name for p in _ENGINE.glob("*.py")}
        for name in _NEW_FILES:
            self.assertIn(name, scanned)
            self.assertEqual(test_literal_scan.scan_python_file(_ENGINE / name), [], name)


class TestStep1PureExtractors(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp)

    def test_pure_extract_docx_pdf_xlsx_synthetic_fixtures(self) -> None:
        from autorag.tests.fixtures.g6 import builders

        docx_paths = [
            builders.make_docx(self.tmp / f"d{i}.docx", title=f"Doc {i}", headings_and_bodies=[(f"Sec {i}", f"Alpha body {i}")])
            for i in range(1, 4)
        ]
        pdf_paths = [
            builders.make_text_pdf(self.tmp / f"p{i}.pdf", pages=[f"PDF page one {i}", f"PDF page two {i}"])
            for i in range(1, 4)
        ]
        xlsx_paths = [
            builders.make_xlsx(self.tmp / f"x{i}.xlsx", sheets={"Summary": [["Metric", "Val"], [f"Item{i}", i * 10]]})
            for i in range(1, 4)
        ]
        for p in (*docx_paths, *pdf_paths, *xlsx_paths):
            doc = doc_ingest.extract_document(p, config=self.cfg, svc=self.svc)
            self.assertTrue(doc.text.strip(), f"Empty text for {p.name}")
            self.assertGreaterEqual(len(doc.sections), 1, f"No sections for {p.name}")
            self.assertEqual(len(doc.raw_sha256), 64)

    def test_lxml_xxe_external_link_blocked(self) -> None:
        from autorag.tests.fixtures.g6 import builders

        xxe_docx = builders.make_xxe_docx(self.tmp / "xxe.docx")
        with self.assertRaises(doc_ingest.DocRefusal) as ctx1:
            doc_ingest.extract_document(xxe_docx, config=self.cfg, svc=self.svc)
        self.assertEqual(ctx1.exception.message_id, "MSG-DOC-05")

        ext_xlsx = builders.make_external_link_xlsx(self.tmp / "ext.xlsx")
        with self.assertRaises(doc_ingest.DocRefusal) as ctx2:
            doc_ingest.extract_document(ext_xlsx, config=self.cfg, svc=self.svc)
        self.assertEqual(ctx2.exception.message_id, "MSG-DOC-05")

    def test_xlsx_hidden_merged_none_and_uncached_formula_safety(self) -> None:
        import openpyxl

        wb_path = self.tmp / "safety.xlsx"
        wb = openpyxl.Workbook()
        ws_vis = wb.active
        ws_vis.title = "Visible"
        ws_vis["A1"] = "Header"
        ws_vis["B1"] = None
        ws_vis.merge_cells("A1:B1")
        ws_vis["A2"] = "SecretHiddenRow"
        ws_vis.row_dimensions[2].hidden = True
        ws_vis["A3"] = "BlankCell"
        ws_vis["B3"] = None
        ws_vis["A4"] = "FormulaNoCache"
        ws_vis["B4"] = "=SUM(1,2)"

        ws_hid = wb.create_sheet("HiddenSheet")
        ws_hid.sheet_state = "hidden"
        ws_hid["A1"] = "HiddenSheetSecret"
        wb.save(str(wb_path))

        doc = doc_ingest.extract_document(wb_path, config=self.cfg, svc=self.svc)
        self.assertNotIn("HiddenSheetSecret", doc.text)
        self.assertNotIn("SecretHiddenRow", doc.text)
        self.assertIn("Header", doc.text)
        self.assertNotIn("BlankCell\t0", doc.text)
        self.assertTrue(any(sec.has_uncached_formula for sec in doc.sections))
        self.assertIn("B4", doc.sections[0].uncached_formula_cells)

    def test_corrupt_encrypted_image_only_refuse_fail_closed(self) -> None:
        from autorag.tests.fixtures.g6 import builders

        corrupt_pdf = _write(self.tmp, "corrupt.pdf", b"%PDF-1.4\nnot-a-valid-xref")
        with self.assertRaises(doc_ingest.DocRefusal) as ctx_corrupt:
            doc_ingest.extract_document(corrupt_pdf, config=self.cfg, svc=self.svc)
        self.assertEqual(ctx_corrupt.exception.message_id, "MSG-DOC-05")

        img_pdf = builders.make_image_only_pdf(self.tmp / "scan.pdf")
        with self.assertRaises(doc_ingest.DocRefusal) as ctx_img:
            doc_ingest.extract_document(img_pdf, config=self.cfg, svc=self.svc)
        self.assertEqual(ctx_img.exception.message_id, "MSG-DOC-02")

        corrupt_docx = _write(self.tmp, "bad.docx", b"not-a-zip")
        with self.assertRaises(doc_ingest.DocRefusal) as ctx_docx:
            doc_ingest.extract_document(corrupt_docx, config=self.cfg, svc=self.svc)
        self.assertEqual(ctx_docx.exception.message_id, "MSG-DOC-05")


class TestPdfIndexProvenance(unittest.TestCase):
    def test_pdf_page_limit_refuses_before_indexing_extra_pages(self) -> None:
        from autorag.tests.fixtures.g6 import builders

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            svc, cfg = _config(root)
            path = builders.make_text_pdf(root / "many-pages.pdf", pages=["page one", "page two"])
            original = svc.engine_setting
            with mock.patch.object(
                svc, "engine_setting",
                side_effect=lambda section, key: 1 if (section, key) == ("sources_admin", "pdf_page_limit")
                else original(section, key),
            ):
                with self.assertRaises(doc_ingest.DocRefusal) as refused:
                    doc_ingest.extract_document(path, config=cfg, svc=svc)
            self.assertEqual(refused.exception.message_id, "MSG-DOC-17")

    def test_pdf_search_hit_keeps_its_file_and_exact_page(self) -> None:
        from autorag.tests.fixtures.g6 import builders

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            svc, cfg = _config(root, documents={"folder_scopes": [{"folder": "pub", "roles": ["reader"]}]})
            path = builders.make_text_pdf(root / "guide.pdf", pages=["first page ordinary", "second page cedar marker"])
            doc = doc_ingest.extract_document(path, config=cfg, svc=svc)
            cut = doc_ingest.cut_passages_and_pieces(
                _gate_doc(doc, svc=svc), doc_id="guide", folder="pub", config=cfg, svc=svc
            )
            index = doc_index.DocIndex(":memory:", svc=svc)
            try:
                index.add_passages_and_pieces(
                    cut, config=cfg, source_path=str(path), content_hash=doc.raw_sha256
                )
                principal = doc_index.Principal(user="reader", roles=frozenset({"reader"}), is_admin=False)
                hit = index.grouped_search("cedar marker", principal, limit=1)[0]
                self.assertEqual(hit.source_path, str(path))
                self.assertEqual(hit.section_label, "Page 2")
                self.assertIn("second page cedar marker", hit.text)
            finally:
                index.close()


class TestStep4TokenizerCuttingVectorsAndAcl(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        scopes = [{"folder": "pub", "roles": ["analyst"]}, {"folder": "hr", "roles": ["hr"]}]
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": scopes})

    @staticmethod
    def _build_word_tokenizer(tmp: Path, words: list[str], *, max_length: int = 128):
        import json
        from tokenizers import Tokenizer
        from tokenizers.models import WordLevel
        from tokenizers.pre_tokenizers import Whitespace
        from tokenizers.processors import TemplateProcessing

        vocab = {"[UNK]": 0, "<pad>": 1, "<s>": 2, "</s>": 3}
        for w in words:
            if w not in vocab:
                vocab[w] = len(vocab)
        tok = Tokenizer(WordLevel(vocab=vocab, unk_token="[UNK]"))
        tok.pre_tokenizer = Whitespace()
        tok.post_processor = TemplateProcessing(
            single="<s> $A </s>",
            pair="<s> $A </s> $B:1 </s>:1",
            special_tokens=[("<s>", 2), ("</s>", 3)],
        )
        tok.enable_truncation(max_length=max_length)
        tok.enable_padding(pad_id=1, pad_token="<pad>")
        p = tmp / "tok.json"
        tok.save(str(p))
        return Tokenizer.from_file(str(p))

    def test_table_row_survives_piece_border_in_words_and_tokens(self) -> None:
        text = "Units: thousands\nRegion | Jan | Feb | Total\n" + "\n".join(f"R{i} | {i} | {100 + i} | {200 + i}" for i in range(20))
        target = "R10 | 10 | 110 | 210"
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)
        for token_mode in (False, True):
            with self.subTest(token_mode=token_mode):
                svc, cfg = _config(
                    self.tmp,
                    documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]},
                    retrieval={"chunk_max_tokens": 32, "chunk_overlap_tokens": 0, "parent_max_words": 350},
                )
                section = doc_ingest.ExtractedSection(label="Sheet", text=text, table_head_lines=2)
                doc = doc_ingest.ExtractedDocument(
                    source_path=self.tmp / "rows.xlsx", format_name="xlsx", sections=(section,),
                    text=text, raw_sha256="4" * 64,
                )
                tok = None
                if token_mode:
                    tok = self._build_word_tokenizer(self.tmp, text.replace("|", " | ").split(), max_length=32)
                cut = doc_ingest.cut_passages_and_pieces(
                    _gate_doc(doc, svc=svc), doc_id="rows", folder="pub", config=cfg, tokenizer=tok, svc=svc
                )
                row_start = text.index(target)
                row_end = row_start + len(target)
                split_row = f"R7 | 7 | 107 | 207"
                split_start = text.index(split_row)
                split_end = split_start + len(split_row)
                self.assertTrue(any(split_start < piece.end_offset < split_end for piece in cut.pieces))
                idx = doc_index.DocIndex(":memory:", svc=svc)
                self.addCleanup(idx.close)
                idx.add_passages_and_pieces(cut, config=cfg)
                hits = idx.grouped_search("110 107", analyst, limit=1)
                hit = hits[0]
                self.assertIn("Region | Jan | Feb | Total", hit.text)
                self.assertIn("Units: thousands", hit.text)
                self.assertIn(target, hit.text)
                self.assertIn(split_row, hit.text)

    def test_short_markdown_table_keeps_direct_unit_note_in_grouped_hit(self) -> None:
        svc, cfg = _config(
            self.tmp,
            documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]},
            retrieval={"chunk_max_tokens": 32, "chunk_overlap_tokens": 0, "parent_max_words": 350},
        )
        text = "Units: thousands\n| Region | Jan | Value |\n" + "\n".join(
            f"| R{i} | {i} | {100 + i} |" for i in range(20)
        )
        path = _write(self.tmp, "short-table.md", text)
        doc = doc_ingest.extract_document(path, config=cfg, svc=svc)
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=svc), doc_id="short-table", folder="pub", config=cfg, svc=svc
        )
        idx = doc_index.DocIndex(":memory:", svc=svc)
        self.addCleanup(idx.close)
        idx.add_passages_and_pieces(cut, config=cfg)
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)
        hit = idx.grouped_search("110", analyst, limit=1)[0]
        self.assertIn("Units: thousands", hit.text)
        self.assertIn("| Region | Jan | Value |", hit.text)
        self.assertIn("| R10 | 10 | 110 |", hit.text)

    def test_pieces_incl_special_tokens_never_exceed_128(self) -> None:
        words = [f"tok{i}" for i in range(260)]
        tok = self._build_word_tokenizer(self.tmp, words, max_length=128)
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="Sec1", text=" ".join(words)),),
            text=" ".join(words),
            raw_sha256="a" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, tokenizer=tok, svc=self.svc
        )
        self.assertEqual(cut.mode, "tokens")
        self.assertGreaterEqual(len(cut.pieces), 3)
        for piece in cut.pieces:
            enc = tok.encode(piece.text, add_special_tokens=True)
            self.assertLessEqual(len(enc.ids), 128)
            self.assertEqual(piece.allowed_roles, ("analyst",))

    def test_parent_350_words_never_crosses_section_or_sheet_border(self) -> None:
        s1 = " ".join(f"alpha{i}" for i in range(120))
        s2 = " ".join(f"beta{i}" for i in range(420))
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "multi.xlsx",
            format_name="xlsx",
            sections=(
                doc_ingest.ExtractedSection(label="Sheet1", text=s1),
                doc_ingest.ExtractedSection(label="Sheet2", text=s2),
            ),
            text=f"{s1}\n\n{s2}",
            raw_sha256="b" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc), doc_id="d2", folder="pub", config=self.cfg, tokenizer=None, svc=self.svc
        )
        self.assertEqual(len(cut.parents), 3)  # 1 from Sheet1 (120w), 2 from Sheet2 (350w + 70w)
        self.assertEqual(cut.parents[0].section_label, "Sheet1")
        self.assertEqual(cut.parents[1].section_label, "Sheet2")
        self.assertEqual(cut.parents[2].section_label, "Sheet2")
        for parent in cut.parents:
            self.assertLessEqual(len(parent.text.split()), 350)

    def test_keyword_mode_a_no_model_cuts_by_words_and_never_loads_bad_hash(self) -> None:
        from autorag.engine import embedding_adapter

        bad_dir = self.tmp / "bad_model"
        bad_dir.mkdir()
        (bad_dir / "manifest.json").write_text('{"format":"onnx","dimension":4}', encoding="utf-8")
        with mock.patch.object(embedding_adapter, "load_onnx_adapter") as mock_load:
            with self.assertRaises(doc_ingest.DocRefusal) as ctx:
                doc_index.load_embedding_provider(bad_dir, svc=self.svc, expected_hashes={"model_optimized.onnx": "0" * 64})
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-03")
            mock_load.assert_not_called()

        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "k.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="quarterly revenue growth summary"),),
            text="quarterly revenue growth summary",
            raw_sha256="c" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(_gate_doc(doc, svc=self.svc), doc_id="dk", folder="pub", config=self.cfg, tokenizer=None, svc=self.svc)
        self.assertEqual(cut.mode, "words")
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        idx.add_passages_and_pieces(cut)
        self.assertEqual(idx.index_status()["mode"], "words")

        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)
        hits = idx.grouped_search("revenue", analyst, limit=5)
        self.assertEqual(len(hits), 1)
        with self.assertRaises(doc_ingest.DocRefusal) as ctx_m:
            idx.grouped_search("revenue", analyst, limit=5, query_vector=[1.0, 0.0, 0.0, 0.0])
        self.assertEqual(ctx_m.exception.message_id, "MSG-DOC-09")

    def test_keyword_mode_b_existing_meaning_index_keeps_search_waits_new_applies_deletes_acl(self) -> None:
        words = ["alpha", "revenue", "beta", "delete_me", "policy"]
        tok = self._build_word_tokenizer(self.tmp, words)
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)

        for did, txt in (("d1", "alpha revenue"), ("d2", "delete_me policy")):
            doc = doc_ingest.ExtractedDocument(
                source_path=self.tmp / f"{did}.md",
                format_name="md",
                sections=(doc_ingest.ExtractedSection(label="S", text=txt),),
                text=txt,
                raw_sha256="d" * 64,
            )
            cut = doc_ingest.cut_passages_and_pieces(_gate_doc(doc, svc=self.svc), doc_id=did, folder="pub", config=self.cfg, tokenizer=tok, svc=self.svc)
            idx.add_passages_and_pieces(cut, vectors=[[1.0, 0.0]] * len(cut.pieces), model_hash="mhash1")

        # Model goes missing/damaged: keep index & keyword search, queue new doc, apply delete & ACL immediately
        idx.mark_model_unavailable("d3", source_path=str(self.tmp / "d3.md"), content_hash="e" * 64)
        self.assertEqual(idx.index_status()["pending_count"], 1)
        idx.delete_document("d2")
        idx.update_document_acl("d1", allowed_roles=("hr",), deny_roles=(), admin_only=False)

        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)
        hr_user = doc_index.Principal(user="h", roles=frozenset({"hr"}), is_admin=False)
        self.assertEqual(idx.grouped_search("delete_me", hr_user, limit=5), [])
        self.assertEqual(idx.grouped_search("revenue", analyst, limit=5), [])
        self.assertEqual(len(idx.grouped_search("revenue", hr_user, limit=5)), 1)

    def test_keyword_mode_c_model_returns_full_reread_or_catchup_never_mixed_modes(self) -> None:
        words = ["alpha", "beta"]
        tok = self._build_word_tokenizer(self.tmp, words)
        idx_a = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx_a.close)
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="alpha beta"),),
            text="alpha beta",
            raw_sha256="a" * 64,
        )
        gdoc = _gate_doc(doc, svc=self.svc)
        cut_words = doc_ingest.cut_passages_and_pieces(gdoc, doc_id="d1", folder="pub", config=self.cfg, tokenizer=None, svc=self.svc)
        cut_tokens = doc_ingest.cut_passages_and_pieces(gdoc, doc_id="d2", folder="pub", config=self.cfg, tokenizer=tok, svc=self.svc)
        idx_a.add_passages_and_pieces(cut_words)
        # Never allow mixing modes in one index
        with self.assertRaises(doc_ingest.DocRefusal):
            idx_a.add_passages_and_pieces(cut_tokens, vectors=[[1.0, 0.0]], model_hash="mhash1")
        self.assertEqual(idx_a.reconcile_model_return("mhash1"), "full_reread")

        idx_b = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx_b.close)
        idx_b.add_passages_and_pieces(cut_tokens, vectors=[[1.0, 0.0]], model_hash="mhash1")
        self.assertEqual(idx_b.reconcile_model_return("mhash1"), "catchup")
        self.assertEqual(idx_b.reconcile_model_return("mhash2"), "full_reread")

    def test_vector_and_fts5_rrf_grouped_by_parent_after_acl_prefilter(self) -> None:
        words = ["budget", "forecast", "salary", "bonus"]
        tok = self._build_word_tokenizer(self.tmp, words)
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)

        pub_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "p.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="Pub", text="budget forecast"),),
            text="budget forecast",
            raw_sha256="1" * 64,
        )
        hr_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "h.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="HR", text="budget salary bonus"),),
            text="budget salary bonus",
            raw_sha256="2" * 64,
        )
        c_pub = doc_ingest.cut_passages_and_pieces(_gate_doc(pub_doc, svc=self.svc), doc_id="dp", folder="pub", config=self.cfg, tokenizer=tok, svc=self.svc)
        c_hr = doc_ingest.cut_passages_and_pieces(_gate_doc(hr_doc, svc=self.svc), doc_id="dh", folder="hr", config=self.cfg, tokenizer=tok, svc=self.svc)
        idx.add_passages_and_pieces(c_pub, vectors=[[0.9, 0.1]] * len(c_pub.pieces), model_hash="m1")
        idx.add_passages_and_pieces(c_hr, vectors=[[1.0, 0.0]] * len(c_hr.pieces), model_hash="m1")

        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)
        hits = idx.grouped_search("budget", analyst, limit=5, query_vector=[1.0, 0.0], query_model_hash="m1")
        self.assertEqual([h.doc_id for h in hits], ["dp"])
        self.assertNotIn("salary", hits[0].text)

    def test_parent_with_mixed_role_pieces_and_deny_role_never_leaks_restricted_piece(self) -> None:
        words = ["public_part", "secret_part"]
        tok = self._build_word_tokenizer(self.tmp, words)
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)

        parent = doc_ingest.ParentPassage(
            parent_id="doc1:s:0",
            doc_id="doc1",
            section_label="Mixed",
            ordinal=0,
            text="public_part secret_part",
            allowed_roles=("analyst", "hr"),
            deny_roles=(),
            admin_only=False,
            authoritative=False,
        )
        p_pub = doc_ingest.PieceItem(
            piece_id="doc1:s:0#p0",
            parent_id="doc1:s:0",
            doc_id="doc1",
            ordinal=0,
            text="public_part",
            search_text="public_part",
            structure="Mixed",
            token_count=3,
            allowed_roles=("analyst",),
            deny_roles=("intern",),
            admin_only=False,
            authoritative=False,
            own_allowed_roles=("analyst",),
            own_deny_roles=("intern",),
            start_offset=0,
            end_offset=11,
        )
        p_hr = doc_ingest.PieceItem(
            piece_id="doc1:s:0#p1",
            parent_id="doc1:s:0",
            doc_id="doc1",
            ordinal=1,
            text="secret_part",
            search_text="secret_part",
            structure="Mixed",
            token_count=3,
            allowed_roles=("hr",),
            deny_roles=(),
            admin_only=False,
            authoritative=False,
            own_allowed_roles=("hr",),
            start_offset=12,
            end_offset=23,
        )
        cut = doc_ingest.CutResult(mode="tokens", parents=(parent,), pieces=(p_pub, p_hr), gated_sha256="g" * 64)
        idx.add_passages_and_pieces(cut, vectors=[[1.0, 0.0], [1.0, 0.0]], model_hash="m1")

        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        intern = doc_index.Principal(user="i", roles=frozenset({"analyst", "intern"}), is_admin=False)

        pt_analyst = idx.parent_text("doc1:s:0", analyst)
        self.assertIn("public_part", pt_analyst)
        self.assertNotIn("secret_part", pt_analyst)

        with self.assertRaises(doc_ingest.DocRefusal) as ctx_deny:
            idx.parent_text("doc1:s:0", intern)
        self.assertEqual(ctx_deny.exception.message_id, "MSG-DOC-11")
        self.assertEqual(idx.grouped_search("public_part", intern, limit=5, query_vector=[1.0, 0.0], query_model_hash="m1"), [])


class TestStep5QuestionLimit(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]})

    def test_doc_question_over_128_incl_special_tokens_refuses_msg_doc_13_in_words(self) -> None:
        # 127 words + 2 special tokens (<s>, </s>) = 129 > 128
        words = [f"q{i}" for i in range(127)]
        tok = TestStep4TokenizerCuttingVectorsAndAcl._build_word_tokenizer(self.tmp, words, max_length=128)
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "p.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="P", text="q0 q1"),),
            text="q0 q1",
            raw_sha256="a" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(_gate_doc(doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, tokenizer=tok, svc=self.svc)
        idx.add_passages_and_pieces(cut, vectors=[[1.0, 0.0]] * len(cut.pieces), model_hash="m1")

        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)
        long_q = " ".join(words)
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            idx.grouped_search(long_q, analyst, limit=5, query_vector=[1.0, 0.0], tokenizer=tok)
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-13")
        msg = str(ctx.exception).lower()
        self.assertIn("words", msg)
        self.assertIn("127", msg)
        self.assertNotIn("tokens", msg)

    def test_data_question_same_length_succeeds_unaffected(self) -> None:
        from autorag.engine.sql_guard import GuardedQuery, validate_and_bound_sql

        cols = ", ".join(f"c{i}" for i in range(127))
        sql = f"SELECT {cols} FROM dbo.Sales"
        checked = validate_and_bound_sql(
            sql,
            allowed_tables=("dbo.Sales",),
            config=self.cfg,
            config_service=self.svc,
        )
        self.assertIsInstance(checked, GuardedQuery)
        self.assertIn("SELECT", checked.sql.upper())


class TestStep6AlwaysRereadAndAtomicSwap(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]})

    def test_always_reread_atomic_swap_old_index_answers_until_complete(self) -> None:
        db_path = self.tmp / "index.sqlite"
        idx = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(idx.close)
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)

        old_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="legacy_term content"),),
            text="legacy_term content",
            raw_sha256="1" * 64,
        )
        old_cut = doc_ingest.cut_passages_and_pieces(_gate_doc(old_doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)
        idx.add_passages_and_pieces(old_cut, config=self.cfg, source_path=str(old_doc.source_path), content_hash=old_doc.raw_sha256)

        new_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="fresh_term updated"),),
            text="fresh_term updated",
            raw_sha256="2" * 64,
        )
        _, cfg_64 = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]}, retrieval={"chunk_max_tokens": 64})
        new_cut = doc_ingest.cut_passages_and_pieces(_gate_doc(new_doc, svc=self.svc), doc_id="d1", folder="pub", config=cfg_64, svc=self.svc)

        seen_during_build: list[str] = []

        def _mid_build_query() -> None:
            hits = idx.grouped_search("legacy_term", analyst, limit=5)
            seen_during_build.extend(h.doc_id for h in hits)

        start_seq = idx.current_change_seq()
        idx.rebuild_index_atomic(
            [(new_cut, None, str(new_doc.source_path), new_doc.raw_sha256)],
            config=cfg_64,
            start_seq=start_seq,
            before_swap_hook=_mid_build_query,
        )
        self.assertEqual(seen_during_build, ["d1"])
        self.assertEqual(idx.grouped_search("legacy_term", analyst, limit=5), [])
        self.assertEqual([h.doc_id for h in idx.grouped_search("fresh_term", analyst, limit=5)], ["d1"])

    def test_interrupted_swap_leaves_old_index_intact(self) -> None:
        db_path = self.tmp / "index_fail.sqlite"
        idx = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(idx.close)
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)

        old_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="stable_term content"),),
            text="stable_term content",
            raw_sha256="1" * 64,
        )
        old_cut = doc_ingest.cut_passages_and_pieces(_gate_doc(old_doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)
        idx.add_passages_and_pieces(old_cut, config=self.cfg, source_path=str(old_doc.source_path), content_hash=old_doc.raw_sha256)
        old_fp = idx.index_status()["chunk_fingerprint"]

        new_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="broken_term content"),),
            text="broken_term content",
            raw_sha256="2" * 64,
        )
        new_cut = doc_ingest.cut_passages_and_pieces(_gate_doc(new_doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)

        def _abort() -> None:
            raise RuntimeError("simulated crash before swap")

        start_seq = idx.current_change_seq()
        with self.assertRaises(RuntimeError):
            idx.rebuild_index_atomic(
                [(new_cut, None, str(new_doc.source_path), new_doc.raw_sha256)],
                config=self.cfg,
                start_seq=start_seq,
                before_swap_hook=_abort,
            )
        self.assertEqual([h.doc_id for h in idx.grouped_search("stable_term", analyst, limit=5)], ["d1"])
        self.assertEqual(idx.grouped_search("broken_term", analyst, limit=5), [])
        self.assertEqual(idx.index_status()["chunk_fingerprint"], old_fp)

    def test_old_table_layout_fingerprint_is_refused(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "old-layout.md", format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="legacy table value"),),
            text="legacy table value", raw_sha256="3" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc), doc_id="old-layout", folder="pub", config=self.cfg, svc=self.svc
        )
        idx.add_passages_and_pieces(cut, config=self.cfg)
        layout_key = str(self.svc.engine_setting("doc_retrieval", "table_layout_meta_key"))
        fp_key = str(self.svc.engine_setting("doc_retrieval", "meta_chunk_fingerprint_key"))
        idx._set_meta(layout_key, "previous-layout")
        reader = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)
        with self.assertRaises(doc_ingest.DocRefusal):
            idx.grouped_search("legacy", reader, limit=2)
        idx._conn.execute("DELETE FROM doc_index_meta WHERE key IN (?, ?)", (layout_key, fp_key))
        with self.assertRaises(doc_ingest.DocRefusal):
            idx.grouped_search("legacy", reader, limit=2)

    def test_legacy_table_insert_config_none_refuses_until_shadow_rebuild(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)

        def build(doc_id: str, body: str) -> doc_ingest.CutResult:
            doc = doc_ingest.ExtractedDocument(self.tmp / f"{doc_id}.md", "md", (doc_ingest.ExtractedSection("S", body),), body, (doc_id * 64)[:64])
            return doc_ingest.cut_passages_and_pieces(_gate_doc(doc, svc=self.svc), doc_id=doc_id, folder="pub", config=self.cfg, svc=self.svc)

        cut_a, cut_b = build("a", "table_a_value"), build("b", "table_b_value")
        idx.add_passages_and_pieces(cut_a, config=self.cfg)
        layout_key = str(self.svc.engine_setting("doc_retrieval", "table_layout_meta_key"))
        idx._set_meta(layout_key, "old-layout")
        idx._conn.commit()
        with self.assertRaises(doc_ingest.DocRefusal):
            idx.add_passages_and_pieces(cut_b, config=None)
        with self.assertRaises(doc_ingest.DocRefusal):
            idx.grouped_search("table_a_value", analyst, limit=2)
        idx.rebuild_index_atomic([(cut_a, None, "a.md", "a" * 64), (cut_b, None, "b.md", "b" * 64)], config=self.cfg, start_seq=idx.current_change_seq())
        self.assertEqual([h.doc_id for h in idx.grouped_search("table_a_value", analyst, limit=2)], ["a"])
        self.assertEqual([h.doc_id for h in idx.grouped_search("table_b_value", analyst, limit=2)], ["b"])

    def test_empty_legacy_index_is_upgraded_before_new_insert(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)

        def build(doc_id: str, body: str) -> doc_ingest.CutResult:
            doc = doc_ingest.ExtractedDocument(self.tmp / f"{doc_id}.md", "md", (doc_ingest.ExtractedSection("S", body),), body, (doc_id * 64)[:64])
            return doc_ingest.cut_passages_and_pieces(_gate_doc(doc, svc=self.svc), doc_id=doc_id, folder="pub", config=self.cfg, svc=self.svc, allowed_roles=("analyst",), admin_only=False)

        idx.add_passages_and_pieces(build("old", "old_document_value"), config=self.cfg)
        layout_key = str(self.svc.engine_setting("doc_retrieval", "table_layout_meta_key"))
        idx._set_meta(layout_key, "old-layout")
        idx._conn.commit()
        idx.delete_document("old")
        idx.add_passages_and_pieces(build("new", "new_document_value"), config=self.cfg)
        self.assertEqual([h.doc_id for h in idx.grouped_search("new_document_value", analyst, limit=2)], ["new"])

    def test_mixed_size_incremental_add_rejected(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        doc1 = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="one two three"),),
            text="one two three",
            raw_sha256="1" * 64,
        )
        cut1 = doc_ingest.cut_passages_and_pieces(_gate_doc(doc1, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)
        idx.add_passages_and_pieces(cut1, config=self.cfg, source_path=str(doc1.source_path), content_hash=doc1.raw_sha256)

        _, cfg_64 = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]}, retrieval={"chunk_max_tokens": 64})
        cut2 = doc_ingest.cut_passages_and_pieces(_gate_doc(doc1, svc=self.svc), doc_id="d2", folder="pub", config=cfg_64, svc=self.svc)
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            idx.add_passages_and_pieces(cut2, config=cfg_64, source_path=str(doc1.source_path), content_hash=doc1.raw_sha256)
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-06")


class TestFix2Item3GateBeforeCutting(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]})

    def test_raw_str_or_ungated_extracted_doc_into_cutter_refused(self) -> None:
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="raw text"),),
            text="raw text",
            raw_sha256="1" * 64,
        )
        for bad in ("raw string", doc):
            with self.assertRaises(doc_ingest.DocRefusal) as ctx:
                doc_ingest.cut_passages_and_pieces(bad, doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)  # type: ignore[arg-type]
            self.assertEqual(ctx.exception.message_id, "MSG-DOC-12")

        with self.assertRaises(doc_ingest.DocRefusal) as ctx_none:
            doc_ingest.gate_extracted_document(doc, gate=None, svc=self.svc)  # type: ignore[arg-type]
        self.assertEqual(ctx_none.exception.message_id, "MSG-DOC-12")

    def test_ungated_cut_result_into_store_refused_zero_rows(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        parent = doc_ingest.ParentPassage(
            parent_id="d1:s:0", doc_id="d1", section_label="S", ordinal=0,
            text="ungated text", allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
        )
        piece = doc_ingest.PieceItem(
            piece_id="d1:s:0#p0", parent_id="d1:s:0", doc_id="d1", ordinal=0,
            text="ungated text", search_text="ungated text", structure="S", token_count=2,
            allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
            start_offset=0, end_offset=len("ungated text"),
        )
        ungated_cut = doc_ingest.CutResult(mode="words", parents=(parent,), pieces=(piece,))
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            idx.add_passages_and_pieces(ungated_cut)
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-12")
        self.assertEqual(idx._conn.execute("SELECT COUNT(*) FROM doc_parents").fetchone()[0], 0)  # noqa: SLF001
        self.assertEqual(idx._conn.execute("SELECT COUNT(*) FROM doc_vectors").fetchone()[0], 0)  # noqa: SLF001

    def test_planted_secret_across_piece_and_parent_borders_stored_nowhere_and_embed_sees_cleaned(self) -> None:
        # Plant a multi-word secret straddling piece border (around word 128) and parent border (around word 350)
        secret_piece = "SECRET_PIECE_A SECRET_PIECE_B"
        secret_parent = "SECRET_PARENT_A SECRET_PARENT_B"
        words = [f"w{i}" for i in range(127)] + secret_piece.split() + [f"m{i}" for i in range(220)] + secret_parent.split() + ["tail"]
        raw_text = " ".join(words)
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / f"{secret_piece}.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label=f"Sec_{secret_parent}", text=raw_text),),
            text=raw_text,
            raw_sha256="1" * 64,
        )

        def _scrub_both(s: str) -> str:
            return s.replace(secret_piece, "[hidden]").replace(secret_parent, "[hidden]")

        gdoc = doc_ingest.gate_extracted_document(doc, gate=_scrub_both, svc=self.svc)
        cut = doc_ingest.cut_passages_and_pieces(gdoc, doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)

        embedded_texts: list[str] = []

        class _RecordingProvider:
            dimension = 2

            def embed(self, texts):
                embedded_texts.extend(texts)
                return [[1.0, 0.0] for _ in texts]

        vecs = doc_ingest.embed_cut_result(cut, provider=_RecordingProvider(), svc=self.svc)
        self.assertEqual(len(embedded_texts), len(cut.pieces))
        for txt in embedded_texts:
            self.assertNotIn("SECRET_PIECE_A", txt)
            self.assertNotIn("SECRET_PARENT_A", txt)

        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        idx.add_passages_and_pieces(cut, vectors=vecs, model_hash="m1", config=self.cfg, source_path=str(doc.source_path), content_hash=doc.raw_sha256)
        for token in ("SECRET_PIECE_A", "SECRET_PIECE_B", "SECRET_PARENT_A", "SECRET_PARENT_B"):
            self.assertEqual(idx._conn.execute("SELECT COUNT(*) FROM doc_parents WHERE text LIKE ?", (f"%{token}%",)).fetchone()[0], 0)  # noqa: SLF001
            self.assertEqual(idx._conn.execute("SELECT COUNT(*) FROM doc_vectors WHERE text LIKE ?", (f"%{token}%",)).fetchone()[0], 0)  # noqa: SLF001
            self.assertEqual(idx._conn.execute("SELECT COUNT(*) FROM doc_vectors_fts WHERE search_text MATCH ?", (token,)).fetchone()[0], 0)  # noqa: SLF001

    def test_rebuild_index_atomic_refuses_ungated_cut_result_zero_rows(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        parent = doc_ingest.ParentPassage(
            parent_id="d1:s:0", doc_id="d1", section_label="S", ordinal=0,
            text="ungated text", allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
        )
        piece = doc_ingest.PieceItem(
            piece_id="d1:s:0#p0", parent_id="d1:s:0", doc_id="d1", ordinal=0,
            text="ungated text", search_text="ungated text", structure="S", token_count=2,
            allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
            start_offset=0, end_offset=len("ungated text"),
        )
        ungated_cut = doc_ingest.CutResult(mode="words", parents=(parent,), pieces=(piece,))
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            idx.rebuild_index_atomic(
                [(ungated_cut, None, str(self.tmp / "a.md"), "1" * 64)],
                config=self.cfg,
                start_seq=idx.current_change_seq(),
            )
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-12")
        self.assertEqual(idx._conn.execute("SELECT COUNT(*) FROM doc_parents").fetchone()[0], 0)  # noqa: SLF001
        self.assertEqual(idx._conn.execute("SELECT COUNT(*) FROM doc_vectors").fetchone()[0], 0)  # noqa: SLF001
        self.assertEqual(idx._conn.execute("SELECT COUNT(*) FROM doc_vectors_fts").fetchone()[0], 0)  # noqa: SLF001
        self.assertEqual(idx._conn.execute("SELECT COUNT(*) FROM doc_sources").fetchone()[0], 0)  # noqa: SLF001

    def test_embed_cut_result_refuses_ungated_cut_result_zero_calls(self) -> None:
        parent = doc_ingest.ParentPassage(
            parent_id="d1:s:0", doc_id="d1", section_label="S", ordinal=0,
            text="ungated text", allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
        )
        piece = doc_ingest.PieceItem(
            piece_id="d1:s:0#p0", parent_id="d1:s:0", doc_id="d1", ordinal=0,
            text="ungated text", search_text="ungated text", structure="S", token_count=2,
            allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
            start_offset=0, end_offset=len("ungated text"),
        )
        ungated_cut = doc_ingest.CutResult(mode="words", parents=(parent,), pieces=(piece,))
        calls: list[list[str]] = []

        class _RecordingProvider:
            dimension = 2

            def embed(self, texts):
                calls.append(list(texts))
                return [[1.0, 0.0] for _ in texts]

        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            doc_ingest.embed_cut_result(ungated_cut, provider=_RecordingProvider(), svc=self.svc)
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-12")
        self.assertEqual(calls, [])


class TestFix1Item2SecureDeleteAndFtsCleanup(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]})

    def test_secure_delete_on(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        val = idx._conn.execute("PRAGMA secure_delete").fetchone()[0]  # noqa: SLF001
        self.assertEqual(val, 1)

    def test_reread_long_then_short_removed_word_no_hit_and_zero_leftover_fts_rows(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)

        long_text = " ".join(f"w{i}" for i in range(150)) + " vanished_keyword"
        long_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "doc.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text=long_text),),
            text=long_text,
            raw_sha256="1" * 64,
        )
        long_cut = doc_ingest.cut_passages_and_pieces(_gate_doc(long_doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)
        self.assertGreater(len(long_cut.pieces), 1)
        idx.add_passages_and_pieces(long_cut, config=self.cfg, source_path=str(long_doc.source_path), content_hash=long_doc.raw_sha256)
        self.assertEqual(len(idx.grouped_search("vanished_keyword", analyst, limit=5)), 1)

        short_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "doc.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="kept_keyword only"),),
            text="kept_keyword only",
            raw_sha256="2" * 64,
        )
        short_cut = doc_ingest.cut_passages_and_pieces(_gate_doc(short_doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)
        self.assertEqual(len(short_cut.pieces), 1)
        idx.add_passages_and_pieces(short_cut, config=self.cfg, source_path=str(short_doc.source_path), content_hash=short_doc.raw_sha256)

        self.assertEqual(idx.grouped_search("vanished_keyword", analyst, limit=5), [])
        self.assertEqual(len(idx.grouped_search("kept_keyword", analyst, limit=5)), 1)
        fts_count = idx._conn.execute("SELECT COUNT(*) FROM doc_vectors_fts").fetchone()[0]  # noqa: SLF001
        vec_count = idx._conn.execute("SELECT COUNT(*) FROM doc_vectors").fetchone()[0]  # noqa: SLF001
        self.assertEqual(fts_count, 1)
        self.assertEqual(vec_count, 1)

        idx.delete_document("d1")
        self.assertEqual(idx._conn.execute("SELECT COUNT(*) FROM doc_vectors_fts").fetchone()[0], 0)  # noqa: SLF001
        self.assertEqual(idx._conn.execute("SELECT COUNT(*) FROM doc_sources").fetchone()[0], 0)  # noqa: SLF001


class TestFix1Item3SwapWithOpenReader(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]})

    def test_swap_with_second_open_reader_connection_succeeds_without_os_replace(self) -> None:
        db_path = self.tmp / "live.sqlite"
        idx = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(idx.close)
        reader = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(reader.close)
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)

        old_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="old_reader_term"),),
            text="old_reader_term",
            raw_sha256="1" * 64,
        )
        old_cut = doc_ingest.cut_passages_and_pieces(_gate_doc(old_doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)
        idx.add_passages_and_pieces(old_cut, config=self.cfg, source_path=str(old_doc.source_path), content_hash=old_doc.raw_sha256)

        new_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="new_reader_term"),),
            text="new_reader_term",
            raw_sha256="2" * 64,
        )
        new_cut = doc_ingest.cut_passages_and_pieces(_gate_doc(new_doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)

        seen_by_reader: list[str] = []

        def _check_reader() -> None:
            seen_by_reader.extend(h.doc_id for h in reader.grouped_search("old_reader_term", analyst, limit=5))

        idx.rebuild_index_atomic(
            [(new_cut, None, str(new_doc.source_path), new_doc.raw_sha256)],
            config=self.cfg,
            start_seq=idx.current_change_seq(),
            before_swap_hook=_check_reader,
        )
        self.assertEqual(seen_by_reader, ["d1"])
        self.assertEqual([h.doc_id for h in reader.grouped_search("new_reader_term", analyst, limit=5)], ["d1"])
        self.assertEqual(reader.grouped_search("old_reader_term", analyst, limit=5), [])

    def test_swap_error_rolls_back_and_open_reader_still_answers_old_index(self) -> None:
        db_path = self.tmp / "live_rb.sqlite"
        idx = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(idx.close)
        reader = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(reader.close)
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)

        old_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="keep_old_term"),),
            text="keep_old_term",
            raw_sha256="1" * 64,
        )
        old_cut = doc_ingest.cut_passages_and_pieces(_gate_doc(old_doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)
        idx.add_passages_and_pieces(old_cut, config=self.cfg, source_path=str(old_doc.source_path), content_hash=old_doc.raw_sha256)

        new_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="bad_new_term"),),
            text="bad_new_term",
            raw_sha256="2" * 64,
        )
        new_cut = doc_ingest.cut_passages_and_pieces(_gate_doc(new_doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)

        def _abort_in_hook() -> None:
            raise RuntimeError("injected swap error")

        with self.assertRaises(RuntimeError):
            idx.rebuild_index_atomic(
                [(new_cut, None, str(new_doc.source_path), new_doc.raw_sha256)],
                config=self.cfg,
                start_seq=idx.current_change_seq(),
                before_swap_hook=_abort_in_hook,
            )
        self.assertEqual([h.doc_id for h in reader.grouped_search("keep_old_term", analyst, limit=5)], ["d1"])
        self.assertEqual(reader.grouped_search("bad_new_term", analyst, limit=5), [])


class TestFix1Item4ChangesDuringRebuild(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst", "hr"]}]})

    def test_changes_during_rebuild_applied_in_swap_tx_with_open_reader(self) -> None:
        db_path = self.tmp / "live_changes.sqlite"
        idx = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(idx.close)
        reader = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(reader.close)
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)
        hr_user = doc_index.Principal(user="h", roles=frozenset({"hr"}), is_admin=False)

        def _make_cut(did: str, txt: str):
            doc = doc_ingest.ExtractedDocument(
                source_path=self.tmp / f"{did}.md",
                format_name="md",
                sections=(doc_ingest.ExtractedSection(label="S", text=txt),),
                text=txt,
                raw_sha256="1" * 64,
            )
            return doc_ingest.cut_passages_and_pieces(_gate_doc(doc, svc=self.svc), doc_id=did, folder="pub", config=self.cfg, svc=self.svc), doc

        c1, d1 = _make_cut("d1", "doc_one_term")
        c2, d2 = _make_cut("d2", "doc_two_term")
        c3, d3 = _make_cut("d3", "doc_three_term")
        idx.add_passages_and_pieces(c1, config=self.cfg, source_path=str(d1.source_path), content_hash=d1.raw_sha256)
        idx.add_passages_and_pieces(c2, config=self.cfg, source_path=str(d2.source_path), content_hash=d2.raw_sha256)

        def _mutate_during_rebuild() -> None:
            idx.delete_document("d1")
            idx.update_document_acl("d2", allowed_roles=("hr",), deny_roles=(), admin_only=False)
            idx.add_passages_and_pieces(c3, config=self.cfg, source_path=str(d3.source_path), content_hash=d3.raw_sha256)

        start_seq = idx.current_change_seq()
        idx.rebuild_index_atomic(
            [(c1, None, str(d1.source_path), d1.raw_sha256), (c2, None, str(d2.source_path), d2.raw_sha256)],
            config=self.cfg,
            start_seq=start_seq,
            before_swap_hook=_mutate_during_rebuild,
        )

        # After swap, open reader sees all 3 post-rebuild mutations:
        self.assertEqual(reader.grouped_search("doc_one_term", hr_user, limit=5), [])
        self.assertEqual(reader.grouped_search("doc_two_term", analyst, limit=5), [])
        self.assertEqual([h.doc_id for h in reader.grouped_search("doc_two_term", hr_user, limit=5)], ["d2"])
        pending_ids = [r[0] for r in reader._conn.execute("SELECT doc_id FROM doc_pending").fetchall()]  # noqa: SLF001
        self.assertIn("d3", pending_ids)


class TestFix1Item5AclNeverWidensStricterPiece(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst", "hr"]}]})

    def test_update_document_acl_never_widens_stricter_piece(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        parent = doc_ingest.ParentPassage(
            parent_id="doc1:s:0",
            doc_id="doc1",
            section_label="Mixed",
            ordinal=0,
            text="open_word strict_word",
            allowed_roles=("analyst", "hr"),
            deny_roles=(),
            admin_only=False,
            authoritative=False,
        )
        p_open = doc_ingest.PieceItem(
            piece_id="doc1:s:0#p0",
            parent_id="doc1:s:0",
            doc_id="doc1",
            ordinal=0,
            text="open_word",
            search_text="open_word",
            structure="Mixed",
            token_count=3,
            allowed_roles=("analyst", "hr"),
            deny_roles=(),
            admin_only=False,
            authoritative=False,
            start_offset=0,
            end_offset=9,
        )
        p_strict = doc_ingest.PieceItem(
            piece_id="doc1:s:0#p1",
            parent_id="doc1:s:0",
            doc_id="doc1",
            ordinal=1,
            text="strict_word",
            search_text="strict_word",
            structure="Mixed",
            token_count=3,
            allowed_roles=("hr",),
            deny_roles=("intern",),
            admin_only=True,
            authoritative=False,
            own_allowed_roles=("hr",),
            own_deny_roles=("intern",),
            own_admin_only=True,
            start_offset=10,
            end_offset=21,
        )
        cut = doc_ingest.CutResult(mode="words", parents=(parent,), pieces=(p_open, p_strict), gated_sha256="g" * 64)
        idx.add_passages_and_pieces(cut)

        # Attempt to widen doc1 to ("analyst", "hr"), no deny_roles, admin_only=False
        idx.update_document_acl("doc1", allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False)

        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        hr_user = doc_index.Principal(user="h", roles=frozenset({"hr"}), is_admin=False)
        self.assertEqual(idx.grouped_search("strict_word", analyst, limit=5), [])
        self.assertEqual(idx.grouped_search("strict_word", hr_user, limit=5), [])
        self.assertNotIn("strict_word", idx.parent_text("doc1:s:0", analyst))

    def test_update_document_acl_widens_doc_without_stricter_pieces(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "widen.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="Sec", text="shared_policy_word"),),
            text="shared_policy_word",
            raw_sha256="1" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc),
            doc_id="dw",
            folder="pub",
            config=self.cfg,
            allowed_roles=("analyst",),
            admin_only=False,
            svc=self.svc,
        )
        idx.add_passages_and_pieces(cut)

        hr_user = doc_index.Principal(user="h", roles=frozenset({"hr"}), is_admin=False)
        self.assertEqual(idx.grouped_search("shared_policy_word", hr_user, limit=5), [])

        idx.update_document_acl("dw", allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False)
        self.assertEqual([h.doc_id for h in idx.grouped_search("shared_policy_word", hr_user, limit=5)], ["dw"])


class TestFix1Item6ParentTextNoPiecesRefuses(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]})

    def test_parent_text_with_no_pieces_refuses_msg_doc_11(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        parent = doc_ingest.ParentPassage(
            parent_id="orphan:s:0",
            doc_id="orphan",
            section_label="Sec",
            ordinal=0,
            text="should never be returned without pieces",
            allowed_roles=("analyst",),
            deny_roles=(),
            admin_only=False,
            authoritative=False,
        )
        cut = doc_ingest.CutResult(mode="words", parents=(parent,), pieces=(), gated_sha256="g" * 64)
        idx.add_passages_and_pieces(cut)
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            idx.parent_text("orphan:s:0", analyst)
        self.assertEqual(ctx.exception.message_id, "MSG-DOC-11")


class TestFix2Item1OwnRightsColumns(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst", "hr"]}]})

    def _add_mixed_doc(
        self,
        idx: doc_index.DocIndex,
        *,
        own_allowed: tuple[str, ...] = ("analyst", "hr"),
        own_deny: tuple[str, ...] = (),
        own_admin: bool = False,
    ) -> None:
        parent = doc_ingest.ParentPassage(
            parent_id="d1:s:0",
            doc_id="d1",
            section_label="Mixed",
            ordinal=0,
            text="open_word secret_word",
            allowed_roles=("analyst", "hr"),
            deny_roles=(),
            admin_only=False,
            authoritative=False,
        )
        p_open = doc_ingest.PieceItem(
            piece_id="d1:s:0#p0",
            parent_id="d1:s:0",
            doc_id="d1",
            ordinal=0,
            text="open_word",
            search_text="open_word",
            structure="Mixed",
            token_count=3,
            allowed_roles=("analyst", "hr"),
            deny_roles=(),
            admin_only=False,
            authoritative=False,
            start_offset=0,
            end_offset=9,
        )
        p_secret = doc_ingest.PieceItem(
            piece_id="d1:s:0#p1",
            parent_id="d1:s:0",
            doc_id="d1",
            ordinal=1,
            text="secret_word",
            search_text="secret_word",
            structure="Mixed",
            token_count=3,
            allowed_roles=own_allowed,
            deny_roles=own_deny,
            admin_only=own_admin,
            authoritative=False,
            own_allowed_roles=own_allowed,
            own_deny_roles=own_deny,
            own_admin_only=own_admin,
            start_offset=10,
            end_offset=21,
        )
        cut = doc_ingest.CutResult(mode="words", parents=(parent,), pieces=(p_open, p_secret), gated_sha256="g" * 64)
        idx.add_passages_and_pieces(cut)

    def test_narrow_then_widen_never_opens_piece_with_own_allowed_roles(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        self._add_mixed_doc(idx, own_allowed=("hr",))
        idx.update_document_acl("d1", allowed_roles=("hr",), deny_roles=(), admin_only=False)
        idx.update_document_acl("d1", allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False)

        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        self.assertEqual(idx.grouped_search("secret_word", analyst, limit=5), [])
        self.assertNotIn("secret_word", idx.parent_text("d1:s:0", analyst))

    def test_narrow_then_widen_never_opens_piece_with_own_deny_roles(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        self._add_mixed_doc(idx, own_deny=("intern",))
        idx.update_document_acl("d1", allowed_roles=("analyst", "hr"), deny_roles=("intern",), admin_only=False)
        idx.update_document_acl("d1", allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False)

        intern = doc_index.Principal(user="i", roles=frozenset({"analyst", "intern"}), is_admin=False)
        self.assertEqual(idx.grouped_search("secret_word", intern, limit=5), [])
        self.assertNotIn("secret_word", idx.parent_text("d1:s:0", intern))

    def test_narrow_then_widen_never_opens_piece_with_own_admin_only(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        self._add_mixed_doc(idx, own_admin=True)
        idx.update_document_acl("d1", allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=True)
        idx.update_document_acl("d1", allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False)

        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        self.assertEqual(idx.grouped_search("secret_word", analyst, limit=5), [])
        self.assertNotIn("secret_word", idx.parent_text("d1:s:0", analyst))

    def test_empty_own_allowed_roles_visible_only_to_admin(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        self._add_mixed_doc(idx, own_allowed=())

        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        hr_user = doc_index.Principal(user="h", roles=frozenset({"hr"}), is_admin=False)
        admin = doc_index.Principal(user="root", roles=frozenset(), is_admin=True)

        self.assertEqual(idx.grouped_search("secret_word", analyst, limit=5), [])
        self.assertEqual(idx.grouped_search("secret_word", hr_user, limit=5), [])
        self.assertNotIn("secret_word", idx.parent_text("d1:s:0", analyst))
        self.assertNotIn("secret_word", idx.parent_text("d1:s:0", hr_user))
        self.assertEqual([h.doc_id for h in idx.grouped_search("secret_word", admin, limit=5)], ["d1"])
        self.assertIn("secret_word", idx.parent_text("d1:s:0", admin))


class TestFix2Item2RebuildSeqAndUpsert(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]})

    def test_upsert_during_rebuild_deletes_old_rows_and_never_returns_removed_word(self) -> None:
        db_path = self.tmp / "upsert_rebuild.sqlite"
        idx = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(idx.close)
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)

        old_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="old_vanished_word kept"),),
            text="old_vanished_word kept",
            raw_sha256="1" * 64,
        )
        old_cut = doc_ingest.cut_passages_and_pieces(_gate_doc(old_doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)
        idx.add_passages_and_pieces(old_cut, config=self.cfg, source_path=str(old_doc.source_path), content_hash=old_doc.raw_sha256)

        start_seq = idx.current_change_seq()
        new_doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="fresh_word only"),),
            text="fresh_word only",
            raw_sha256="2" * 64,
        )
        new_cut = doc_ingest.cut_passages_and_pieces(_gate_doc(new_doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)

        def _upsert_during_rebuild() -> None:
            idx.add_passages_and_pieces(new_cut, config=self.cfg, source_path=str(new_doc.source_path), content_hash=new_doc.raw_sha256)

        idx.rebuild_index_atomic(
            [(old_cut, None, str(old_doc.source_path), old_doc.raw_sha256)],
            config=self.cfg,
            start_seq=start_seq,
            before_swap_hook=_upsert_during_rebuild,
        )
        self.assertEqual(idx.grouped_search("old_vanished_word", analyst, limit=5), [])
        pending_ids = [r[0] for r in idx._conn.execute("SELECT doc_id FROM doc_pending").fetchall()]  # noqa: SLF001
        self.assertIn("d1", pending_ids)

    def test_begin_immediate_blocks_concurrent_writer_during_swap(self) -> None:
        import sqlite3

        db_path = self.tmp / "begin_imm.sqlite"
        idx = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(idx.close)
        writer2 = sqlite3.connect(str(db_path), timeout=0.05)
        self.addCleanup(writer2.close)
        idx._conn.execute("PRAGMA busy_timeout = 50")  # noqa: SLF001
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)

        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text="stable_old_word"),),
            text="stable_old_word",
            raw_sha256="1" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(_gate_doc(doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)
        idx.add_passages_and_pieces(cut, config=self.cfg, source_path=str(doc.source_path), content_hash=doc.raw_sha256)
        start_seq = idx.current_change_seq()

        def _hold_write_lock() -> None:
            writer2.execute("BEGIN IMMEDIATE")

        with self.assertRaises(sqlite3.OperationalError):
            idx.rebuild_index_atomic(
                [(cut, None, str(doc.source_path), doc.raw_sha256)],
                config=self.cfg,
                start_seq=start_seq,
                before_swap_hook=_hold_write_lock,
            )
        writer2.rollback()
        self.assertEqual([h.doc_id for h in idx.grouped_search("stable_old_word", analyst, limit=5)], ["d1"])


class TestFix2Item4Fts5SecureDeleteRawBytes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]})

    def test_deleted_word_absent_from_raw_db_and_wal_journal_bytes(self) -> None:
        db_path = self.tmp / "sec_del.sqlite"
        idx = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(idx.close)
        needle = "UNIQUE_DELETED_TOKEN_XYZ99"
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "a.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text=f"hello {needle} world"),),
            text=f"hello {needle} world",
            raw_sha256="1" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(_gate_doc(doc, svc=self.svc), doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)
        idx.add_passages_and_pieces(cut, config=self.cfg, source_path=str(doc.source_path), content_hash=doc.raw_sha256)
        idx.delete_document("d1")
        idx.close()

        needle_bytes = needle.encode("utf-8")
        for suffix in ("", "-wal", "-journal"):
            fpath = Path(f"{db_path}{suffix}")
            if fpath.is_file():
                self.assertNotIn(needle_bytes, fpath.read_bytes(), f"Deleted token found in {fpath.name}")


class TestFix2Item5Completeness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(
            self.tmp,
            documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]},
            retrieval={"chunk_max_tokens": 32, "chunk_overlap_tokens": 8},
        )

    def test_every_source_word_present_in_at_least_one_piece_both_modes(self) -> None:
        long_word = "supercalifragilistic_" + ("x" * 40)
        table_row = "HeaderA\tHeaderB\t98765"
        body_words = [f"word_{i}" for i in range(95)]
        source_text = " ".join(body_words[:40] + [long_word] + body_words[40:]) + "\n" + table_row
        tok_words = body_words + [long_word, "HeaderA", "HeaderB", "98765"]
        tok = TestStep4TokenizerCuttingVectorsAndAcl._build_word_tokenizer(self.tmp, tok_words, max_length=32)

        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "complete.docx",
            format_name="docx",
            sections=(doc_ingest.ExtractedSection(label="TableSec", text=source_text),),
            text=source_text,
            raw_sha256="1" * 64,
        )
        gdoc = _gate_doc(doc, svc=self.svc)
        expected_words = set(gdoc.text.split())

        for mode_tok in (None, tok):
            cut = doc_ingest.cut_passages_and_pieces(gdoc, doc_id="dc", folder="pub", config=self.cfg, tokenizer=mode_tok, svc=self.svc)
            covered_words = {w for p in cut.pieces for w in p.text.split()}
            missing = expected_words - covered_words
            self.assertEqual(missing, set(), f"Missing words in mode={cut.mode}: {sorted(missing)}")


class TestFix2bPathLeakAndGateMark(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp, documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]})

    def test_uncleaned_source_path_in_sources_pending_change_never_leaks_to_user(self) -> None:
        secret_name = "UNMASKED_FILENAME_SECRET"
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        raw_path = self.tmp / f"{secret_name}.md"
        doc = doc_ingest.ExtractedDocument(
            source_path=raw_path,
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="Sec", text="normal searchable body"),),
            text="normal searchable body",
            raw_sha256="1" * 64,
        )
        gdoc = _gate_doc(doc, svc=self.svc, secret=secret_name)
        cut = doc_ingest.cut_passages_and_pieces(gdoc, doc_id="d1", folder="pub", config=self.cfg, svc=self.svc)
        idx.add_passages_and_pieces(cut, config=self.cfg, source_path=str(raw_path), content_hash=doc.raw_sha256)
        idx.mark_model_unavailable("d2", source_path=str(raw_path), content_hash=doc.raw_sha256)

        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        hits = idx.grouped_search("normal", analyst, limit=5)
        self.assertEqual(len(hits), 1)
        self.assertNotIn(secret_name, hits[0].text)
        self.assertNotIn(secret_name, hits[0].section_label)
        self.assertNotIn(secret_name, idx.parent_text("d1:s:0", analyst))
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            idx.parent_text("d2:s:0", analyst)
        self.assertNotIn(secret_name, str(ctx.exception))

    def test_static_only_gate_extracted_document_creates_gated_doc_and_sets_mark(self) -> None:
        import ast

        def _collect_sites(source: str, rel_name: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
            tree = ast.parse(source, filename=rel_name)
            ctor_sites: list[tuple[str, str]] = []
            kw_sites: list[tuple[str, str]] = []

            def _visit(node: ast.AST, scope: str) -> None:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    scope = node.name
                elif isinstance(node, ast.Call):
                    func = node.func
                    if (isinstance(func, ast.Name) and func.id == "GatedDocument") or (
                        isinstance(func, ast.Attribute) and func.attr == "GatedDocument"
                    ):
                        ctor_sites.append((rel_name, scope))
                elif isinstance(node, ast.keyword) and node.arg == "gated_sha256":
                    kw_sites.append((rel_name, scope))
                for child in ast.iter_child_nodes(node):
                    _visit(child, scope)

            _visit(tree, "<module>")
            return ctor_sites, kw_sites

        for py_file in sorted(_ENGINE.rglob("*.py")):
            rel = str(py_file.relative_to(_ENGINE)).replace("\\", "/")
            ctor_sites, kw_sites = _collect_sites(py_file.read_text(encoding="utf-8"), rel)
            for site in ctor_sites:
                self.assertEqual(site, ("doc_ingest.py", "gate_extracted_document"))
            for site in kw_sites:
                self.assertIn(
                    site,
                    {("doc_ingest.py", "gate_extracted_document"), ("doc_ingest.py", "cut_passages_and_pieces")},
                )

        # Verify detector itself catches attribute calls, module-level calls, and async functions.
        c_mod, k_mod = _collect_sites("x = doc_ingest.GatedDocument(gated_sha256='a')\n", "bad.py")
        self.assertEqual(c_mod, [("bad.py", "<module>")])
        self.assertEqual(k_mod, [("bad.py", "<module>")])
        c_async, k_async = _collect_sites("async def sneaky():\n    return m.GatedDocument(gated_sha256='b')\n", "bad.py")
        self.assertEqual(c_async, [("bad.py", "sneaky")])
        self.assertEqual(k_async, [("bad.py", "sneaky")])


class TestFix2cNoTruncationAndEmbedRefusal(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(
            self.tmp,
            documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst"]}]},
            retrieval={"chunk_max_tokens": 32, "chunk_overlap_tokens": 8},
        )

    @staticmethod
    def _build_expanding_tokenizer(tmp: Path, words: list[str], *, max_length: int = 32):
        from tokenizers import Tokenizer, normalizers
        from tokenizers.models import WordLevel
        from tokenizers.pre_tokenizers import Whitespace
        from tokenizers.processors import TemplateProcessing

        vocab = {"[UNK]": 0, "<pad>": 1, "<s>": 2, "</s>": 3}
        for w in words + ["multiword", "one", "two", "three", "four"]:
            if w not in vocab:
                vocab[w] = len(vocab)
        tok = Tokenizer(WordLevel(vocab=vocab, unk_token="[UNK]"))
        tok.normalizer = normalizers.Replace("multiword", "one two three four")
        tok.pre_tokenizer = Whitespace()
        tok.post_processor = TemplateProcessing(
            single="<s> $A </s>",
            pair="<s> $A </s> $B:1 </s>:1",
            special_tokens=[("<s>", 2), ("</s>", 3)],
        )
        tok.enable_truncation(max_length=max_length)
        tok.enable_padding(pad_id=1, pad_token="<pad>")
        p = tmp / "tok_expand.json"
        tok.save(str(p))
        return Tokenizer.from_file(str(p))

    def test_long_parent_all_words_present_in_tokens_mode(self) -> None:
        words = [f"lw{i}" for i in range(120)]
        tok = TestStep4TokenizerCuttingVectorsAndAcl._build_word_tokenizer(self.tmp, words, max_length=32)
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "long.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="Long", text=" ".join(words)),),
            text=" ".join(words),
            raw_sha256="1" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc), doc_id="dl", folder="pub", config=self.cfg, tokenizer=tok, svc=self.svc
        )
        self.assertEqual(cut.mode, "tokens")
        self.assertGreaterEqual(len(cut.pieces), 5)
        covered = {w for p in cut.pieces for w in p.text.split()}
        missing = set(words) - covered
        self.assertEqual(missing, set(), f"Missing words in tokens mode: {sorted(missing)}")

    def test_trimmed_piece_branch_multi_token_word_never_loses_words(self) -> None:
        tail_words = [f"w{i}" for i in range(49)]
        tok = self._build_expanding_tokenizer(self.tmp, tail_words, max_length=32)
        raw_words = ["multiword"] + tail_words
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "trim.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="Trim", text=" ".join(raw_words)),),
            text=" ".join(raw_words),
            raw_sha256="2" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc), doc_id="dt", folder="pub", config=self.cfg, tokenizer=tok, svc=self.svc
        )
        self.assertEqual(cut.mode, "tokens")
        self.assertGreaterEqual(len(cut.pieces), 2)
        # "multiword" expands to 4 tokens ("one two three four"), so 30 -> 33 words (35 with specials),
        # forcing the trim loop to drop w28, w27, w26 so piece 0 ends at w25 with token_count == 32.
        self.assertEqual(cut.pieces[0].text.split()[-1], "w25")
        self.assertLessEqual(cut.pieces[0].token_count, 32)
        for piece in cut.pieces:
            self.assertLessEqual(piece.token_count, 32)
        covered = {w for p in cut.pieces for w in p.text.split()}
        expected = {"multiword"} | set(tail_words)
        self.assertEqual(expected - covered, set())

    def test_embedding_tokenizer_settings_unchanged_after_cut(self) -> None:
        words = [f"sw{i}" for i in range(110)]
        tok = TestStep4TokenizerCuttingVectorsAndAcl._build_word_tokenizer(self.tmp, words, max_length=32)
        trunc_before = dict(tok.truncation) if isinstance(tok.truncation, dict) else tok.truncation
        pad_before = dict(tok.padding) if isinstance(tok.padding, dict) else tok.padding
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "shared.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="Shared", text=" ".join(words)),),
            text=" ".join(words),
            raw_sha256="3" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc), doc_id="ds", folder="pub", config=self.cfg, tokenizer=tok, svc=self.svc
        )
        self.assertEqual(tok.truncation, trunc_before)
        self.assertEqual(tok.padding, pad_before)
        self.assertGreaterEqual(len(cut.pieces), 4)
        covered = {w for p in cut.pieces for w in p.text.split()}
        self.assertEqual(set(words) - covered, set())

    def test_embedding_side_refuses_piece_over_model_limit(self) -> None:
        from autorag.engine import embedding_adapter

        words = [f"ew{i}" for i in range(40)]
        tok = TestStep4TokenizerCuttingVectorsAndAcl._build_word_tokenizer(self.tmp, words, max_length=32)
        long_text = " ".join(words)  # 40 words + 2 special tokens = 42 > 32
        parent = doc_ingest.ParentPassage(
            parent_id="d1:s:0", doc_id="d1", section_label="S", ordinal=0,
            text=long_text, allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
        )
        piece = doc_ingest.PieceItem(
            piece_id="d1:s:0#p0", parent_id="d1:s:0", doc_id="d1", ordinal=0,
            text=long_text, search_text=long_text, structure="S", token_count=42,
            allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
            start_offset=0, end_offset=len(long_text),
        )
        oversized_cut = doc_ingest.CutResult(mode="tokens", parents=(parent,), pieces=(piece,), gated_sha256="g" * 64)

        provider_calls: list[list[str]] = []

        class _FakeProvider:
            dimension = 2
            max_seq_length = 32

            def count_query_tokens(self, text: str) -> int:
                return embedding_adapter.count_tokens_with_special(tok, text)

            def embed(self, texts):
                provider_calls.append(list(texts))
                return [[1.0, 0.0] for _ in texts]

        with self.assertRaises(doc_ingest.DocRefusal) as ctx_cut:
            doc_ingest.embed_cut_result(oversized_cut, provider=_FakeProvider(), svc=self.svc)
        self.assertEqual(ctx_cut.exception.message_id, "MSG-DOC-14")
        self.assertEqual(provider_calls, [])

        session_calls: list[dict] = []

        class _FakeInput:
            name = "input_ids"

        class _FakeSession:
            def get_inputs(self):
                return [_FakeInput()]

            def run(self, _out, feeds):
                session_calls.append(feeds)
                return [[[1.0, 0.0]]]

        import numpy as np

        artifacts = embedding_adapter.VerifiedModelArtifacts(
            model_dir=self.tmp,
            model_file=self.tmp / "model.onnx",
            tokenizer_file=self.tmp / "tok.json",
            dimension=2,
            model_format="onnx",
            file_hashes={},
        )
        adapter = embedding_adapter.OnnxEmbeddingAdapter(
            artifacts=artifacts,
            session=_FakeSession(),
            tokenizer=tok,
            np_module=np,
            max_seq_length=32,
            norm_epsilon=1e-12,
            svc=self.svc,
        )
        with self.assertRaises(doc_ingest.DocRefusal) as ctx_emb:
            adapter.embed([long_text])
        self.assertEqual(ctx_emb.exception.message_id, "MSG-DOC-14")
        self.assertEqual(session_calls, [])


class TestFix2dOriginalTextParentAndSpeed(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(
            self.tmp,
            documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst", "hr"]}]},
            retrieval={"chunk_max_tokens": 32, "chunk_overlap_tokens": 8},
        )

    def _load_real_pinned_tokenizer(self):
        from autorag.tests.g6_tokenizer_fixture import load_pinned_tokenizer

        return load_pinned_tokenizer()

    def test_real_pinned_tokenizer_preserves_special_chars_exact_and_no_skip(self) -> None:
        tok = self._load_real_pinned_tokenizer()
        samples = ("10\u00b2", "\u00bd", "\u2460", "m\u00b2", "\u0661\u0662\u0663\u0664", "\U0001f680", "\ue000")
        body = (
            "Measurements include 10\u00b2 meters, \u00bd cup, item \u2460, area 25 m\u00b2, "
            "Arabic digits \u0661\u0662\u0663\u0664, rocket \U0001f680, unknown \ue000, and cafe\u0301."
        )
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "chars.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="Chars", text=body),),
            text=body,
            raw_sha256="1" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc), doc_id="dch", folder="pub", config=self.cfg, tokenizer=tok, svc=self.svc
        )
        parent = cut.parents[0]
        for piece in cut.pieces:
            self.assertIn(piece.text, parent.text)
            self.assertEqual(parent.text[piece.start_offset : piece.end_offset], piece.text)
        covered = set()
        for piece in cut.pieces:
            covered.update(range(piece.start_offset, piece.end_offset))
        for i, ch in enumerate(parent.text):
            if not ch.isspace():
                self.assertIn(i, covered, f"Non-space char {ch!r} at index {i} missing from all pieces")

        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        idx.add_passages_and_pieces(cut, vectors=[[1.0, 0.0]] * len(cut.pieces), model_hash="m1")
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        pt = idx.parent_text(parent.parent_id, analyst)
        hits = idx.grouped_search("Measurements", analyst, limit=5)
        self.assertEqual(len(hits), 1)
        all_hits_text = "\n".join(
            h.text for h in idx.grouped_search("Measurements cup item area Arabic rocket unknown cafe", analyst, limit=5)
        )
        for token in (*samples, "cafe\u0301"):
            self.assertIn(token, pt, f"{token!r} altered or lost in parent_text")
            self.assertIn(token, all_hits_text, f"{token!r} altered or lost in search hit text")

    def test_words_mode_preserves_line_breaks_and_spacing_exact(self) -> None:
        body = "Line1\tCol2   spaced\n\nLine2\n10\u00b2  m\u00b2"
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "ws.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="WS", text=body),),
            text=body,
            raw_sha256="2" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc), doc_id="dws", folder="pub", config=self.cfg, tokenizer=None, svc=self.svc
        )
        self.assertEqual(cut.mode, "words")
        parent = cut.parents[0]
        self.assertEqual(parent.text, body)
        self.assertEqual(cut.pieces[0].text, body)
        self.assertEqual(parent.text[cut.pieces[0].start_offset : cut.pieces[0].end_offset], cut.pieces[0].text)

    def test_never_cuts_inside_combining_mark_or_emoji_sequence(self) -> None:
        tok = self._load_real_pinned_tokenizer()
        emoji_zwj = "\U0001f468\u200d\U0001f469\u200d\U0001f467\u200d\U0001f466"
        body = " ".join([f"w{i}" for i in range(18)] + [emoji_zwj, "cafe\u0301"] + [f"t{i}" for i in range(25)])
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "seq.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="Seq", text=body),),
            text=body,
            raw_sha256="3" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc), doc_id="dseq", folder="pub", config=self.cfg, tokenizer=tok, svc=self.svc
        )
        for piece in cut.pieces:
            self.assertFalse(piece.text.startswith("\u0301"))
            self.assertFalse(piece.text.startswith("\u200d"))
            self.assertFalse(piece.text.endswith("\u200d"))
            self.assertEqual(cut.parents[0].text[piece.start_offset : piece.end_offset], piece.text)
        self.assertTrue(any(emoji_zwj in p.text for p in cut.pieces))
        self.assertTrue(any("cafe\u0301" in p.text for p in cut.pieces))

    def test_parent_text_all_visible_unchanged_and_partial_hidden_wins_overlap(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        parent_str = "open one two secret three four end"
        # p0 overlaps "secret", p1 is hidden "secret three", p2 overlaps "three"
        parent = doc_ingest.ParentPassage(
            parent_id="ov:s:0",
            doc_id="ov",
            section_label="Overlap",
            ordinal=0,
            text=parent_str,
            allowed_roles=("analyst", "hr"),
            deny_roles=(),
            admin_only=False,
            authoritative=False,
        )
        p0 = doc_ingest.PieceItem(
            piece_id="ov:s:0#p0", parent_id="ov:s:0", doc_id="ov", ordinal=0,
            text=parent_str[0:19], search_text=parent_str[0:19], structure="Overlap", token_count=4,
            allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
            start_offset=0, end_offset=19,
        )
        p1 = doc_ingest.PieceItem(
            piece_id="ov:s:0#p1", parent_id="ov:s:0", doc_id="ov", ordinal=1,
            text=parent_str[13:25], search_text=parent_str[13:25], structure="Overlap", token_count=2,
            allowed_roles=("hr",), deny_roles=(), admin_only=False, authoritative=False,
            own_allowed_roles=("hr",), start_offset=13, end_offset=25,
        )
        p2 = doc_ingest.PieceItem(
            piece_id="ov:s:0#p2", parent_id="ov:s:0", doc_id="ov", ordinal=2,
            text=parent_str[20:34], search_text=parent_str[20:34], structure="Overlap", token_count=3,
            allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
            start_offset=20, end_offset=34,
        )
        cut = doc_ingest.CutResult(mode="words", parents=(parent,), pieces=(p0, p1, p2), gated_sha256="g" * 64)
        idx.add_passages_and_pieces(cut)

        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        hr_user = doc_index.Principal(user="h", roles=frozenset({"hr"}), is_admin=False)

        self.assertEqual(idx.parent_text("ov:s:0", hr_user), parent_str)
        pt_analyst = idx.parent_text("ov:s:0", analyst)
        self.assertIn("open one two", pt_analyst)
        self.assertIn("four end", pt_analyst)
        self.assertIn("[...]", pt_analyst)
        self.assertNotIn("secret", pt_analyst)
        self.assertNotIn("three", pt_analyst)

        hits = idx.grouped_search("open", analyst, limit=5)
        self.assertEqual(len(hits), 1)
        self.assertNotIn("secret", hits[0].text)
        self.assertNotIn("three", hits[0].text)

    def test_own_rights_cut_without_overlap_prevents_keyword_and_meaning_leak(self) -> None:
        tok = self._load_real_pinned_tokenizer()
        prefix = "alpha beta gamma "
        secret = "SECRET_OVERLAP_WORD"
        suffix = " delta epsilon zeta"
        body = prefix + secret + suffix
        sec_rights = {
            0: (
                doc_ingest.PieceRightsSpan(
                    start=len(prefix),
                    end=len(prefix) + len(secret),
                    allowed_roles=("hr",),
                ),
            )
        }
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "rights.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="Rights", text=body),),
            text=body,
            raw_sha256="4" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc),
            doc_id="dr",
            folder="pub",
            config=self.cfg,
            tokenizer=tok,
            section_piece_rights=sec_rights,
            svc=self.svc,
        )
        for p in cut.pieces:
            if p.own_allowed_roles is None:
                self.assertNotIn(secret, p.text)
                self.assertNotIn(secret, p.search_text)

        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        vectors = [[1.0, 0.0] if p.own_allowed_roles is not None else [0.0, 1.0] for p in cut.pieces]
        idx.add_passages_and_pieces(cut, vectors=vectors, model_hash="m1")
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        hr_user = doc_index.Principal(user="h", roles=frozenset({"hr"}), is_admin=False)

        self.assertEqual(idx.grouped_search(secret, analyst, limit=5), [])
        hidden_ids = {p.piece_id for p in cut.pieces if p.own_allowed_roles is not None}
        meaning_hits = idx.grouped_search(secret, analyst, limit=5, query_vector=[1.0, 0.0], query_model_hash="m1")
        for h in meaning_hits:
            self.assertNotIn(secret, h.text)
            self.assertTrue(hidden_ids.isdisjoint(h.piece_ids))
        pt_analyst = idx.parent_text(cut.parents[0].parent_id, analyst)
        self.assertNotIn(secret, pt_analyst)
        self.assertIn("[...]", pt_analyst)
        self.assertEqual(idx.parent_text(cut.parents[0].parent_id, hr_user), body)

    def test_two_embed_calls_make_no_new_tokenizer_copy_and_no_truncation_toggle(self) -> None:
        import numpy as np
        from autorag.engine import embedding_adapter

        words = ["hello", "world", "short", "text", "another"]
        tok = TestStep4TokenizerCuttingVectorsAndAcl._build_word_tokenizer(self.tmp, words, max_length=32)

        class _FakeInput:
            name = "input_ids"

        class _FakeSession:
            def get_inputs(self):
                return [_FakeInput()]

            def run(self, _out, feeds):
                batch = len(feeds["input_ids"])
                return [[[1.0, 0.0]] for _ in range(batch)]

        artifacts = embedding_adapter.VerifiedModelArtifacts(
            model_dir=self.tmp,
            model_file=self.tmp / "model.onnx",
            tokenizer_file=self.tmp / "tok.json",
            dimension=2,
            model_format="onnx",
            file_hashes={},
        )
        adapter = embedding_adapter.OnnxEmbeddingAdapter(
            artifacts=artifacts,
            session=_FakeSession(),
            tokenizer=tok,
            np_module=np,
            max_seq_length=32,
            norm_epsilon=1e-12,
            svc=self.svc,
        )
        from_str_calls = 0
        orig_from_str = type(tok).from_str

        def _count_from_str(s: str):
            nonlocal from_str_calls
            from_str_calls += 1
            return orig_from_str(s)

        trunc_toggles: list[str] = []
        orig_no_trunc = tok.no_truncation
        orig_en_trunc = tok.enable_truncation

        def _spy_no_trunc():
            trunc_toggles.append("no_truncation")
            return orig_no_trunc()

        def _spy_en_trunc(*a, **kw):
            trunc_toggles.append("enable_truncation")
            return orig_en_trunc(*a, **kw)

        with mock.patch.object(type(tok), "from_str", side_effect=_count_from_str), \
             mock.patch.object(tok, "no_truncation", side_effect=_spy_no_trunc), \
             mock.patch.object(tok, "enable_truncation", side_effect=_spy_en_trunc):
            adapter.embed(["hello world"])
            adapter.embed(["another short text"])
            adapter.count_query_tokens("hello short")

        self.assertEqual(from_str_calls, 0)
        self.assertEqual(trunc_toggles, [])


class TestFix2eRightsOffsetsTokenizerMinors(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(
            self.tmp,
            documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst", "hr", "finance"]}]},
            retrieval={"chunk_max_tokens": 32, "chunk_overlap_tokens": 8},
        )

    def test_overlapping_rights_nested_admin_only_not_dropped(self) -> None:
        spans = (
            doc_ingest.PieceRightsSpan(start=0, end=100, allowed_roles=("hr",)),
            doc_ingest.PieceRightsSpan(start=20, end=30, admin_only=True),
        )
        segs = doc_ingest._split_parent_by_rights(100, spans)  # noqa: SLF001
        self.assertEqual([(s, e) for s, e, _r, _n in segs], [(0, 20), (20, 30), (30, 100)])
        mid = segs[1][2]
        self.assertIsNotNone(mid)
        self.assertEqual(mid.allowed_roles, ("hr",))
        self.assertIs(mid.admin_only, True)
        self.assertEqual(segs[0][2].allowed_roles, ("hr",))
        self.assertFalse(bool(segs[0][2].admin_only))
        self.assertEqual(segs[2][2].allowed_roles, ("hr",))
        self.assertFalse(bool(segs[2][2].admin_only))

    def test_overlapping_rights_partial_overlap_intersection_union_or(self) -> None:
        spans = (
            doc_ingest.PieceRightsSpan(start=0, end=60, allowed_roles=("hr", "analyst"), deny_roles=("intern",), admin_only=False),
            doc_ingest.PieceRightsSpan(start=40, end=100, allowed_roles=("hr", "finance"), deny_roles=("contractor",), admin_only=True),
        )
        segs = doc_ingest._split_parent_by_rights(100, spans)  # noqa: SLF001
        self.assertEqual([(s, e) for s, e, _r, _n in segs], [(0, 40), (40, 60), (60, 100)])
        mid = segs[1][2]
        self.assertIsNotNone(mid)
        self.assertEqual(mid.allowed_roles, ("hr",))
        self.assertEqual(mid.deny_roles, ("contractor", "intern"))
        self.assertIs(mid.admin_only, True)
        self.assertEqual(segs[0][2].allowed_roles, ("analyst", "hr"))
        self.assertEqual(segs[2][2].allowed_roles, ("finance", "hr"))

    def test_overlapping_rights_identical_ranges_no_crash_and_merged(self) -> None:
        spans = (
            doc_ingest.PieceRightsSpan(start=10, end=50, allowed_roles=("hr", "analyst"), deny_roles=("a",)),
            doc_ingest.PieceRightsSpan(start=10, end=50, allowed_roles=("hr", "finance"), deny_roles=("b",), admin_only=True),
        )
        segs = doc_ingest._split_parent_by_rights(60, spans)  # noqa: SLF001
        self.assertEqual([(s, e) for s, e, _r, _n in segs], [(0, 10), (10, 50), (50, 60)])
        self.assertIsNone(segs[0][2])
        self.assertIsNone(segs[2][2])
        mid = segs[1][2]
        self.assertIsNotNone(mid)
        self.assertEqual(mid.allowed_roles, ("hr",))
        self.assertEqual(mid.deny_roles, ("a", "b"))
        self.assertIs(mid.admin_only, True)

    def test_overlapping_rights_empty_intersection_means_nobody(self) -> None:
        spans = (
            doc_ingest.PieceRightsSpan(start=0, end=50, allowed_roles=("hr",)),
            doc_ingest.PieceRightsSpan(start=20, end=40, allowed_roles=("finance",)),
        )
        segs = doc_ingest._split_parent_by_rights(50, spans)  # noqa: SLF001
        self.assertEqual([(s, e) for s, e, _r, _n in segs], [(0, 20), (20, 40), (40, 50)])
        mid = segs[1][2]
        self.assertIsNotNone(mid)
        self.assertEqual(mid.allowed_roles, ())

        body = "a" * 20 + " NOBODY_SECRET_ZZZ " + "b" * 11
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "empty_inter.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="EI", text=body),),
            text=body,
            raw_sha256="e" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc),
            doc_id="dei",
            folder="pub",
            config=self.cfg,
            section_piece_rights={0: spans},
            svc=self.svc,
        )
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        idx.add_passages_and_pieces(cut)
        parent_id = cut.parents[0].parent_id
        for role in ("hr", "finance", "analyst"):
            p = doc_index.Principal(user=role, roles=frozenset({role}), is_admin=False)
            self.assertEqual(idx.grouped_search("NOBODY_SECRET_ZZZ", p, limit=5), [])
            if role == "hr":
                pt = idx.parent_text(parent_id, p)
                self.assertIn("a" * 20, pt)
                self.assertNotIn("NOBODY_SECRET_ZZZ", pt)
            else:
                with self.assertRaises(doc_ingest.DocRefusal) as ctx:
                    idx.parent_text(parent_id, p)
                self.assertEqual(ctx.exception.message_id, "MSG-DOC-11")

    def test_offsets_not_null_and_store_refuses_missing_or_out_of_range(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        cols = {
            str(r[1]): int(r[3])
            for r in idx._conn.execute("PRAGMA table_info(doc_vectors)").fetchall()  # noqa: SLF001
        }
        self.assertEqual(cols.get("start_offset"), 1)
        self.assertEqual(cols.get("end_offset"), 1)

        parent = doc_ingest.ParentPassage(
            parent_id="off:s:0", doc_id="off", section_label="S", ordinal=0,
            text="hello world", allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
        )
        for bad_start, bad_end, bad_text in (
            (None, None, "hello"),
            (0, 50, "hello"),
            (-1, 5, "hello"),
            (5, 2, "hel"),
            (0, 5, "wrong"),
        ):
            bad_piece = doc_ingest.PieceItem(
                piece_id="off:s:0#p0", parent_id="off:s:0", doc_id="off", ordinal=0,
                text=bad_text, search_text=bad_text, structure="S", token_count=1,
                allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
                start_offset=bad_start, end_offset=bad_end,
            )
            bad_cut = doc_ingest.CutResult(mode="words", parents=(parent,), pieces=(bad_piece,), gated_sha256="g" * 64)
            with self.assertRaises(doc_ingest.DocRefusal):
                idx.add_passages_and_pieces(bad_cut)

    def test_bad_piece_position_uses_msg_doc_15_and_logs_reason_without_text(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        secret_body = "CONFIDENTIAL_DOC_BODY_TOKEN_7788"
        parent = doc_ingest.ParentPassage(
            parent_id="pos:s:0", doc_id="pos", section_label="S", ordinal=0,
            text=secret_body, allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
        )
        cases = (
            (None, None, secret_body[:5], "missing_or_bool_offset"),
            (True, 5, secret_body[:5], "missing_or_bool_offset"),
            (0, 999, secret_body[:5], "out_of_range_offset"),
            (0, 5, "WRONG_TEXT_SNIPPET_9911", "text_slice_mismatch"),
        )
        for bad_start, bad_end, bad_text, expected_reason in cases:
            with self.subTest(reason=expected_reason, start=bad_start, end=bad_end):
                bad_piece = doc_ingest.PieceItem(
                    piece_id="pos:s:0#p0", parent_id="pos:s:0", doc_id="pos", ordinal=0,
                    text=bad_text, search_text=bad_text, structure="S", token_count=1,
                    allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
                    start_offset=bad_start, end_offset=bad_end,
                )
                bad_cut = doc_ingest.CutResult(mode="words", parents=(parent,), pieces=(bad_piece,), gated_sha256="g" * 64)
                with self.assertLogs("autorag.engine.doc_index", level="ERROR") as log_ctx:
                    with self.assertRaises(doc_ingest.DocRefusal) as ctx:
                        idx.add_passages_and_pieces(bad_cut)
                self.assertEqual(ctx.exception.message_id, "MSG-DOC-15")
                joined_logs = "\n".join(log_ctx.output)
                self.assertIn(expected_reason, joined_logs)
                self.assertNotIn(secret_body, joined_logs)
                self.assertNotIn(bad_text, joined_logs)

    def test_store_invariant_piece_text_equals_parent_slice(self) -> None:
        from autorag.tests.g6_tokenizer_fixture import load_pinned_tokenizer

        tok = load_pinned_tokenizer()
        body = " ".join(f"tok{i}" for i in range(60))
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / "slice.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="Slice", text=body),),
            text=body,
            raw_sha256="f" * 64,
        )
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc), doc_id="dsl", folder="pub", config=self.cfg, tokenizer=tok, svc=self.svc
        )
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        idx.add_passages_and_pieces(cut, vectors=[[1.0, 0.0]] * len(cut.pieces), model_hash="m1")
        rows = idx._conn.execute(  # noqa: SLF001
            "SELECT v.text, v.start_offset, v.end_offset, p.text "
            "FROM doc_vectors v JOIN doc_parents p ON p.parent_id = v.parent_id"
        ).fetchall()
        self.assertGreater(len(rows), 1)
        for piece_text, s, e, parent_text in rows:
            self.assertIsNotNone(s)
            self.assertIsNotNone(e)
            self.assertEqual(parent_text[s:e], piece_text)

    def test_gap_marker_only_for_non_space_or_hidden_and_same_mark(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        parent_str = "alpha beta gamma delta"
        parent = doc_ingest.ParentPassage(
            parent_id="gm:s:0", doc_id="gm", section_label="G", ordinal=0,
            text=parent_str, allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
        )
        p0 = doc_ingest.PieceItem(
            piece_id="gm:s:0#p0", parent_id="gm:s:0", doc_id="gm", ordinal=0,
            text="alpha", search_text="alpha", structure="G", token_count=1,
            allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
            start_offset=0, end_offset=5,
        )
        p1 = doc_ingest.PieceItem(
            piece_id="gm:s:0#p1", parent_id="gm:s:0", doc_id="gm", ordinal=1,
            text="beta", search_text="beta", structure="G", token_count=1,
            allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
            start_offset=6, end_offset=10,
        )
        p2 = doc_ingest.PieceItem(
            piece_id="gm:s:0#p2", parent_id="gm:s:0", doc_id="gm", ordinal=2,
            text="gamma", search_text="gamma", structure="G", token_count=1,
            allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
            start_offset=11, end_offset=16,
        )
        p3 = doc_ingest.PieceItem(
            piece_id="gm:s:0#p3", parent_id="gm:s:0", doc_id="gm", ordinal=3,
            text="delta", search_text="delta", structure="G", token_count=1,
            allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
            start_offset=17, end_offset=22,
        )
        idx.add_passages_and_pieces(doc_ingest.CutResult(mode="words", parents=(parent,), pieces=(p0, p1, p2, p3), gated_sha256="g" * 64))
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        gap_marker = str(self.svc.engine_setting("doc_retrieval", "hidden_gap_marker"))

        adj_hits = idx.grouped_search("alpha beta", analyst, limit=5)
        self.assertEqual(len(adj_hits), 1)
        self.assertEqual(adj_hits[0].text, "alpha beta")
        self.assertNotIn(gap_marker, adj_hits[0].text)

        non_space_hits = idx.grouped_search("alpha gamma", analyst, limit=5)
        self.assertEqual(len(non_space_hits), 1)
        self.assertEqual(non_space_hits[0].text, f"alpha{gap_marker}gamma")

        p1_hid = doc_ingest.PieceItem(
            piece_id="gmh:s:0#p1", parent_id="gmh:s:0", doc_id="gmh", ordinal=1,
            text="beta", search_text="beta", structure="G", token_count=1,
            allowed_roles=("hr",), deny_roles=(), admin_only=False, authoritative=False,
            own_allowed_roles=("hr",), start_offset=6, end_offset=10,
        )
        p_hid = doc_ingest.ParentPassage(
            parent_id="gmh:s:0", doc_id="gmh", section_label="G", ordinal=0,
            text=parent_str, allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
        )
        p0_h = doc_ingest.PieceItem(
            piece_id="gmh:s:0#p0", parent_id="gmh:s:0", doc_id="gmh", ordinal=0,
            text="alpha", search_text="alpha", structure="G", token_count=1,
            allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
            start_offset=0, end_offset=5,
        )
        p2_h = doc_ingest.PieceItem(
            piece_id="gmh:s:0#p2", parent_id="gmh:s:0", doc_id="gmh", ordinal=2,
            text="gamma", search_text="gamma", structure="G", token_count=1,
            allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
            start_offset=11, end_offset=16,
        )
        idx.add_passages_and_pieces(doc_ingest.CutResult(mode="words", parents=(p_hid,), pieces=(p0_h, p1_hid, p2_h), gated_sha256="g" * 64))
        self.assertEqual(idx.parent_text("gmh:s:0", analyst), f"alpha{gap_marker}gamma")

    def test_grouped_search_loads_parent_text_only_for_returned_hits(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        for i in range(5):
            text = f"commonword parent_{i}"
            parent = doc_ingest.ParentPassage(
                parent_id=f"d{i}:s:0", doc_id=f"d{i}", section_label=f"S{i}", ordinal=0,
                text=text, allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
            )
            piece = doc_ingest.PieceItem(
                piece_id=f"d{i}:s:0#p0", parent_id=f"d{i}:s:0", doc_id=f"d{i}", ordinal=0,
                text=text, search_text=text, structure=f"S{i}", token_count=2,
                allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
                start_offset=0, end_offset=len(text),
            )
            idx.add_passages_and_pieces(doc_ingest.CutResult(mode="words", parents=(parent,), pieces=(piece,), gated_sha256="g" * 64))

        sql_log: list[str] = []
        idx._conn.set_trace_callback(sql_log.append)  # noqa: SLF001
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        hits = idx.grouped_search("commonword", analyst, limit=2)
        idx._conn.set_trace_callback(None)  # noqa: SLF001
        self.assertEqual(len(hits), 2)
        parent_selects = [q for q in sql_log if "FROM doc_parents" in q]
        self.assertEqual(len(parent_selects), 1)
        self.assertIn("WHERE parent_id IN", parent_selects[0])


class _ConnSelectHookProxy:
    """Thin proxy over sqlite3.Connection that runs a one-shot hook after a matching SELECT."""

    def __init__(self, real_conn: sqlite3.Connection, trigger_substring: str, hook: object) -> None:
        self._real = real_conn
        self._trigger = trigger_substring
        self._hook = hook
        self._fired = False

    def execute(self, sql: str, *args: object, **kwargs: object) -> sqlite3.Cursor:
        cur = self._real.execute(sql, *args, **kwargs)
        if not self._fired and self._trigger in sql:
            self._fired = True
            self._hook()  # type: ignore[operator]
        return cur

    def __getattr__(self, name: str) -> object:
        return getattr(self._real, name)


class TestFix2hReadTransactionsAndNoWrites(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(
            self.tmp,
            documents={"folder_scopes": [{"folder": "pub", "roles": ["analyst", "hr"]}]},
            retrieval={"chunk_max_tokens": 32, "chunk_overlap_tokens": 8},
        )

    def _make_cut(self, doc_id: str, text: str, *, raw_sha: str, roles: tuple[str, ...] = ("analyst",)):
        doc = doc_ingest.ExtractedDocument(
            source_path=self.tmp / f"{doc_id}.md",
            format_name="md",
            sections=(doc_ingest.ExtractedSection(label="S", text=text),),
            text=text,
            raw_sha256=raw_sha,
        )
        return doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc),
            doc_id=doc_id,
            folder="pub",
            config=self.cfg,
            svc=self.svc,
        )

    def _make_chunk(self, chunk_id: str, doc_id: str, text: str, roles: tuple[str, ...] = ("analyst",)):
        return doc_ingest.Chunk(
            chunk_id=chunk_id,
            doc_id=doc_id,
            ordinal=0,
            start=0,
            end=len(text),
            text=text,
            search_text=text,
            structure="S",
            content_hash="c" * 64,
            folder="pub",
            allowed_roles=roles,
            deny_roles=(),
            admin_only=False,
            authoritative=False,
        )

    def test_no_open_transaction_after_every_public_read_refusal_and_error(self) -> None:
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        idx.add([self._make_chunk("d0#c0", "d0", "alpha keyword body")])
        cut = self._make_cut("d1", "alpha keyword passage", raw_sha="1" * 64)
        idx.add_passages_and_pieces(cut, config=self.cfg, source_path="d1.md", content_hash="1" * 64)
        parent_id = cut.parents[0].parent_id

        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        outsider = doc_index.Principal(user="o", roles=frozenset({"guest"}), is_admin=False)

        # Normal read paths
        self.assertEqual(len(idx.search("alpha", analyst, limit=5)), 1)
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001
        self.assertEqual(idx.search("alpha", outsider, limit=5), [])
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001
        self.assertEqual(len(idx.grouped_search("alpha", analyst, limit=5)), 1)
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001
        self.assertEqual(idx.grouped_search("alpha", outsider, limit=5), [])
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001
        self.assertIn("alpha", idx.parent_text(parent_id, analyst))
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001
        self.assertIn("alpha", idx.chunk_text("d0#c0", analyst))
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001
        self.assertIsNotNone(idx.index_status())
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001
        self.assertGreaterEqual(idx.current_change_seq(), 1)
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001
        self.assertIsInstance(idx.reconcile_model_return("m1"), str)
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001

        # Refusal paths
        with self.assertRaises(doc_ingest.DocRefusal):
            idx.parent_text(parent_id, outsider)
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001
        with self.assertRaises(doc_ingest.DocRefusal):
            idx.chunk_text("d0#c0", outsider)
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001
        with self.assertRaises(doc_ingest.DocRefusal):
            idx.grouped_search("alpha", analyst, limit=5, query_vector=[1.0, 0.0])
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001

        # Error paths
        class _BoomProvider(doc_index.EmbeddingProvider):
            model_hash = "tokens"  # the patched meta below answers "tokens" for every key, incl. the stored hash

            @property
            def dimension(self) -> int:
                return 2

            def embed(self, texts):
                raise RuntimeError("embed boom")

        with mock.patch.object(idx, "_get_meta", return_value="tokens"):
            with self.assertRaises(RuntimeError):
                idx.grouped_search("alpha", analyst, limit=5, provider=_BoomProvider())
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001

        with mock.patch.object(doc_index, "may_see", side_effect=RuntimeError("acl boom")):
            with self.assertRaises(RuntimeError):
                idx.parent_text(parent_id, analyst)
        self.assertFalse(idx._conn.in_transaction)  # noqa: SLF001

    def test_question_rebuild_question_single_and_two_connections(self) -> None:
        db_path = self.tmp / "qrq.sqlite"
        idx_a = doc_index.DocIndex(db_path, svc=self.svc)
        idx_b = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(idx_a.close)
        self.addCleanup(idx_b.close)
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)

        idx_a.add([self._make_chunk("c0", "dc", "chunkterm hello")])
        cut_v1 = self._make_cut("d1", "oldterm alpha", raw_sha="1" * 64)
        idx_a.add_passages_and_pieces(cut_v1, config=self.cfg, source_path="d1.md", content_hash="1" * 64)

        # Single connection: question -> rebuild -> question
        self.assertEqual(len(idx_a.search("chunkterm", analyst, limit=5)), 1)
        self.assertEqual([h.doc_id for h in idx_a.grouped_search("oldterm", analyst, limit=5)], ["d1"])
        cut_v2 = self._make_cut("d1", "midterm beta", raw_sha="2" * 64)
        idx_a.rebuild_index_atomic(
            [(cut_v2, None, "d1.md", "2" * 64)],
            config=self.cfg,
            start_seq=idx_a.current_change_seq(),
        )
        self.assertEqual(idx_a.grouped_search("oldterm", analyst, limit=5), [])
        self.assertEqual([h.doc_id for h in idx_a.grouped_search("midterm", analyst, limit=5)], ["d1"])

        # Two connections: question on A -> rebuild on B -> question on A
        self.assertEqual(len(idx_a.search("chunkterm", analyst, limit=5)), 1)
        self.assertEqual([h.doc_id for h in idx_a.grouped_search("midterm", analyst, limit=5)], ["d1"])
        cut_v3 = self._make_cut("d1", "newterm gamma", raw_sha="3" * 64)
        idx_b.rebuild_index_atomic(
            [(cut_v3, None, "d1.md", "3" * 64)],
            config=self.cfg,
            start_seq=idx_b.current_change_seq(),
        )
        self.assertEqual(idx_a.grouped_search("midterm", analyst, limit=5), [])
        self.assertEqual([h.doc_id for h in idx_a.grouped_search("newterm", analyst, limit=5)], ["d1"])

    def test_delete_and_acl_change_on_conn_a_visible_on_conn_b(self) -> None:
        db_path = self.tmp / "sync_ab.sqlite"
        idx_a = doc_index.DocIndex(db_path, svc=self.svc)
        idx_b = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(idx_a.close)
        self.addCleanup(idx_b.close)
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        hr = doc_index.Principal(user="h", roles=frozenset({"hr"}), is_admin=False)

        cut1 = self._make_cut("d1", "deltoken content", raw_sha="1" * 64)
        cut2 = self._make_cut("d2", "acltoken content", raw_sha="2" * 64)
        idx_a.add_passages_and_pieces(cut1, config=self.cfg, source_path="d1.md", content_hash="1" * 64)
        idx_a.add_passages_and_pieces(cut2, config=self.cfg, source_path="d2.md", content_hash="2" * 64)

        self.assertEqual([h.doc_id for h in idx_b.grouped_search("deltoken", analyst, limit=5)], ["d1"])
        self.assertEqual([h.doc_id for h in idx_b.grouped_search("acltoken", analyst, limit=5)], ["d2"])

        idx_a.delete_document("d1")
        self.assertEqual(idx_b.grouped_search("deltoken", analyst, limit=5), [])

        idx_a.update_document_acl("d2", allowed_roles=("hr",), deny_roles=(), admin_only=False)
        self.assertEqual(idx_b.grouped_search("acltoken", analyst, limit=5), [])
        self.assertEqual([h.doc_id for h in idx_b.grouped_search("acltoken", hr, limit=5)], ["d2"])

    def test_swap_injected_between_selects_never_mixes_old_positions_with_new_text(self) -> None:
        db_path = self.tmp / "swap_race.sqlite"
        idx_reader = doc_index.DocIndex(db_path, svc=self.svc)
        idx_writer = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(idx_reader.close)
        self.addCleanup(idx_writer.close)
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)

        old_text = "OLD_PUBLIC_AAA OLD_HIDDEN_BBB"
        new_text = "NEW_HIDDEN_XXX NEW_PUBLIC_YYY"
        parent_id = "race:s:0"

        old_parent = doc_ingest.ParentPassage(
            parent_id=parent_id, doc_id="race", section_label="S", ordinal=0,
            text=old_text, allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
        )
        old_p0 = doc_ingest.PieceItem(
            piece_id="race:s:0#p0", parent_id=parent_id, doc_id="race", ordinal=0,
            text="OLD_PUBLIC_AAA", search_text="OLD_PUBLIC_AAA", structure="S", token_count=1,
            allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
            own_allowed_roles=("analyst",), start_offset=0, end_offset=14,
        )
        old_p1 = doc_ingest.PieceItem(
            piece_id="race:s:0#p1", parent_id=parent_id, doc_id="race", ordinal=1,
            text="OLD_HIDDEN_BBB", search_text="OLD_HIDDEN_BBB", structure="S", token_count=1,
            allowed_roles=("hr",), deny_roles=(), admin_only=False, authoritative=False,
            own_allowed_roles=("hr",), start_offset=15, end_offset=29,
        )
        old_cut = doc_ingest.CutResult(mode="words", parents=(old_parent,), pieces=(old_p0, old_p1), gated_sha256="a" * 64)

        new_parent = doc_ingest.ParentPassage(
            parent_id=parent_id, doc_id="race", section_label="S", ordinal=0,
            text=new_text, allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False, authoritative=False,
        )
        new_p0 = doc_ingest.PieceItem(
            piece_id="race:s:0#p0", parent_id=parent_id, doc_id="race", ordinal=0,
            text="NEW_HIDDEN_XXX", search_text="NEW_HIDDEN_XXX", structure="S", token_count=1,
            allowed_roles=("hr",), deny_roles=(), admin_only=False, authoritative=False,
            own_allowed_roles=("hr",), start_offset=0, end_offset=14,
        )
        new_p1 = doc_ingest.PieceItem(
            piece_id="race:s:0#p1", parent_id=parent_id, doc_id="race", ordinal=1,
            text="NEW_PUBLIC_YYY", search_text="NEW_PUBLIC_YYY", structure="S", token_count=1,
            allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
            own_allowed_roles=("analyst",), start_offset=15, end_offset=29,
        )
        new_cut = doc_ingest.CutResult(mode="words", parents=(new_parent,), pieces=(new_p0, new_p1), gated_sha256="b" * 64)

        idx_writer.add_passages_and_pieces(old_cut, config=self.cfg, source_path="race.md", content_hash="a" * 64)

        swap_errors: list[Exception] = []

        def _inject_swap() -> None:
            try:
                idx_writer.rebuild_index_atomic(
                    [(new_cut, None, "race.md", "b" * 64)],
                    config=self.cfg,
                    start_seq=idx_writer.current_change_seq(),
                )
            except sqlite3.OperationalError as exc:
                swap_errors.append(exc)

        real_conn = idx_reader._conn  # noqa: SLF001
        idx_reader._conn = _ConnSelectHookProxy(real_conn, "FROM doc_parents", _inject_swap)  # type: ignore[assignment]  # noqa: SLF001
        try:
            text_seen = idx_reader.parent_text(parent_id, analyst)
        finally:
            idx_reader._conn = real_conn  # noqa: SLF001

        self.assertFalse(idx_reader._conn.in_transaction)  # noqa: SLF001
        self.assertEqual(text_seen, "OLD_PUBLIC_AAA")
        self.assertNotIn("OLD_HIDDEN_BBB", text_seen)
        self.assertNotIn("NEW_HIDDEN_XXX", text_seen)

        # Same check for grouped_search: inject swap after reading doc_vectors, before reading doc_parents.
        swap_errors.clear()
        idx_reader._conn = _ConnSelectHookProxy(real_conn, "FROM doc_vectors", _inject_swap)  # type: ignore[assignment]  # noqa: SLF001
        try:
            hits = idx_reader.grouped_search("OLD_PUBLIC_AAA", analyst, limit=5)
        finally:
            idx_reader._conn = real_conn  # noqa: SLF001

        self.assertFalse(idx_reader._conn.in_transaction)  # noqa: SLF001
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].text, "OLD_PUBLIC_AAA")
        self.assertNotIn("NEW_HIDDEN_XXX", hits[0].text)
        self.assertNotIn("OLD_HIDDEN_BBB", hits[0].text)

        # After the read transaction ends, a rebuild on writer succeeds and reader sees new consistent state.
        idx_writer.rebuild_index_atomic(
            [(new_cut, None, "race.md", "b" * 64)],
            config=self.cfg,
            start_seq=idx_writer.current_change_seq(),
        )
        self.assertEqual(idx_reader.parent_text(parent_id, analyst), "NEW_PUBLIC_YYY")

    def test_grouped_search_releases_tx_during_embed_and_sees_concurrent_delete(self) -> None:
        db_path = self.tmp / "embed_no_tx.sqlite"
        idx_reader = doc_index.DocIndex(db_path, svc=self.svc)
        idx_writer = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(idx_reader.close)
        self.addCleanup(idx_writer.close)
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)

        def _make_tok_cut(doc_id: str, text: str, sha: str) -> doc_ingest.CutResult:
            par = doc_ingest.ParentPassage(
                parent_id=f"{doc_id}:s:0", doc_id=doc_id, section_label="S", ordinal=0,
                text=text, allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
            )
            pc = doc_ingest.PieceItem(
                piece_id=f"{doc_id}:s:0#p0", parent_id=f"{doc_id}:s:0", doc_id=doc_id, ordinal=0,
                text=text, search_text=text, structure="S", token_count=2,
                allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
                start_offset=0, end_offset=len(text),
            )
            return doc_ingest.CutResult(mode="tokens", parents=(par,), pieces=(pc,), gated_sha256=sha)

        idx_writer.add_passages_and_pieces(_make_tok_cut("d1", "alpha vanished", "1" * 64), vectors=[[1.0, 0.0]], model_hash="m1")
        idx_writer.add_passages_and_pieces(_make_tok_cut("d2", "alpha kept", "2" * 64), vectors=[[1.0, 0.0]], model_hash="m1")

        seen: dict[str, object] = {"in_tx": None, "deleted": False, "calls": 0}

        class _HookProvider(doc_index.EmbeddingProvider):
            model_hash = "m1"

            @property
            def dimension(self) -> int:
                return 2

            def embed(self, texts):
                seen["calls"] = int(seen["calls"]) + 1
                seen["in_tx"] = idx_reader._conn.in_transaction  # noqa: SLF001
                idx_writer.delete_document("d1")
                seen["deleted"] = True
                return [[1.0, 0.0] for _ in texts]

        hits = idx_reader.grouped_search("alpha", analyst, limit=5, provider=_HookProvider())
        self.assertEqual(seen["calls"], 1)
        self.assertFalse(seen["in_tx"])
        self.assertTrue(seen["deleted"])
        self.assertEqual([h.doc_id for h in hits], ["d2"])

    def test_grouped_search_retries_once_on_model_hash_change_then_refuses_msg_doc_16(self) -> None:
        db_path = self.tmp / "embed_hash_race.sqlite"
        idx_reader = doc_index.DocIndex(db_path, svc=self.svc)
        idx_writer = doc_index.DocIndex(db_path, svc=self.svc)
        self.addCleanup(idx_reader.close)
        self.addCleanup(idx_writer.close)
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)

        def _make_tok_cut(doc_id: str, text: str, sha: str) -> doc_ingest.CutResult:
            par = doc_ingest.ParentPassage(
                parent_id=f"{doc_id}:s:0", doc_id=doc_id, section_label="S", ordinal=0,
                text=text, allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
            )
            pc = doc_ingest.PieceItem(
                piece_id=f"{doc_id}:s:0#p0", parent_id=f"{doc_id}:s:0", doc_id=doc_id, ordinal=0,
                text=text, search_text=text, structure="S", token_count=2,
                allowed_roles=("analyst",), deny_roles=(), admin_only=False, authoritative=False,
                start_offset=0, end_offset=len(text),
            )
            return doc_ingest.CutResult(mode="tokens", parents=(par,), pieces=(pc,), gated_sha256=sha)

        idx_writer.add_passages_and_pieces(_make_tok_cut("d1", "gamma policy", "1" * 64), vectors=[[1.0, 0.0]], model_hash="m1")

        # 1) Provider whose model_hash differs from index refuses before embedding (never compares two models).
        mismatch_calls = {"n": 0}

        class _MismatchProvider(doc_index.EmbeddingProvider):
            model_hash = "m_other"

            @property
            def dimension(self) -> int:
                return 2

            def embed(self, texts):
                mismatch_calls["n"] += 1
                return [[1.0, 0.0] for _ in texts]

        with self.assertRaises(doc_ingest.DocRefusal) as ctx_mismatch:
            idx_reader.grouped_search("gamma", analyst, limit=5, provider=_MismatchProvider())
        self.assertEqual(ctx_mismatch.exception.message_id, "MSG-DOC-16")
        self.assertEqual(mismatch_calls["n"], 0)

        # 2) Model hash changes once during first embed -> retries once with current model and succeeds.
        retry_calls = {"n": 0}

        class _FlipOnceProvider(doc_index.EmbeddingProvider):
            model_hash = "m1"

            @property
            def dimension(self) -> int:
                return 2

            def embed(self, texts):
                retry_calls["n"] += 1
                if retry_calls["n"] == 1:
                    idx_writer.add_passages_and_pieces(
                        _make_tok_cut("d1", "gamma policy", "2" * 64),
                        vectors=[[1.0, 0.0]],
                        model_hash="m2",
                    )
                    self.model_hash = "m2"
                return [[1.0, 0.0] for _ in texts]

        hits = idx_reader.grouped_search("gamma", analyst, limit=5, provider=_FlipOnceProvider())
        self.assertEqual(retry_calls["n"], 2)
        self.assertEqual([h.doc_id for h in hits], ["d1"])

        # 3) Model hash changes during BOTH embeds -> refuses with MSG-DOC-16.
        churn_calls = {"n": 0}

        class _AlwaysFlipProvider(doc_index.EmbeddingProvider):
            model_hash = "m2"

            @property
            def dimension(self) -> int:
                return 2

            def embed(self, texts):
                churn_calls["n"] += 1
                new_h = f"m_churn_{churn_calls['n']}"
                idx_writer.add_passages_and_pieces(
                    _make_tok_cut("d1", "gamma policy", "3" * 64),
                    vectors=[[1.0, 0.0]],
                    model_hash=new_h,
                )
                self.model_hash = new_h
                return [[1.0, 0.0] for _ in texts]

        with self.assertRaises(doc_ingest.DocRefusal) as ctx_churn:
            idx_reader.grouped_search("gamma", analyst, limit=5, provider=_AlwaysFlipProvider())
        self.assertEqual(ctx_churn.exception.message_id, "MSG-DOC-16")
        self.assertEqual(churn_calls["n"], 2)


class TestFix2mExtractionDoesNotDropOrMisplaceContent(unittest.TestCase):
    """Fix 2m: DOCX document order, PDF pages without text, Markdown sections."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp)

    def test_docx_table_belongs_to_the_heading_above_it(self) -> None:
        import docx

        document = docx.Document()
        document.add_heading("Revenue", level=1)
        table = document.add_table(rows=1, cols=1)
        table.cell(0, 0).text = "100"
        document.add_heading("Expenses", level=1)
        document.add_paragraph("20")
        path = self.tmp / "order.docx"
        document.save(str(path))

        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        by_label = {sec.label: sec.text for sec in doc.sections}
        self.assertEqual(by_label.get("Revenue"), "100")
        self.assertEqual(by_label.get("Expenses"), "20")

    def test_docx_nested_table_text_is_read_in_place(self) -> None:
        import docx

        document = docx.Document()
        document.add_heading("Revenue", level=1)
        outer = document.add_table(rows=1, cols=1)
        cell = outer.cell(0, 0)
        cell.text = "outer-cell"
        inner = cell.add_table(rows=1, cols=2)
        inner.cell(0, 0).text = "nested-a"
        inner.cell(0, 1).text = "nested-b"
        document.add_heading("Expenses", level=1)
        document.add_paragraph("20")
        path = self.tmp / "nested.docx"
        document.save(str(path))

        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        by_label = {sec.label: sec.text for sec in doc.sections}
        sep = str(self.svc.engine_setting("doc_ingest", "xlsx_cell_separator"))
        nested_sep = str(self.svc.engine_setting("doc_ingest", "nested_table_cell_separator"))
        # fix 2p: a nested table stays INSIDE its cell, on the same line (was: a separate line after the row)
        self.assertEqual(by_label.get("Revenue"), "outer-cell " + nested_sep.join(["nested-a", "nested-b"]))
        self.assertEqual(by_label.get("Expenses"), "20")

    def test_pdf_page_without_text_becomes_a_marker_section_not_a_silent_gap(self) -> None:
        from autorag.tests.fixtures.g6 import builders

        marker = str(self.svc.engine_setting("doc_ingest", "pdf_unreadable_marker"))
        path = builders.make_pdf_streams(
            self.tmp / "mixed.pdf",
            streams=["BT /F1 12 Tf 72 720 Td (alpha words) Tj ET", "0 0 100 100 re f", ""],
        )
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        self.assertEqual([s.label for s in doc.sections], ["Page 1", "Page 2"])  # page 3 holds nothing: skipped
        self.assertEqual(doc.sections[1].text, marker)
        self.assertEqual(doc.unread_pages, (2,))
        self.assertIn(marker, doc.text)

        # Only pages without text (even with a drawing on them): MSG-DOC-02 as before.
        scan_only = builders.make_pdf_streams(self.tmp / "scan.pdf", streams=["0 0 100 100 re f"])
        with self.assertRaises(doc_ingest.DocRefusal) as ctx:
            doc_ingest.extract_document(scan_only, config=self.cfg, svc=self.svc)
        self.assertEqual(ctx.exception.message_id, "UI-SOURCE-OCR-PAGE-UNREADABLE")  # it may be a scan

        # The marker is shown in the parent text but its words never match a keyword search.
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc), doc_id="dm", folder="pub", config=self.cfg, tokenizer=None, svc=self.svc
        )
        marker_pieces = [p for p in cut.pieces if p.text == marker]
        self.assertEqual(len(marker_pieces), 1)
        self.assertNotIn("scan", marker_pieces[0].search_text.lower())
        self.assertIn("page 2", marker_pieces[0].search_text.lower())
        self.assertTrue(any(marker in par.text for par in cut.parents))

    def test_markdown_is_split_at_headings_outside_code_and_loses_no_text(self) -> None:
        body = (
            "Intro line\n"
            "# Alpha\n"
            "alpha body\n"
            "```\n"
            "# not a heading\n"
            "```\n"
            "## Beta\n"
            "## Empty heading\n"
            "Setext Title\n"
            "============\n"
            "setext body\n"
        )
        path = _write(self.tmp, "notes.md", body)
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        self.assertEqual(
            [s.label for s in doc.sections], ["notes", "Alpha", "Beta", "Empty heading", "Setext Title"]
        )
        by_label = {s.label: s.text for s in doc.sections}
        self.assertIn("# not a heading", by_label["Alpha"])
        self.assertEqual(by_label["Beta"], "## Beta")  # a heading without a body stays findable
        on_disk = path.read_bytes()  # (Windows writes CRLF; the document text must equal the file text exactly)
        self.assertEqual(doc.text, on_disk.decode("utf-8"))  # whole text and hash unchanged
        self.assertEqual(doc.raw_sha256, hashlib.sha256(on_disk).hexdigest())
        joined = "\n".join(s.text for s in doc.sections)
        for line in body.splitlines():
            self.assertIn(line, joined)

        # Parents never cross a section border.
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc), doc_id="dn", folder="pub", config=self.cfg, tokenizer=None, svc=self.svc
        )
        self.assertEqual(len(cut.parents), len(doc.sections))
        alpha_parent = next(p for p in cut.parents if p.section_label == "Alpha")
        self.assertNotIn("setext body", alpha_parent.text)
        self.assertNotIn("Intro line", alpha_parent.text)

        # .txt stays one section.
        txt = _write(self.tmp, "notes.txt", body)
        self.assertEqual(len(doc_ingest.extract_document(txt, config=self.cfg, svc=self.svc).sections), 1)


class TestFix2oTableColumnsStayAligned(unittest.TestCase):
    """Fix 2o: an empty cell never shifts a value to another column (XLSX and DOCX share one row renderer).

    Tests marked GUARD already pass on b46de2e; all others fail there.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp)
        self.sep = str(self.svc.engine_setting("doc_ingest", "xlsx_cell_separator"))
        self.tok = str(self.svc.engine_setting("doc_ingest", "table_empty_cell_token"))

    def _row(self, *cells: object) -> str:
        return self.sep.join(self.tok if c is None else str(c) for c in cells)

    def _xlsx_text(self, build) -> str:
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Sheet"
        build(ws)
        path = self.tmp / "t.xlsx"
        wb.save(str(path))
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        self.assertEqual([s.label for s in doc.sections], ["Sheet"])
        return doc.sections[0].text

    # ---- XLSX ----
    def test_xlsx_gap_in_the_middle_keeps_the_column(self) -> None:
        def build(ws) -> None:
            ws.append(["Region", "Jan", "Feb", "Mar"])
            ws.append(["East", None, 20, 30])

        self.assertEqual(self._xlsx_text(build), "\n".join([self._row("Region", "Jan", "Feb", "Mar"), self._row("East", None, 20, 30)]))

    def test_xlsx_gap_at_the_start_keeps_the_column(self) -> None:
        def build(ws) -> None:
            ws.append(["Region", "Jan"])
            ws.append([None, 5])

        self.assertEqual(self._xlsx_text(build), "\n".join([self._row("Region", "Jan"), self._row(None, 5)]))

    def test_xlsx_gap_at_the_end_writes_nothing_after_the_last_value_GUARD(self) -> None:
        def build(ws) -> None:
            ws.append(["Region", "Jan", "Feb"])
            ws.append(["East", 10, None])

        self.assertEqual(self._xlsx_text(build), "\n".join([self._row("Region", "Jan", "Feb"), self._row("East", 10)]))

    def test_xlsx_merged_header_keeps_its_width(self) -> None:
        def build(ws) -> None:
            ws.append(["Region", "Q1"])
            ws.merge_cells("B1:C1")
            ws.append(["East", 1, 2])

        self.assertEqual(self._xlsx_text(build), "\n".join([self._row("Region", "Q1", None), self._row("East", 1, 2)]))

    def test_xlsx_vertical_merge_keeps_its_height(self) -> None:
        def build(ws) -> None:
            ws.append(["Region", "Val"])
            ws.append(["East", 1])
            ws.append([None, 2])
            ws.merge_cells("A2:A3")

        self.assertEqual(
            self._xlsx_text(build), "\n".join([self._row("Region", "Val"), self._row("East", 1), self._row(None, 2)])
        )

    def test_xlsx_line_break_and_tab_in_a_cell_become_one_space(self) -> None:
        def build(ws) -> None:
            ws.append(["Name", "Note"])
            ws.append(["East", "a\nb\tc"])

        self.assertEqual(self._xlsx_text(build), "\n".join([self._row("Name", "Note"), self._row("East", "a b c")]))

    def test_xlsx_column_empty_for_the_whole_sheet_is_left_out_GUARD(self) -> None:
        def build(ws) -> None:
            ws.append([None, "Jan", "Feb"])
            ws.append([None, 1, 2])

        self.assertEqual(self._xlsx_text(build), "\n".join([self._row("Jan", "Feb"), self._row(1, 2)]))

    def test_xlsx_hidden_single_column_is_left_out(self) -> None:
        def build(ws) -> None:
            ws.append(["A", "B", "C"])
            ws.append([1, 2, 3])
            ws.column_dimensions["B"].hidden = True

        self.assertEqual(self._xlsx_text(build), "\n".join([self._row("A", "C"), self._row(1, 3)]))

    def test_xlsx_hidden_group_of_columns_is_left_out_whole(self) -> None:
        def build(ws) -> None:
            ws.append(["A", "B", "C", "D"])
            ws.append([1, 2, 3, 4])
            ws.column_dimensions.group("B", "C", hidden=True)  # ONE dimension "B" with min=2 max=3

        self.assertEqual(self._xlsx_text(build), "\n".join([self._row("A", "D"), self._row(1, 4)]))

    def test_xlsx_uncached_formula_in_a_hidden_column_is_not_reported(self) -> None:
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Sheet"
        ws["A1"] = "k"
        ws["A2"] = "v"
        ws["B2"] = "=SUM(1,2)"
        ws.column_dimensions["B"].hidden = True
        path = self.tmp / "hf.xlsx"
        wb.save(str(path))
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        self.assertEqual(doc.sections[0].text, "k\nv")
        self.assertFalse(doc.sections[0].has_uncached_formula)
        self.assertEqual(doc.sections[0].uncached_formula_cells, ())

    def test_xlsx_zero_stays_zero_and_is_never_the_empty_token_GUARD(self) -> None:
        def build(ws) -> None:
            ws.append(["x", "n"])
            ws.append(["a", 0])
            ws.append(["b", None])

        text = self._xlsx_text(build)
        self.assertEqual(text, "\n".join([self._row("x", "n"), self._row("a", 0), self._row("b")]))
        self.assertNotEqual(self.tok, "0")

    def test_cutting_a_table_with_a_leading_gap_keeps_every_rows_token(self) -> None:
        from autorag.tests.fixtures.g6 import builders

        svc, cfg = _config(self.tmp, retrieval={"chunk_max_tokens": 32, "chunk_overlap_tokens": 0})
        rows: list[list[object]] = [["Region", "Jan", "Feb", "Mar"]] + [[None, i, 20, 30] for i in range(1, 61)]
        path = builders.make_xlsx(self.tmp / "long.xlsx", sheets={"Sheet": rows})
        doc = doc_ingest.extract_document(path, config=cfg, svc=svc)
        cut = doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=svc), doc_id="dt", folder="pub", config=cfg, tokenizer=None, svc=svc
        )
        self.assertGreater(len(cut.pieces), 5)
        words = [w for p in cut.pieces for w in p.text.split()]
        self.assertEqual(len(words), len(doc.text.split()))  # overlap 0: the pieces partition the words
        self.assertEqual(words.count(self.tok), 60)  # one token per data row, none lost at a piece border

    # ---- DOCX ----
    def _docx_text(self, build) -> str:
        import docx

        document = docx.Document()
        build(document)
        path = self.tmp / "t.docx"
        document.save(str(path))
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        self.assertEqual(len(doc.sections), 1)
        return doc.sections[0].text

    @staticmethod
    def _fill(table, rows: list[list[str]]) -> None:
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                if value:
                    table.cell(r, c).text = value

    def test_docx_gap_in_the_middle_keeps_the_column(self) -> None:
        def build(document) -> None:
            table = document.add_table(rows=2, cols=4)
            self._fill(table, [["Region", "Jan", "Feb", "Mar"], ["East", "", "20", "30"]])

        self.assertEqual(self._docx_text(build), "\n".join([self._row("Region", "Jan", "Feb", "Mar"), self._row("East", None, 20, 30)]))

    def test_docx_gap_at_the_start_keeps_the_column(self) -> None:
        def build(document) -> None:
            table = document.add_table(rows=2, cols=2)
            self._fill(table, [["Region", "Jan"], ["", "5"]])

        self.assertEqual(self._docx_text(build), "\n".join([self._row("Region", "Jan"), self._row(None, 5)]))

    def test_docx_gap_at_the_end_writes_nothing_after_the_last_value_GUARD(self) -> None:
        def build(document) -> None:
            table = document.add_table(rows=2, cols=3)
            self._fill(table, [["Region", "Jan", "Feb"], ["East", "10", ""]])

        self.assertEqual(self._docx_text(build), "\n".join([self._row("Region", "Jan", "Feb"), self._row("East", 10)]))

    def test_docx_merged_header_keeps_its_width(self) -> None:
        def build(document) -> None:
            table = document.add_table(rows=2, cols=3)
            self._fill(table, [["Region", "", ""], ["East", "1", "2"]])
            table.cell(0, 1).merge(table.cell(0, 2)).text = "Q1"

        self.assertEqual(self._docx_text(build), "\n".join([self._row("Region", "Q1", None), self._row("East", 1, 2)]))

    def test_docx_vertical_merge_keeps_its_height(self) -> None:
        def build(document) -> None:
            table = document.add_table(rows=3, cols=2)
            self._fill(table, [["Region", "Val"], ["", "1"], ["", "2"]])
            table.cell(1, 0).merge(table.cell(2, 0)).text = "East"

        self.assertEqual(
            self._docx_text(build), "\n".join([self._row("Region", "Val"), self._row("East", 1), self._row(None, 2)])
        )

    def test_docx_line_break_and_tab_in_a_cell_become_one_space(self) -> None:
        def build(document) -> None:
            table = document.add_table(rows=2, cols=2)
            self._fill(table, [["Name", "Note"], ["East", "a\nb\tc"]])

        self.assertEqual(self._docx_text(build), "\n".join([self._row("Name", "Note"), self._row("East", "a b c")]))

    def test_docx_row_that_starts_late_keeps_its_grid_position(self) -> None:
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls

        def build(document) -> None:
            table = document.add_table(rows=2, cols=2)
            self._fill(table, [["Region", "Jan"], ["x", "5"]])
            tr = table.rows[1]._tr
            tr.remove(tr.tc_lst[0])
            tr.insert(0, parse_xml(f'<w:trPr {nsdecls("w")}><w:gridBefore w:val="1"/></w:trPr>'))

        self.assertEqual(self._docx_text(build), "\n".join([self._row("Region", "Jan"), self._row(None, 5)]))

    def test_docx_zero_stays_zero_GUARD(self) -> None:
        def build(document) -> None:
            table = document.add_table(rows=2, cols=2)
            self._fill(table, [["x", "n"], ["a", "0"]])

        self.assertEqual(self._docx_text(build), "\n".join([self._row("x", "n"), self._row("a", 0)]))


class TestFix2pTablesStayWholeAndStructureStaysTrue(unittest.TestCase):
    """Fix 2p: long tables become blocks of whole rows (first row repeated), nested DOCX tables stay in their cell,
    stricter Markdown headings. Tests named GUARD already pass on 279bdba; all others fail there."""

    LIMIT = 100  # retrieval.parent_max_words: lowest allowed value

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(self.tmp, retrieval={"parent_max_words": self.LIMIT})
        setting = lambda key: str(self.svc.engine_setting("doc_ingest", key))  # noqa: E731
        self.sep = setting("xlsx_cell_separator")
        self.tok = setting("table_empty_cell_token")
        self.note = setting("table_repeat_note")
        self.long_note = setting("table_row_too_long_note")
        self.nsep = setting("nested_table_cell_separator")
        self.nrow = setting("nested_table_row_separator")

    def _row(self, *cells: object) -> str:
        return self.sep.join(self.tok if c is None else str(c) for c in cells)

    def _xlsx(self, rows: list[list[object]], name: str = "t.xlsx") -> doc_ingest.ExtractedDocument:
        from autorag.tests.fixtures.g6 import builders

        path = builders.make_xlsx(self.tmp / name, sheets={"Sheet": rows})
        return doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)

    def _cut(self, doc: doc_ingest.ExtractedDocument, **kw: object) -> doc_ingest.CutResult:
        return doc_ingest.cut_passages_and_pieces(
            _gate_doc(doc, svc=self.svc), doc_id="d", folder="pub", config=self.cfg, tokenizer=None, svc=self.svc, **kw
        )

    def test_docx_single_row_table_at_section_end_converts_regions(self) -> None:
        import docx

        document = docx.Document()
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text, table.cell(0, 1).text = "Region", "Jan"
        path = self.tmp / "one-row.docx"
        document.save(str(path))
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        cut = self._cut(doc)
        self.assertEqual(len(cut.parents[0].table_regions), 1)

    def test_docx_single_row_table_after_paragraph_keeps_region(self) -> None:
        import docx

        document = docx.Document()
        document.add_paragraph("Introduction")
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text, table.cell(0, 1).text = "Region", "Jan"
        path = self.tmp / "one-row-after-prose.docx"
        document.save(str(path))
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        cut = self._cut(doc)
        self.assertEqual(len(cut.parents[0].table_regions), 1)

    def test_real_gate_docx_multiline_note_and_sol_row_search(self) -> None:
        import docx
        from autorag.engine.sensitive import build_policy

        svc, cfg = _config(self.tmp, retrieval={"chunk_max_tokens": 32, "chunk_overlap_tokens": 0, "parent_max_words": 350})
        policy = build_policy(cfg, svc)
        document = docx.Document()
        document.add_paragraph("Intro\nUnits: thousands")
        table = document.add_table(rows=21, cols=3)
        for row_index, cells in enumerate([["Region", "Jan", "Feb"]] + [[f"R{i}", str(i), str(100 + i)] for i in range(1, 21)]):
            for col_index, value in enumerate(cells):
                table.cell(row_index, col_index).text = value
        path = self.tmp / "sol-multiline.docx"
        document.save(str(path))
        extracted = doc_ingest.extract_document(path, config=cfg, svc=svc)
        gated = doc_ingest.gate_extracted_document(extracted, gate=policy.mask_text, svc=svc)
        cut = doc_ingest.cut_passages_and_pieces(
            gated, doc_id="multiline", folder="pub", config=cfg, svc=svc,
            allowed_roles=("analyst",), admin_only=False,
        )
        idx = doc_index.DocIndex(":memory:", svc=svc)
        self.addCleanup(idx.close)
        idx.add_passages_and_pieces(cut, config=cfg)
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        hits = idx.grouped_search("120", analyst, limit=5)
        self.assertEqual(len(hits), 1)
        self.assertIn("Units: thousands", hits[0].text)
        self.assertIn("Region\tJan\tFeb", hits[0].text)
        self.assertIn("R20\t20\t120", hits[0].text)

    def test_real_gate_cross_cell_and_row_matches_keep_index_columns(self) -> None:
        import openpyxl
        from autorag.engine.sensitive import build_policy

        svc, cfg = _config(self.tmp, retrieval={"chunk_max_tokens": 32, "chunk_overlap_tokens": 0, "parent_max_words": 350})
        policy = build_policy(cfg, svc)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "ThreeCells"
        ws.append(["Region", "Dial", "Part", "End", "Currency", "Revenue"])
        ws.append(["East", "+1", "234", "5678", "USD", "100"])
        ws = wb.create_sheet("971")
        ws.append(["Country", "Dial", "Subscriber", "Currency", "Revenue"])
        ws.append(["UAE", "+971", "501234567", "AED", "900"])
        ws = wb.create_sheet("RowBoundary")
        ws.append(["ID", "Region", "Third", "Fourth", "Amount"])
        ws.append(["ID-A", "West", "USD", "USD", "+5"])
        ws.append(["123456789", "East", "USD", "USD", "120"])
        ws = wb.create_sheet("SingleCell")
        ws.append(["Region", "Phone", "Currency", "Revenue"])
        ws.append(["North", "+971501234567", "AED", "500"])
        path = self.tmp / "masked-cells.xlsx"
        wb.save(str(path))
        extracted = doc_ingest.extract_document(path, config=cfg, svc=svc)
        gated = doc_ingest.gate_extracted_document(extracted, gate=policy.mask_text, svc=svc)
        cut = doc_ingest.cut_passages_and_pieces(
            gated, doc_id="masked-cells", folder="pub", config=cfg, svc=svc,
            allowed_roles=("analyst",), admin_only=False,
        )
        idx = doc_index.DocIndex(":memory:", svc=svc)
        self.addCleanup(idx.close)
        idx.add_passages_and_pieces(cut, config=cfg)
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        expected = {
            ("ThreeCells", "East"): "East\t[hidden]\t[hidden]\t[hidden]\tUSD\t100",
            ("971", "UAE"): "UAE\t[hidden]\t[hidden]\tAED\t900",
            # Fix 2r rule 2: rows are masked on their own; "+5" alone is no number (old: "...\tUSD\t[hidden]").
            ("RowBoundary", "West"): "ID-A\tWest\tUSD\tUSD\t+5",
            ("RowBoundary", "East"): "[hidden]\tEast\tUSD\tUSD\t120",
            ("SingleCell", "North"): "North\t[hidden]\tAED\t500",
        }
        for (sheet, query), row in expected.items():
            hit = next(h for h in idx.grouped_search(query, analyst, limit=10) if h.section_label == sheet)
            self.assertIn(row, hit.text, f"{sheet}: {query}")
        for table_name in (idx._chunks, idx._parents, idx._vectors, idx._fts, idx._vectors_fts):
            for stored_row in idx._conn.execute(f"SELECT * FROM {table_name}").fetchall():
                stored_text = " ".join(str(value) for value in stored_row)
                for canary in ("501234567", "123456789", "971501234567", "+1\t234\t5678"):
                    self.assertNotIn(canary, stored_text, table_name)

    def test_xlsx_single_row_table_converts_regions(self) -> None:
        doc = self._xlsx([["Region", "Jan"]], name="one-row.xlsx")
        cut = self._cut(doc)
        self.assertEqual(len(cut.parents[0].table_regions), 1)

    # ---- 1) long tables ----
    def test_xlsx_table_over_three_parents_keeps_whole_rows_and_the_first_row(self) -> None:
        head = self._row("Region", "Jan", "Feb")  # 3 words; note 6 words
        data = [self._row(f"R{i}", i, i * 2) for i in range(1, 71)]  # 3 words each
        doc = self._xlsx([["Region", "Jan", "Feb"]] + [[f"R{i}", i, i * 2] for i in range(1, 71)])
        expected = [
            "\n".join([head] + data[0:32]),  # 3 + 32*3 = 99 words
            "\n".join([self.note, head] + data[32:62]),  # 6 + 3 + 30*3 = 99
            "\n".join([self.note, head] + data[62:70]),
        ]
        self.assertEqual([s.text for s in doc.sections], expected)
        self.assertEqual([s.label for s in doc.sections], ["Sheet"] * 3)
        cut = self._cut(doc)
        self.assertEqual([p.text for p in cut.parents], expected)  # one parent per block: no row is torn
        seen = [line for p in cut.parents for line in p.text.split("\n") if line not in (head, self.note)]
        self.assertEqual(seen, data)  # every data row exactly once, in order
        for parent in cut.parents:
            first = parent.text.split("\n")[0]
            self.assertIn(first, (head, self.note))
            self.assertIn(head, parent.text.split("\n")[:2])

    def test_xlsx_limit_exactly_reached_stays_one_block_GUARD(self) -> None:
        rows = [["H1", "H2"]] + [[f"a{i}", f"b{i}"] for i in range(1, 50)]  # 2 + 49*2 = 100 words
        doc = self._xlsx(rows)
        self.assertEqual(len(doc.sections), 1)
        self.assertEqual(len(doc.sections[0].text.split()), self.LIMIT)

    def test_xlsx_limit_exceeded_by_one_word_moves_the_last_row(self) -> None:
        rows = [["H1", "H2"]] + [[f"a{i}", f"b{i}"] for i in range(1, 49)] + [["x", "y", "z"]]  # 2 + 96 + 3 = 101
        doc = self._xlsx(rows)
        head = self._row("H1", "H2")
        body = [self._row(f"a{i}", f"b{i}") for i in range(1, 49)]
        self.assertEqual(
            [s.text for s in doc.sections],
            ["\n".join([head] + body), "\n".join([self.note, head, self._row("x", "y", "z")])],
        )

    def test_xlsx_row_too_long_gets_its_own_marked_block(self) -> None:
        long_text = " ".join(f"w{i}" for i in range(1, 121))
        doc = self._xlsx([["Name", "Note"], ["a", 1], ["b", long_text], ["c", 3]])
        head = self._row("Name", "Note")
        self.assertEqual(
            [s.text for s in doc.sections],
            [
                "\n".join([head, self._row("a", 1)]),
                "\n".join([self.long_note, self.note, head, self._row("b", long_text)]),
                "\n".join([self.note, head, self._row("c", 3)]),
            ],
        )
        cut = self._cut(doc)
        self.assertTrue(any(p.text.startswith(self.long_note) for p in cut.parents))
        row_continuation = next(parent for parent in cut.parents if parent.text.startswith("w81 "))
        # BL-G6-10: continuation parents can begin inside the oversized row without its note.
        self.assertNotIn(self.long_note, row_continuation.text)
        self.assertTrue(row_continuation.table_heads_before_parent)
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        idx.add_passages_and_pieces(cut, config=self.cfg)
        admin = doc_index.Principal(user="root", roles=frozenset(), is_admin=True)
        tail_parent = row_continuation.parent_id
        tail_hits = idx.grouped_search("w110", admin, limit=10)
        tail_hit = next(hit for hit in tail_hits if hit.parent_id == tail_parent)
        marker = str(self.svc.engine_setting("doc_retrieval", "hidden_gap_marker"))
        self.assertTrue(tail_hit.text.startswith(marker))
        self.assertTrue(idx.parent_text(tail_parent, admin).startswith(marker))

    def test_xlsx_uncached_formulas_are_reported_per_block(self) -> None:
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Sheet"
        ws.append(["Region", "Jan", "Feb"])
        for i in range(1, 71):
            ws.append([f"R{i}", i, i * 2])
        ws["C70"] = "=SUM(1,2)"  # data row 69 -> third block (data rows 63..70)
        path = self.tmp / "unc.xlsx"
        wb.save(str(path))
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        self.assertEqual(len(doc.sections), 3)
        self.assertEqual(
            [(s.has_uncached_formula, s.uncached_formula_cells) for s in doc.sections],
            [(False, ()), (False, ()), (True, ("C70",))],
        )

    def test_repeated_first_row_is_never_wider_visible_than_the_original(self) -> None:
        doc = self._xlsx([["Region", "Jan", "Feb"]] + [[f"R{i}", i, i * 2] for i in range(1, 71)])
        head = self._row("Region", "Jan", "Feb")
        rights = {0: [doc_ingest.PieceRightsSpan(start=0, end=len(head), allowed_roles=("hr",))]}
        cut = self._cut(doc, section_piece_rights=rights, allowed_roles=("analyst", "hr"), admin_only=False)
        self.assertEqual(len(cut.parents), 3)
        with_head = [p for p in cut.pieces if head in p.text]
        self.assertEqual(len(with_head), 3)  # the original + two repeats
        for piece in with_head:
            self.assertEqual(piece.own_allowed_roles, ("hr",), piece.text)
        repeats = [p for p in with_head if p.text.startswith(self.note)]
        self.assertEqual([p.text for p in repeats], [f"{self.note}\n{head}"] * 2)

    def test_repeated_head_stays_hidden_after_acl_change_and_shadow_rebuild(self) -> None:
        doc = self._xlsx([["Region", "Jan", "Feb"]] + [[f"R{i}", i, i * 2] for i in range(1, 71)])
        head = self._row("Region", "Jan", "Feb")
        rights = {0: [doc_ingest.PieceRightsSpan(start=0, end=len(head), allowed_roles=("hr",))]}
        cut = self._cut(doc, section_piece_rights=rights, allowed_roles=("analyst", "hr"), admin_only=False)
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        idx.add_passages_and_pieces(cut, config=self.cfg)
        analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)
        marker = str(self.svc.engine_setting("doc_retrieval", "hidden_gap_marker"))

        def check() -> None:
            hits = idx.grouped_search("R40", analyst, limit=5)
            hit = next(item for item in hits if item.parent_id == cut.parents[1].parent_id)
            self.assertIn("R40", hit.text)
            self.assertNotIn("Region", hit.text)
            self.assertTrue(hit.text.startswith(marker))

        check()
        idx.update_document_acl("d", allowed_roles=("analyst", "hr"), deny_roles=(), admin_only=False)
        check()
        idx.rebuild_index_atomic([ (cut, None, "t.xlsx", "a" * 64) ], config=self.cfg, start_seq=idx.current_change_seq())
        check()

    def test_docx_unit_note_above_a_long_table_goes_with_the_table(self) -> None:
        import docx

        document = docx.Document()
        document.add_heading("Revenue", level=1)
        document.add_paragraph("Intro text here.")
        document.add_paragraph("in thousands")
        table = document.add_table(rows=61, cols=2)
        table.cell(0, 0).text, table.cell(0, 1).text = "Region", "Q1"
        for i in range(1, 61):
            table.cell(i, 0).text, table.cell(i, 1).text = f"R{i}", str(i)
        document.add_paragraph("Closing remark.")
        path = self.tmp / "unit.docx"
        document.save(str(path))
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        head = self._row("Region", "Q1")
        rows = [self._row(f"R{i}", i) for i in range(1, 61)]
        self.assertEqual(
            [(s.label, s.text) for s in doc.sections],
            [
                ("Revenue", "Intro text here."),
                ("Revenue", "\n".join(["in thousands", head] + rows[0:48])),  # 2 + 2 + 48*2 = 100
                ("Revenue", "\n".join([self.note, head] + rows[48:60])),
                ("Revenue", "Closing remark."),
            ],
        )
        self.assertEqual(doc.sections[2].repeats_head_of, 1)

    def test_docx_short_table_with_paragraphs_is_unchanged_GUARD(self) -> None:
        import docx

        document = docx.Document()
        document.add_heading("Costs", level=1)
        document.add_paragraph("in thousands")
        table = document.add_table(rows=45, cols=2)
        table.cell(0, 0).text, table.cell(0, 1).text = "Region", "Q1"
        table.cell(1, 0).text, table.cell(1, 1).text = "East", "5"
        for i in range(2, 45):
            table.cell(i, 0).text, table.cell(i, 1).text = f"R{i}", str(i)
        document.add_paragraph("end")
        path = self.tmp / "short.docx"
        document.save(str(path))
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        self.assertEqual(
            [(s.label, s.text) for s in doc.sections],
            [("Costs", "\n".join(["in thousands", self._row("Region", "Q1"), self._row("East", 5)] + [self._row(f"R{i}", i) for i in range(2, 45)] + ["end"]))],
        )
        self.assertEqual(len(doc.sections[0].table_regions_lines), 1)
        table_svc, table_cfg = _config(self.tmp, retrieval={"chunk_max_tokens": 32, "chunk_overlap_tokens": 0, "parent_max_words": 350})
        cut = doc_ingest.cut_passages_and_pieces(_gate_doc(doc, svc=table_svc), doc_id="short-docx", folder="pub", config=table_cfg, svc=table_svc, allowed_roles=("analyst",), admin_only=False)
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        idx.add_passages_and_pieces(cut, config=table_cfg)
        analyst = doc_index.Principal(user="u", roles=frozenset({"analyst"}), is_admin=False)
        self.assertIn(self._row("Region", "Q1"), idx.grouped_search("R44", analyst, limit=2)[0].text)

    def test_masking_keeps_explicit_docx_regions_on_lines(self) -> None:
        import docx

        document = docx.Document()
        table = document.add_table(rows=2, cols=3)
        table.cell(0, 0).text, table.cell(0, 1).text, table.cell(0, 2).text = "Region contact@example.com", "Phone", "Value"
        table.cell(1, 0).text, table.cell(1, 1).text, table.cell(1, 2).text = "North", "555-123-4567", "777"
        path = self.tmp / "masked-head.docx"
        document.save(str(path))
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        gate = lambda value: value.replace("contact@example.com", "[email]").replace("555-123-4567", "[phone]")
        gated = doc_ingest.gate_extracted_document(doc, gate=gate, svc=self.svc)
        cut = doc_ingest.cut_passages_and_pieces(gated, doc_id="masked-docx", folder="pub", config=self.cfg, svc=self.svc)
        self.assertEqual(len(cut.parents[0].table_regions), 1)
        region = cut.parents[0].table_regions[0]
        self.assertEqual(cut.parents[0].text[region[0]:region[1]].count("\n"), 1)
        self.assertIn("[email]", cut.parents[0].text[region[0]:region[1]])
        self.assertIn("[phone]", cut.parents[0].text[region[1]:region[2]])

    def test_markdown_long_pipe_table_is_split_into_whole_rows(self) -> None:
        head = "| Region | Q1 |"  # 5 words (the pipes count, as in the parent splitter)
        rows = [f"| R{i} | {i} |" for i in range(1, 30)]  # 5 words each
        body = "# Sales\n" + "in thousands\n" + head + "\n|---|---|\n" + "\n".join(rows) + "\n"
        path = _write(self.tmp, "sales.md", body.encode("utf-8"))
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        # section words: 2 + 2 + 5 + 1 + 29*5 = 155 > 100. Prose "# Sales", then the table with its unit note:
        # block 1 = 2 + 5 + 1 + 18*5 = 98 words, block 2 = note 6 + head 5 + 11*5 = 66 words.
        self.assertEqual(
            [s.text for s in doc.sections],
            [
                "# Sales",
                "\n".join(["in thousands", head, "|---|---|"] + rows[0:18]),
                "\n".join([self.note, head] + rows[18:29]),
            ],
        )
        self.assertEqual(doc.sections[1].text.split("\n")[:3], ["in thousands", head, "|---|---|"])
        for sec in doc.sections[2:]:
            self.assertEqual(sec.text.split("\n")[:2], [self.note, head])
        kept = [ln for s in doc.sections[1:] for ln in s.text.split("\n") if ln.startswith("| R") and ln[3:4].isdigit()]
        self.assertEqual(kept, rows)  # every row exactly once, whole
        for sec in doc.sections:
            self.assertLessEqual(len(sec.text.split()), self.LIMIT)
        self.assertEqual(doc.text, body)  # whole document text unchanged

    # ---- 2) nested DOCX tables ----
    def _docx_rows(self, build) -> list[str]:
        import docx

        document = docx.Document()
        build(document)
        path = self.tmp / "n.docx"
        document.save(str(path))
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        self.assertEqual(len(doc.sections), 1)
        return doc.sections[0].text.split("\n")

    def test_docx_nested_table_stays_in_its_column(self) -> None:
        def build(document) -> None:
            outer = document.add_table(rows=2, cols=2)
            outer.cell(0, 0).text, outer.cell(0, 1).text = "Region", "January"
            outer.cell(1, 0).text = "East"
            outer.cell(1, 1).add_table(rows=1, cols=1).cell(0, 0).text = "5"

        self.assertEqual(self._docx_rows(build), [self._row("Region", "January"), self._row("East", 5)])

    def test_docx_nested_table_between_paragraphs_keeps_document_order(self) -> None:
        def build(document) -> None:
            outer = document.add_table(rows=2, cols=2)
            outer.cell(0, 0).text, outer.cell(0, 1).text = "Region", "Data"
            outer.cell(1, 0).text = "East"
            cell = outer.cell(1, 1)
            cell.text = "before"
            inner = cell.add_table(rows=2, cols=2)
            inner.cell(0, 0).text, inner.cell(0, 1).text = "a", "b"
            inner.cell(1, 1).text = "d"
            cell.add_paragraph("after")

        inline = self.nrow.join([self.nsep.join(["a", "b"]), self.nsep.join([self.tok, "d"])])
        self.assertEqual(
            self._docx_rows(build), [self._row("Region", "Data"), self._row("East", f"before {inline} after")]
        )

    def test_docx_nested_table_in_a_merged_cell(self) -> None:
        def build(document) -> None:
            outer = document.add_table(rows=2, cols=3)
            outer.cell(0, 0).text, outer.cell(0, 1).text = "Region", "Q1"
            outer.cell(1, 0).text = "East"
            merged = outer.cell(1, 1).merge(outer.cell(1, 2))
            inner = merged.add_table(rows=1, cols=2)
            inner.cell(0, 0).text, inner.cell(0, 1).text = "x", "y"

        self.assertEqual(
            self._docx_rows(build), [self._row("Region", "Q1"), self._row("East", self.nsep.join(["x", "y"]), None)]
        )

    def test_docx_nested_table_two_levels_deep(self) -> None:
        def build(document) -> None:
            outer = document.add_table(rows=1, cols=2)
            outer.cell(0, 0).text = "Region"
            level1 = outer.cell(0, 1).add_table(rows=1, cols=2)
            level1.cell(0, 0).text = "p"
            level2 = level1.cell(0, 1).add_table(rows=1, cols=2)
            level2.cell(0, 0).text, level2.cell(0, 1).text = "q", "r"

        self.assertEqual(self._docx_rows(build), [self._row("Region", self.nsep.join(["p", self.nsep.join(["q", "r"])]))])

    # ---- 3) Markdown (every example from Sol's recheck, plus HTML/quote/table) ----
    def _md(self, body: str) -> list[tuple[str, str]]:
        path = _write(self.tmp, "m.md", body.encode("utf-8"))
        doc = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        self.assertEqual(doc.text, body)
        return [(s.label, s.text) for s in doc.sections]

    def test_markdown_false_fence_closer_keeps_the_fence_open(self) -> None:
        body = "Intro\n```\ncode line\n```not-a-close\n# code-only\n```\nafter\n"
        self.assertEqual(self._md(body), [("m", body.strip())])

    def test_markdown_atx_heading_with_three_leading_spaces(self) -> None:
        body = "   # Revenue\nr body\n   # Expenses\ne body\n"
        self.assertEqual(self._md(body), [("Revenue", "# Revenue\nr body"), ("Expenses", "# Expenses\ne body")])

    def test_markdown_rule_after_list_item_is_no_heading(self) -> None:
        body = "- item\n---\ntext\n"
        self.assertEqual(self._md(body), [("m", body.strip())])

    def test_markdown_underline_after_quote_or_table_row_is_no_heading(self) -> None:
        for body in ("> quote\n---\ntext\n", "a | b\n---\ntext\n", "<b>x</b>\n===\ntext\n"):
            with self.subTest(body=body):
                self.assertEqual(self._md(body), [("m", body.strip())])

    def test_markdown_yaml_front_matter_never_makes_a_heading(self) -> None:
        body = "---\ntitle: x\n---\nbody\n# H\nh body\n"
        self.assertEqual(self._md(body), [("m", "---\ntitle: x\n---\nbody"), ("H", "# H\nh body")])

    def test_markdown_multi_line_paragraph_is_the_whole_setext_heading(self) -> None:
        body = "Line one\nline two\n===\nbody\n"
        self.assertEqual(self._md(body), [("Line one line two", body.strip())])

    def test_markdown_html_block_hides_headings(self) -> None:
        body = "<div>\n# not heading\n</div>\n\n# Real\nx\n"
        self.assertEqual(self._md(body), [("m", "<div>\n# not heading\n</div>"), ("Real", "# Real\nx")])

    def test_markdown_indented_code_is_no_heading_GUARD(self) -> None:
        body = "text\n\n    # code\n"
        self.assertEqual(self._md(body), [("m", body.strip())])


class TestFix2rTableRowsAreMaskedRowByRow(unittest.TestCase):
    """Fix 2r (PM ruling 2026-12-23): no masking pattern crosses a tab; table lines are masked row by row; a number
    split over cells of ONE row is hidden (all its cells) only when it starts in a "+" cell or a covered column header
    is a sensitive name. End to end: extract -> REAL masking -> cut -> index -> search."""

    def setUp(self) -> None:
        from autorag.engine.sensitive import build_policy

        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc, self.cfg = _config(
            self.tmp, retrieval={"chunk_max_tokens": 32, "chunk_overlap_tokens": 0, "parent_max_words": 350}
        )
        self.policy = build_policy(self.cfg, self.svc)
        self.token = str(self.svc.engine_setting("discovery_catalog", "mask_token"))
        self.mark = str(self.svc.engine_setting("doc_ingest", "table_split_number_mark"))
        self.analyst = doc_index.Principal(user="a", roles=frozenset({"analyst"}), is_admin=False)

    def _index(self, path: Path) -> tuple[doc_ingest.GatedDocument, doc_ingest.CutResult, doc_index.DocIndex]:
        extracted = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        gated = doc_ingest.gate_extracted_document(extracted, gate=self.policy.mask_text, svc=self.svc)
        cut = doc_ingest.cut_passages_and_pieces(
            gated, doc_id=path.stem, folder="pub", config=self.cfg, svc=self.svc,
            allowed_roles=("analyst",), admin_only=False,
        )
        idx = doc_index.DocIndex(":memory:", svc=self.svc)
        self.addCleanup(idx.close)
        idx.add_passages_and_pieces(cut, config=self.cfg)
        return gated, cut, idx

    def _xlsx(self, sheets: dict[str, list[list[object]]], name: str) -> Path:
        from autorag.tests.fixtures.g6 import builders

        return builders.make_xlsx(self.tmp / name, sheets=sheets)

    @staticmethod
    def _display_signed_number_cells(path: Path) -> None:
        import openpyxl

        wb = openpyxl.load_workbook(path)
        ws = wb.active
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
                    cell.number_format = "+0;-0"
        wb.save(path)
        wb.close()

    @staticmethod
    def _stored(idx: doc_index.DocIndex) -> str:
        texts = []
        for table_name in (idx._chunks, idx._parents, idx._vectors, idx._fts, idx._vectors_fts):
            for stored_row in idx._conn.execute(f"SELECT * FROM {table_name}").fetchall():
                texts.append(" ".join(str(value) for value in stored_row))
        return "\n".join(texts)

    def _hit(self, idx: doc_index.DocIndex, query: str, label: str) -> str:
        return next(h for h in idx.grouped_search(query, self.analyst, limit=10) if h.section_label == label).text

    def test_ordinary_amounts_stay_fully_readable(self) -> None:
        path = self._xlsx(
            {
                "Amounts": [["Region", "Jan", "Feb", "Mar"], ["East", 120, 350, 4200], ["West", 150, 300, 2026]],
                "RowBreak": [["Region", "Q1", "Q2"], ["East", "x", 120], [350, 4200, "y"]],
                "Column": [["Amount"], [120], [350], [4200]],
            },
            "amounts.xlsx",
        )
        extracted = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        gated, _cut, idx = self._index(path)
        # 0 hidden cells: masking changes nothing (before fix 2r: 6 of 8 data cells in "Amounts" were hidden).
        self.assertEqual([s.text for s in gated.sections], [s.text for s in extracted.sections])
        self.assertIn("Region\tJan\tFeb\tMar\nEast\t120\t350\t4200", gated.sections[0].text)
        self.assertIn("East\t120\t350\t4200", self._hit(idx, "4200", "Amounts"))
        self.assertIn("West\t150\t300\t2026", self._hit(idx, "2026", "Amounts"))
        self.assertIn("East\tx\t120", self._hit(idx, "120", "RowBreak"))
        self.assertIn("350\t4200\ty", self._hit(idx, "4200", "RowBreak"))
        self.assertIn("4200", self._hit(idx, "4200", "Column"))
        self.assertNotIn(self.token, self._stored(idx))

    def test_sol_split_number_with_plus_is_hidden_in_every_stored_text(self) -> None:
        path = self._xlsx({"Dial": [["Region", "Dial", "Part", "End"], ["East", "+1", "2345678", "7654321"]]}, "sol.xlsx")
        gated, _cut, idx = self._index(path)
        self.assertEqual(gated.sections[0].text.splitlines()[1], f"East\t{self.token}\t{self.token}\t{self.token}")
        stored = self._stored(idx)
        for canary in ("7654321", "2345678"):
            self.assertNotIn(canary, stored)
        self.assertFalse(any("7654321" in hit.text for hit in idx.grouped_search("7654321", self.analyst, limit=5)))
        explicit = doc_ingest.gate_extracted_document(
            doc_ingest.extract_document(path, config=self.cfg, svc=self.svc),
            gate=lambda text: self.policy.mask_text(text), svc=self.svc, policy=self.policy,
        )
        self.assertEqual(explicit.sections[0].text, gated.sections[0].text)  # explicit hand-over == bound method

    def test_plus_number_split_over_three_cells_in_xlsx_and_markdown(self) -> None:
        path = self._xlsx({"T": [["Name", "Dial", "A", "B"], ["Ann", "+1 555", "123", "4567"]]}, "plus.xlsx")
        gated, _cut, idx = self._index(path)
        self.assertEqual(gated.sections[0].text.splitlines()[1], f"Ann\t{self.token}\t{self.token}\t{self.token}")
        self.assertNotIn("\t4567", self._stored(idx))  # canaries with a cell border: a stored hash cannot hold them
        md = _write(self.tmp, "plus.md", "# T\n| Name | Dial | A | B |\n|---|---|---|---|\n| Ann | +1 555 | 123 | 4567 |\n")
        md_gated, _md_cut, md_idx = self._index(md)
        self.assertIn(f"| Ann | {self.token} | {self.token} | {self.token} |", md_gated.sections[0].text)
        self.assertNotIn("| 4567 |", self._stored(md_idx))
        self.assertNotIn("+1 555", self._stored(md_idx))

    def test_phone_column_hides_split_numbers_but_not_amounts_beside_it(self) -> None:
        path = self._xlsx(
            {
                "People": [
                    ["Name", "Phone", "Line", "Ext", "Total"],
                    ["Ann", "555", "123", "4567", 120],
                    ["Cy", "x", 120, 350, 4200],
                ]
            },
            "phones.xlsx",
        )
        gated, _cut, idx = self._index(path)
        lines = gated.sections[0].text.splitlines()
        self.assertEqual(lines[1], f"Ann\t{self.token}\t{self.token}\t{self.token}\t120")
        # every cell of the private Phone column is closed; covered headers Line/Ext/Total are no contact names
        self.assertEqual(lines[2], "Cy\t—\t120\t350\t4200")
        self.assertNotIn("\t4567", self._stored(idx))

    def test_sol_plus_number_with_tabs_in_prose_txt_and_one_sql_value_is_hidden(self) -> None:
        sentence = "Call +971\t50\t1234567 today."
        self.assertEqual(self.policy.mask_text(sentence), f"Call {self.token} today.")  # one SQL value / comment
        path = _write(self.tmp, "sol-prose.txt", (sentence + "\n").encode("utf-8"))
        gated, _cut, idx = self._index(path)
        self.assertIn(f"Call {self.token} today.", gated.sections[0].text)
        stored = self._stored(idx)
        for canary in ("+971", "\t50\t", "1234567"):
            self.assertNotIn(canary, stored)

    def test_sol_plus_number_over_three_table_cells_hides_three_cells_and_keeps_the_shape(self) -> None:
        path = self._xlsx(
            {
                "Dial": [
                    ["Name", "Dial", "A", "B"],
                    ["Ann", "+971", "50", "1234567"],
                    ["Tel +1", "2345678", "x", "y"],  # the MATCH starts with "+", the cell does not
                ]
            },
            "sol-cells.xlsx",
        )
        extracted = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        gated, _cut, idx = self._index(path)
        lines = gated.sections[0].text.splitlines()
        self.assertEqual(len(lines), len(extracted.sections[0].text.splitlines()))
        self.assertEqual([line.count("\t") for line in lines], [3, 3, 3])
        self.assertEqual(lines[1], f"Ann\t{self.token}\t{self.token}\t{self.token}")
        self.assertEqual(lines[2], f"{self.token}\t{self.token}\tx\ty")
        stored = self._stored(idx)
        for canary in ("+971", "1234567", "2345678"):
            self.assertNotIn(canary, stored)

    def test_plus_small_number_before_amounts_hides_the_three_cells(self) -> None:
        # "+5<TAB>120<TAB>4500": over the cells this reads "+5 120 4500", a "+" number for phone_plus, so all three
        # cells are hidden (safe side: a "+" in front of digits counts as a phone number). Held here on purpose.
        path = self._xlsx({"Signs": [["Change", "Q1", "Q2"], ["+5", 120, 4500], ["5", 120, 4500]]}, "signs.xlsx")
        gated, _cut, _idx = self._index(path)
        lines = gated.sections[0].text.splitlines()
        self.assertEqual(lines[1], f"{self.token}\t{self.token}\t{self.token}")
        self.assertEqual(lines[2], "5\t120\t4500")  # without "+": amounts stay readable

    def test_whole_number_in_one_cell_is_unchanged(self) -> None:
        path = self._xlsx({"One": [["Name", "Number", "Note"], ["Dan", "+971501234567", "ok"]]}, "one.xlsx")
        gated, _cut, idx = self._index(path)
        self.assertEqual(gated.sections[0].text.splitlines()[1], f"Dan\t{self.token}\tok")
        self.assertNotIn("971501234567", self._stored(idx))

    def test_number_wrapped_over_a_line_in_prose_above_a_table_stays_hidden(self) -> None:
        body = "# Contacts\nCall +1 555\n123 4567 today.\n| Region | Q1 |\n|---|---|\n| East | 120 |\n"
        path = _write(self.tmp, "wrapped.md", body.encode("utf-8"))  # bytes: exact LF line ends, no Windows CRLF
        gated, cut, idx = self._index(path)
        self.assertTrue(gated.sections[0].text.startswith(f"# Contacts\nCall {self.token} today.\n| Region | Q1 |"))
        stored = self._stored(idx)
        for canary in ("+1 555", "123 4567"):
            self.assertNotIn(canary, stored)
        region = cut.parents[0].table_regions[0]
        self.assertIn("| Region | Q1 |", cut.parents[0].text[region[0] : region[1]])
        self.assertIn("| East | 120 |", self._hit(idx, "120", gated.sections[0].label))
        # The same file with Windows line ends (CRLF): the gate keeps each line's own ending, as before fix 2r.
        crlf = _write(self.tmp, "wrapped-crlf.md", body.replace("\n", "\r\n").encode("utf-8"))
        crlf_gated, _crlf_cut, crlf_idx = self._index(crlf)
        self.assertTrue(
            crlf_gated.sections[0].text.startswith(f"# Contacts\r\nCall {self.token} today.\r\n| Region | Q1 |\r\n")
        )
        self.assertNotIn("+1 555", self._stored(crlf_idx))

    def test_no_masking_pattern_in_the_config_crosses_a_tab(self) -> None:
        import random
        import re

        try:
            from re import _constants as sre_c, _parser as sre_p
        except ImportError:  # Python < 3.11
            import sre_constants as sre_c  # type: ignore[no-redef]
            import sre_parse as sre_p  # type: ignore[no-redef]

        tab = ord("\t")
        tab_in_category = {
            sre_c.CATEGORY_SPACE: True, sre_c.CATEGORY_NOT_SPACE: False, sre_c.CATEGORY_DIGIT: False,
            sre_c.CATEGORY_NOT_DIGIT: True, sre_c.CATEGORY_WORD: False, sre_c.CATEGORY_NOT_WORD: True,
        }

        def class_has_tab(items: object) -> bool:
            negate, hit = False, False
            for op, av in items:  # type: ignore[attr-defined]
                if op is sre_c.NEGATE:
                    negate = True
                elif op is sre_c.LITERAL:
                    hit = hit or av == tab
                elif op is sre_c.RANGE:
                    hit = hit or av[0] <= tab <= av[1]
                elif op is sre_c.CATEGORY:
                    hit = hit or tab_in_category.get(av, True)
                else:
                    hit = True  # unknown class item: strict
            return hit != negate

        def can_take_tab(items: object) -> bool:
            for op, av in items:  # type: ignore[attr-defined]
                if op is sre_c.LITERAL:
                    found = av == tab
                elif op is sre_c.NOT_LITERAL or op is sre_c.ANY:
                    found = op is sre_c.ANY or av != tab
                elif op is sre_c.IN:
                    found = class_has_tab(av)
                elif op in (sre_c.MAX_REPEAT, sre_c.MIN_REPEAT, getattr(sre_c, "POSSESSIVE_REPEAT", None)):
                    found = can_take_tab(av[2])
                elif op is sre_c.SUBPATTERN:
                    found = can_take_tab(av[-1])
                elif op is getattr(sre_c, "ATOMIC_GROUP", None):
                    found = can_take_tab(av)
                elif op is sre_c.BRANCH:
                    found = any(can_take_tab(branch) for branch in av[1])
                elif op in (sre_c.ASSERT, sre_c.ASSERT_NOT, sre_c.AT):
                    found = False  # zero width: never part of the matched (hidden) text
                else:
                    found = True  # unknown construct: strict
                if found:
                    return True
            return False

        # The checker itself: it sees the old phone pattern and "." as crossing, the new form as not.
        self.assertTrue(can_take_tab(sre_p.parse(r"\+\d[\d\s().\-]{6,}\d")))
        self.assertTrue(can_take_tab(sre_p.parse(r"a.b")))
        self.assertFalse(can_take_tab(sre_p.parse(r"(?:[\d().\-]|[^\S\t]){6,}")))
        patterns = {str(k): str(v) for k, v in self.svc.engine_setting("sensitive_floor", "value_patterns").items()}
        patterns["card"] = str(self.svc.engine_setting("sensitive_floor", "card_pattern"))
        for pid, raw in patterns.items():
            with self.subTest(pattern=pid):
                # Only exception: phone_plus. Its "+" makes it a phone number even over tabs (prose, one SQL value);
                # table cells are gated one by one, so it can never eat a cell separator there.
                self.assertEqual(can_take_tab(sre_p.parse(raw)), pid == "phone_plus", pid)
        compiled = {pid: re.compile(raw) for pid, raw in patterns.items() if pid != "phone_plus"}
        rng = random.Random(20261223)
        alphabet = "0123456789" * 4 + "+-(). \t\t\t\n@abcXYZ_%/="
        probes = ["+1\t2345678\t7654321", "East\t120\t350\t4200", "555\t123\t4567", "4111\t1111\t1111\t1111"]
        probes += ["".join(rng.choice(alphabet) for _ in range(rng.randint(1, 40))) for _ in range(4000)]
        for text in probes:
            for pid, pattern in compiled.items():
                for match in pattern.finditer(text):
                    self.assertNotIn("\t", match.group(0), (pid, text))
        self.assertEqual(self.policy.mask_text("East\t120\t350\t4200"), "East\t120\t350\t4200")
        self.assertNotIn("555", self.policy.mask_text("call +1 555\n123 4567"))  # line breaks still allowed

    def test_property_seeded_tables_keep_cells_and_every_hidden_cell_is_explained(self) -> None:
        import random

        rng = random.Random(6_2026_12_23)
        headers = ["Region", "Q1", "Phone", "Mobile", "Total", "Note", "Dial"]
        words = ["East", "West", "USD", "ok", "x", "a@b" + ".example", "+971501234567", "555-123-4567", "123456789"]
        splits = [["+1", "555", "1234567"], ["555", "123", "4567"], ["+44", "2071234567"], ["+1 555", "123", "4567"]]

        def oracle(cells: list[str], header: list[str] | None) -> set[int]:
            owner: list[int] = []
            for index, cell in enumerate(cells):
                owner.extend([index] * len(cell))
                if index < len(cells) - 1:
                    owner.append(-1)
            hidden: set[int] = set()
            for start, end in self.policy.match_spans(" ".join(cells)):
                covered = sorted({owner[k] for k in range(start, end) if owner[k] >= 0})
                if len(covered) < 2:
                    continue
                named = header is not None and any(self.policy.name_match(header[k]) for k in covered)
                if " ".join(cells).startswith(self.mark, start) or named:
                    hidden.update(k for k in covered if cells[k].strip())
            return hidden

        for table_index in range(200):
            cols = rng.randint(2, 6)
            rows = [[rng.choice(headers) for _ in range(cols)]]
            for _ in range(rng.randint(1, 6)):
                row = [str(rng.randint(0, 9999)) if rng.random() < 0.6 else rng.choice(words) for _ in range(cols)]
                if rng.random() < 0.4:
                    split = rng.choice(splits)
                    at = rng.randrange(cols)
                    for offset, part in enumerate(split[: cols - at]):
                        row[at + offset] = part
                rows.append(row)
            prose = rng.choice(["Intro", "Call +1 555\n123 4567 today.", "Mail a@b" + ".example", "Plain 120\n350 text"])
            prose_lines = prose.split("\n")
            table = ["\t".join(row) for row in rows]
            text = "\n".join(prose_lines + table)
            start = len(prose_lines) - 1 if rng.random() < 0.5 else len(prose_lines)  # with or without a note line
            regions = ((start, len(prose_lines) + 1, len(prose_lines) + len(rows)),)
            doc = doc_ingest.ExtractedDocument(
                source_path=Path(f"p{table_index}.xlsx"), format_name="xlsx",
                sections=(doc_ingest.ExtractedSection("S", text, table_regions_lines=regions),),
                text=text, raw_sha256="q" * 64,
            )
            gated = doc_ingest.gate_extracted_document(doc, gate=self.policy.mask_text, svc=self.svc).sections[0]
            gated_prose = self.policy.mask_text(prose + "\n")
            self.assertTrue(gated.text.startswith(gated_prose), table_index)
            gated_rows = [line.split("\t") for line in gated.text[len(gated_prose) :].split("\n")]
            self.assertEqual([len(r) for r in gated_rows], [len(r) for r in rows], table_index)  # cells per line
            head_line = doc_ingest._line_count(gated_prose)
            self.assertEqual(gated.table_regions_lines[0][1:], (head_line + 1, head_line + len(rows)))
            for row_index, (row, out) in enumerate(zip(rows, gated_rows)):
                split_hidden = oracle(row, rows[0] if row_index else None)
                for col, (cell, got) in enumerate(zip(row, out)):
                    single = self.policy.mask_text(cell)
                    where = (table_index, row_index, col, row)
                    # a private column is closed as a whole; a cell the mask hid entirely keeps the mask's mark
                    closed = row_index and self.policy.name_match(rows[0][col]) and cell and not re.fullmatch(r"\[\w+\]", single)
                    if col in split_hidden:
                        self.assertEqual(got, self.token, where)  # rule 3, exactly the oracle's cells
                    elif closed:
                        self.assertEqual(got, "—", where)
                    else:
                        self.assertEqual(got, single, where)  # rule 2: the cell's own matches, nothing else
                    if single != cell:
                        self.assertNotEqual(got, cell, where)  # every single-cell match is hidden

    # ---- Fix 2t: no number is cut apart before masking; change columns; closing test ----
    def _docx(self, name: str, blocks: list[tuple[str, object]]) -> Path:
        """blocks: ("h", text) heading, ("p", text) paragraph (\n = line break), ("t", rows) table."""
        import docx

        document = docx.Document()
        for kind, value in blocks:
            if kind == "h":
                document.add_heading(str(value), level=1)
            elif kind == "p":
                document.add_paragraph(str(value))
            else:
                rows = list(value)  # type: ignore[call-overload]
                table = document.add_table(rows=len(rows), cols=len(rows[0]))
                for r_index, row in enumerate(rows):
                    for c_index, cell in enumerate(row):
                        table.rows[r_index].cells[c_index].text = str(cell)
        path = self.tmp / name
        document.save(str(path))
        return path

    def _big_rows(self) -> list[list[str]]:
        return [["Region", "Value"]] + [["East" if i % 2 else "West", "80"] for i in range(200)]  # 402 words > 350

    def _all_texts(self, gated: doc_ingest.GatedDocument, cut: doc_ingest.CutResult, idx: doc_index.DocIndex) -> list[str]:
        """Every stored text alone, and every two neighbouring sections, parents and pieces joined."""
        texts = [s.text for s in gated.sections] + [p.text for p in cut.parents] + [p.text for p in cut.pieces]
        for seq in ([s.text for s in gated.sections], [p.text for p in cut.parents], [p.text for p in cut.pieces]):
            texts += [a + "\n" + b for a, b in zip(seq, seq[1:])]
        for table_name in (idx._chunks, idx._parents, idx._vectors, idx._fts, idx._vectors_fts):  # each stored row whole
            for stored_row in idx._conn.execute(f"SELECT * FROM {table_name}").fetchall():
                texts.append(" ".join(str(value) for value in stored_row))
        return texts

    @staticmethod
    def _leaks(texts: list[str], numbers: list[str]) -> list[tuple[str, str]]:
        """(number, visible run) for every run of digits and phone characters holding 7+ digits of a number in a row."""
        import re

        windows = {}
        for number in numbers:
            digits = "".join(ch for ch in number if ch.isdigit())
            windows[number] = {digits[i : i + 7] for i in range(len(digits) - 6)}
        found = []
        for text in texts:
            for run in re.findall(r"\d[\d\s().\-+]*\d", text):
                run_digits = "".join(ch for ch in run if ch.isdigit())
                found += [(n, run) for n, ws in windows.items() if any(w in run_digits for w in ws)]
        return found

    def test_sol_docx_number_wrapped_into_the_line_above_a_large_table_stays_in_its_prose(self) -> None:
        path = self._docx("sol-wrap.docx", [("h", "Contacts"), ("p", "Call +971\n50\n1234567"), ("t", self._big_rows())])
        extracted = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        self.assertEqual(extracted.sections[0].text, "Call +971\n50\n1234567")  # the line stayed in its paragraph
        self.assertTrue(extracted.sections[1].text.startswith("Region\tValue\n"))  # the table block has no note
        gated, cut, idx = self._index(path)
        self.assertEqual(gated.sections[0].text, f"Call {self.token}")
        self.assertEqual(self._leaks(self._all_texts(gated, cut, idx), ["+971 50 1234567"]), [])
        stored = self._stored(idx)
        for canary in ("+971", "1234567"):
            self.assertNotIn(canary, stored)
        for text in [s.text for s in gated.sections] + [p.text for p in cut.pieces]:
            self.assertNotRegex(text, r"(?<!\d)50(?!\d)")  # the middle part "50" is gone too
        self.assertEqual(
            [line for s in gated.sections[1:] for line in s.text.splitlines() if line.startswith(("East", "West"))],
            ["\t".join(row) for row in self._big_rows()[1:]],
        )  # table rows unchanged

    def test_markdown_number_wrapped_into_the_line_above_a_large_table_stays_in_its_prose(self) -> None:
        rows = "\n".join(f"| {'East' if i % 2 else 'West'} | 80 |" for i in range(200))
        body = "# Contacts\nCall +971\n50\n1234567\n| Region | Value |\n|---|---|\n" + rows + "\n"
        path = _write(self.tmp, "sol-wrap.md", body.encode("utf-8"))
        gated, cut, idx = self._index(path)
        self.assertEqual(gated.sections[0].text, f"# Contacts\nCall {self.token}")
        self.assertTrue(gated.sections[1].text.startswith("| Region | Value |\n|---|---|\n"))
        self.assertEqual(self._leaks(self._all_texts(gated, cut, idx), ["+971 50 1234567"]), [])
        for canary in ("+971", "1234567"):
            self.assertNotIn(canary, self._stored(idx))

    def test_number_wrapped_over_two_paragraphs_above_a_large_table_stays_in_its_prose(self) -> None:
        path = self._docx("two-par.docx", [("p", "Call +971 50"), ("p", "1234567"), ("t", self._big_rows())])
        gated, cut, idx = self._index(path)
        self.assertEqual(gated.sections[0].text, f"Call {self.token}")
        self.assertEqual(self._leaks(self._all_texts(gated, cut, idx), ["+971 50 1234567"]), [])

    def test_normal_notes_still_go_with_their_large_table(self) -> None:
        for note, before in (("Amounts in USD", "We show the results."), ("Report 2025", "This is the summary.")):
            with self.subTest(note=note):
                path = self._docx(f"note-{len(note)}.docx", [("p", before), ("p", note), ("t", self._big_rows())])
                extracted = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
                self.assertEqual(extracted.sections[0].text, before)
                self.assertTrue(extracted.sections[1].text.startswith(f"{note}\nRegion\tValue\nWest\t80\n"))
                gated = doc_ingest.gate_extracted_document(extracted, gate=self.policy.mask_text, svc=self.svc)
                self.assertEqual([s.text for s in gated.sections], [s.text for s in extracted.sections])
        self.assertFalse(doc_ingest._may_continue_a_number("This is the summary.", "Report 2025", self.svc))
        self.assertTrue(doc_ingest._may_continue_a_number("Call +971 50", "1234567", self.svc))
        self.assertTrue(doc_ingest._may_continue_a_number("Call +1", "(555) 123", self.svc))

    def test_xlsx_numeric_signed_amounts_stay_readable_but_text_plus_is_hidden(self) -> None:
        sheets = {
            "Signed": [["Region", "Change", "Q1", "Q2"], ["East", 120, 350, 4200], ["West", -35, 300, 2026]],
            # SAFE SIDE (held on purpose): only "+" values, nothing shows it is a change column -> hidden.
            "PlusOnly": [["Region", "Change", "Q1", "Q2"], ["East", "+120", 350, 4200], ["West", "+35", 300, 2026]],
            "Phones": [["Name", "Code", "A", "B"], ["Ann", "+971", "50", "1234567"], ["Bob", "+44", "20", "71234567"]],
            "Placeholder": [["Name", "Code", "A", "B"], ["Ann", "+971", "50", "1234567"], ["Cy", "-", "x", "y"]],
        }
        path = self._xlsx(sheets, "signed.xlsx")
        self._display_signed_number_cells(path)
        gated, _cut, idx = self._index(path)
        text = {s.label: s.text.splitlines() for s in gated.sections}
        t = self.token
        self.assertEqual(text["Signed"][1:], ["East\t120\t350\t4200", "West\t-35\t300\t2026"])  # number format displays +120; source value is 120
        self.assertEqual(text["PlusOnly"][1:], [f"East\t{t}\t{t}\t{t}", f"West\t{t}\t{t}\t{t}"])
        self.assertEqual(text["Phones"][1:], [f"Ann\t{t}\t{t}\t{t}", f"Bob\t{t}\t{t}\t{t}"])
        self.assertEqual(text["Placeholder"][1:], [f"Ann\t{t}\t{t}\t{t}", "Cy\t-\tx\ty"])  # "-" alone: no change column
        for canary in ("1234567", "71234567"):
            self.assertNotIn(canary, self._stored(idx))

    def test_change_column_counts_over_all_blocks_of_a_large_table(self) -> None:
        rows = [["Region", "Change", "Q1", "Q2"]] + [["East", 120, 350, 4200] for _ in range(99)]
        rows.append(["West", -35, 300, 2026])  # the only negative number is in the LAST block
        path = self._xlsx({"Big": rows}, "signed-big.xlsx")
        self._display_signed_number_cells(path)
        gated, _cut, _idx = self._index(path)
        self.assertGreater(len(gated.sections), 1)
        for sec in gated.sections:
            self.assertNotIn(self.token, sec.text)

    def test_change_column_exemption_ends_at_letters_and_keeps_safe_side(self) -> None:
        body = (
            "| Region | Change | Other |\n|---|---|---|\n| East | +120 | 2026 |\n| 250 |  | 300 |\n| West | -35 | 2026 |\n\n"
            "| Name | Code | A | B |\n|---|---|---|---|\n| Ann | +971 | 50 | 1234567 |\n"
            "| n/a | n/a | n/a | n/a |\n| West | -35 | 300 | 2026 |\n"
        )
        path = _write(self.tmp, "change-runs.md", body.encode("utf-8"))
        gated, _cut, _idx = self._index(path)
        self.assertIn("East | +120 | 2026", gated.sections[0].text)
        self.assertIn("West | -35 | 2026", gated.sections[0].text)
        self.assertIn(f"Ann | {self.token} | {self.token} | {self.token}", gated.sections[0].text)

    def test_phone_and_change_tables_on_one_sheet_do_not_share_exemption(self) -> None:
        phone = [["Name", "Code", "A", "B"], ["Ann", "+971", "50", "1234567"]]
        change = [["Region", "Change", "Q1", "Q2"], ["East", 120, 350, 4200], ["West", -35, 300, 2026]]
        for order in ((phone, change), (change, phone)):
            with self.subTest(change_first=order[0] is change):
                rows = order[0] + [[None, None, None, None]] + order[1]
                path = self._xlsx({"Combined": rows}, "two-tables.xlsx")
                self._display_signed_number_cells(path)
                gated, cut, idx = self._index(path)
                text = "\n".join(s.text for s in gated.sections)
                self.assertNotIn("+971", text)
                self.assertNotIn("1234567", self._stored(idx))
                self.assertFalse(any("1234567" in hit.text for hit in idx.grouped_search("1234567", self.analyst, limit=10)))
                self.assertIn("East\t120\t350\t4200", text)
                self.assertIn("West\t-35\t300\t2026", text)
                self.assertEqual(self._leaks(self._all_texts(gated, cut, idx), ["+971 50 1234567"]), [])

    def test_phone_and_change_tables_on_one_sheet_stay_safe_across_blocks(self) -> None:
        phone = [["Name", "Code", "A", "B"], ["Ann", "+971", "50", "1234567"]]
        change = [["Region", "Change", "Q1", "Q2"]] + [["East", 120, 350, 4200] for _ in range(110)]
        change.append(["West", -35, 300, 2026])
        path = self._xlsx({"Combined": phone + [[None] * 4] + change}, "two-tables-big.xlsx")
        self._display_signed_number_cells(path)
        gated, cut, idx = self._index(path)
        self.assertGreater(len(gated.sections), 1)
        text = "\n".join(s.text for s in gated.sections)
        self.assertNotIn("1234567", self._stored(idx))
        self.assertFalse(any("1234567" in hit.text for hit in idx.grouped_search("1234567", self.analyst, limit=10)))
        self.assertIn("East\t120\t350\t4200", text)
        self.assertEqual(self._leaks(self._all_texts(gated, cut, idx), ["+971 50 1234567"]), [])

    def test_xlsx_merged_heading_cannot_share_change_exemption_with_phone_table(self) -> None:
        import openpyxl

        for extra_rows in (0, 130):
            with self.subTest(extra_rows=extra_rows):
                wb = openpyxl.Workbook()
                ws = wb.active
                ws.title = "Combined"
                ws.append(["Name", "Code", "A", "B"])
                ws.append(["Ann", "+971", "50", "1234567"])
                ws.append([None, None, None, None])
                ws.merge_cells("A4:D4")
                ws["A4"] = "Quarterly changes"
                changes = [["East", 120, 300, 2026] for _ in range(extra_rows)]
                changes += [["East", 120, 300, 2026], ["West", -35, 300, 2026]]
                for row in changes:
                    ws.append(row)
                path = self.tmp / f"merged-heading-{extra_rows}.xlsx"
                wb.save(path)
                wb.close()
                self._display_signed_number_cells(path)
                gated, cut, idx = self._index(path)
                text = "\n".join(section.text for section in gated.sections)
                self.assertEqual(len(gated.sections) > 1, bool(extra_rows))
                self.assertNotIn("1234567", self._stored(idx))
                self.assertFalse(any("1234567" in hit.text for hit in idx.grouped_search("1234567", self.analyst, limit=10)))
                self.assertIn("East\t120\t300\t2026", text)
                self.assertIn("West\t-35\t300\t2026", text)
                self.assertEqual(self._leaks(self._all_texts(gated, cut, idx), ["+971 50 1234567"]), [])

    def test_phone_and_change_tables_in_docx_and_markdown_keep_their_table_rules(self) -> None:
        phone = [["Name", "Code", "A", "B"], ["Ann", "+971", "50", "1234567"]]
        change = [["Region", "Change", "Q1", "Q2"], ["East", "+120", "350", "4200"], ["West", "-35", "300", "2026"]]
        docx = self._docx("two-tables.docx", [("t", phone), ("t", change)])
        md = _write(self.tmp, "two-tables.md", (
            "| Name | Code | A | B |\n|---|---|---|---|\n| Ann | +971 | 50 | 1234567 |\n\n"
            "| Region | Change | Q1 | Q2 |\n|---|---|---|---|\n| East | +120 | 350 | 4200 |\n| West | -35 | 300 | 2026 |\n"
        ).encode("utf-8"))
        for path in (docx, md):
            with self.subTest(format=path.suffix):
                extracted = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
                table_regions = [
                    region for section in extracted.sections for region in doc_ingest._known_table_regions(section, self.svc)
                ]
                self.assertEqual(len(table_regions), 2)
                gated, cut, idx = self._index(path)
                text = "\n".join(s.text for s in gated.sections)
                self.assertNotIn("1234567", self._stored(idx))
                self.assertFalse(any("1234567" in hit.text for hit in idx.grouped_search("1234567", self.analyst, limit=10)))
                self.assertIn("+120", text)
                self.assertIn("-35", text)
                self.assertIn("4200", text)
                self.assertEqual(self._leaks(self._all_texts(gated, cut, idx), ["+971 50 1234567"]), [])

    def test_docx_merged_heading_ends_change_run_before_phone_row(self) -> None:
        import docx

        document = docx.Document()
        table = document.add_table(rows=4, cols=4)
        for cell, value in zip(table.rows[0].cells, ("Name", "Code", "A", "B")):
            cell.text = value
        for cell, value in zip(table.rows[1].cells, ("Ann", "+971", "50", "1234567")):
            cell.text = value
        table.cell(2, 0).merge(table.cell(2, 3)).text = "Quarterly changes"
        for cell, value in zip(table.rows[3].cells, ("West", "-35", "300", "2026")):
            cell.text = value
        path = self.tmp / "docx-merged-heading.docx"
        document.save(path)
        extracted = doc_ingest.extract_document(path, config=self.cfg, svc=self.svc)
        self.assertEqual(sum(len(section.table_regions_lines) for section in extracted.sections), 1)
        gated, cut, idx = self._index(path)
        text = "\n".join(section.text for section in gated.sections)
        self.assertNotIn("1234567", self._stored(idx))
        self.assertFalse(any("1234567" in hit.text for hit in idx.grouped_search("1234567", self.analyst, limit=10)))
        self.assertIn("West\t-35\t300\t2026", text)
        self.assertEqual(self._leaks(self._all_texts(gated, cut, idx), ["+971 50 1234567"]), [])

    def test_closing_seeded_masking_test_over_all_cut_points(self) -> None:
        """B (closing test): "+" numbers in 8 spellings at every cut point, plus unsplit numbers without "+", in
        DOCX, Markdown, txt and XLSX, end to end to stored text, chunks and index. No stored text and no two
        neighbouring ones may hold 7+ digits of such a number in a row; the amount tables keep every figure.
        Only cases accepted in BL-G6-13 are left out, by name:"""
        import random

        accepted_not_generated = (
            "number split over two table ROWS",
            "number split over cells without '+' and without a contact header",
            "number without '+' separated by tabs in prose",
            "number wrapped over two PDF pages",
        )
        self.assertEqual(len(accepted_not_generated), 4)
        spellings = [
            "+971501234567", "+971 50 123 4567", "+971-50-123-4567", "+1 (555) 123-4567",
            "+44 20 7123 4567", "+1.555.123.4567", "+49 30 1234567", "+33 1 23 45 67 90",
        ]
        spaced = [s for s in spellings if " " in s]
        plain = ["0501234567", "555-123-4567", "(555) 123 4567"]
        # amounts use only the digits 0 and 8, the numbers above have no 8: a figure can never look like a leak
        amounts = [["Region", "Jan", "Feb", "Mar"], ["East", "808", "880", "8800"], ["West", "80", "800", "8800"]]
        filler = " ".join(f"word{chr(97 + i % 26)}" for i in range(30))
        for seed in (11, 23):
            rng = random.Random(seed)
            pick = lambda: rng.choice(spellings)  # noqa: E731
            pick_spaced = lambda: rng.choice(spaced)  # noqa: E731
            cell_n, split_n, wrap_n, small_n, big_n, edge_n, sec_n = (
                pick(), pick_spaced(), pick_spaced(), pick_spaced(), pick_spaced(), pick(), pick()
            )
            two_n, plain_n = pick_spaced(), rng.choice(plain)
            numbers = [cell_n, split_n, wrap_n, small_n, big_n, edge_n, sec_n, two_n, plain_n]
            parts = split_n.split(" ")
            split_table = [["Name"] + [f"P{chr(97 + i)}" for i in range(len(parts))], ["Ann"] + parts]
            head, _sep, tail = small_n.rpartition(" ")
            big_head, _sep2, big_tail = big_n.rpartition(" ")
            two_head, _sep3, two_tail = two_n.rpartition(" ")
            big = self._big_rows()
            docs: dict[str, Path] = {}
            docs["docx"] = self._docx(f"close-{seed}.docx", [
                ("h", "Cells"), ("t", [["Name", "Number"], ["Ann", cell_n], ["Bo", plain_n]]),
                ("h", "Split"), ("t", split_table),
                ("h", "Wrapped"), ("p", "Call " + wrap_n.replace(" ", "\n") + " today"),
                ("h", "Small"), ("p", f"Call {head}\n{tail}"), ("t", [["Region", "Value"], ["East", "80"]]),
                ("h", "Large"), ("p", f"Call {big_head}\n{big_tail}"), ("t", big),
                ("h", "Paragraphs"), ("p", f"Call {two_head}"), ("p", two_tail), ("t", big),
                ("h", "Edge"), ("p", f"{filler} {edge_n} {filler}"),
                ("h", "Amounts"), ("t", amounts),
                ("h", "End"), ("p", f"Ring {sec_n}"), ("h", "After"), ("p", f"ring {plain_n} now"),
            ])
            md_table = lambda rows: "\n".join(  # noqa: E731
                ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * len(rows[0])]
                + ["| " + " | ".join(r) + " |" for r in rows[1:]]
            )
            md = "\n".join([
                "# Cells", md_table([["Name", "Number"], ["Ann", cell_n], ["Bo", plain_n]]), "",
                "# Split", md_table(split_table), "",
                "# Wrapped", "Call " + wrap_n.replace(" ", "\n") + " today", "",
                "# Small", f"Call {head}", tail, md_table([["Region", "Value"], ["East", "80"]]), "",
                "# Large", f"Call {big_head}", big_tail, md_table(big), "",
                "# Edge", f"{filler} {edge_n} {filler}", "",
                "# Amounts", md_table(amounts), "",
                "# End", f"Ring {sec_n}", "# After", f"ring {plain_n} now", "",
            ])
            docs["md"] = _write(self.tmp, f"close-{seed}.md", md.encode("utf-8"))
            txt = "\n".join([
                md_table([["Name", "Number"], ["Ann", cell_n], ["Bo", plain_n]]), "",
                md_table(split_table), "",
                "Call " + wrap_n.replace(" ", "\n") + " today", "",
                f"Call {head}", tail, md_table([["Region", "Value"], ["East", "80"]]), "",
                f"{filler} {edge_n} {filler}", "", md_table(amounts), "", f"Ring {sec_n}", f"ring {plain_n} now",
            ])
            docs["txt"] = _write(self.tmp, f"close-{seed}.txt", txt.encode("utf-8"))
            docs["xlsx"] = self._xlsx(
                {
                    "Cells": [["Name", "Number"], ["Ann", cell_n], ["Bo", plain_n]],
                    "Split": split_table,
                    "Amounts": amounts,
                    "TwoTables": [
                        ["Name", "Code", "A", "B"], ["Ann", "+971", "50", "1234567"],
                        [None, None, None, None], ["Region", "Change", "Q1", "Q2"],
                        ["East", 120, 350, 4200], ["West", -35, 300, 2026],
                    ],
                },
                f"close-{seed}.xlsx",
            )
            self._display_signed_number_cells(docs["xlsx"])
            for fmt, path in docs.items():
                with self.subTest(seed=seed, format=fmt):
                    gated, cut, idx = self._index(path)
                    self.assertEqual(self._leaks(self._all_texts(gated, cut, idx), numbers), [])
                    if fmt == "xlsx":
                        combined = next(s.text for s in gated.sections if s.label == "TwoTables")
                        self.assertNotIn("1234567", self._stored(idx))
                        self.assertFalse(any("1234567" in hit.text for hit in idx.grouped_search("1234567", self.analyst, limit=10)))
                        self.assertIn("East\t120\t350\t4200", combined)
                        self.assertIn("West\t-35\t300\t2026", combined)
                    sep = "\t" if fmt in ("docx", "xlsx") else " | "
                    joined = "\n".join(s.text for s in gated.sections)
                    for row in amounts:
                        line = sep.join(row) if sep == "\t" else "| " + " | ".join(row) + " |"
                        self.assertIn(line, joined)  # every figure of the amount table stays readable
                        self.assertIn(line, "\n".join(p.text for p in cut.parents))


if __name__ == "__main__":
    unittest.main()
