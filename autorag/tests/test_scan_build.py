"""PROOF (core-ocr3 points 3 and 4): invented scanned PDFs with a table, through the file adapter, the Build, the admin's
answers (the question of a scanned page among them), Publish and one number from the engine the chat calculates with.
With the portable reading program beside the app (job `ocr`) the pages are really read; without it the words the reader
would give are supplied, one of them in doubt in each month."""
from __future__ import annotations

import datetime as dt
import json
import unittest
from dataclasses import replace as dataclasses_replace
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import build_layer, build_run, layer_publish, ocr_reader
from autorag.engine import generated_measures as gm
from autorag.engine.audit import AuditStore
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.model_adapter import CancelToken
from autorag.engine.rights import AuthPolicySource
from autorag.tests import test_app3_rights as tr
from autorag.tests import topic_world as tw
from autorag.tests.test_build_layer import Scripted
from autorag.tests.test_build_publish import confirm_figures
from scripts.coredata.step2_scripted import GoodModel, assertion

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

BUNDLE = Path(__file__).resolve().parents[2] / "tesseract"
QUEUES = ("Sales", "Support", "Billing", "مبيعات")
ROWS = 20
MONTHS = ("2025_01", "2025_02")
LEFT, STEP, COLUMNS = 150, 80, (150, 700, 1250)
CROP = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M/wHwAFAAH/q842AAAAAElFTkSuQmCC"


def rows_of(month: str) -> list[tuple[str, str, int]]:
    base = 100 if month.endswith("01") else 500
    return [(f"2025-{month[-2:]}-{day:02d}", QUEUES[day % len(QUEUES)], base + day * 7) for day in range(1, ROWS + 1)]


def lines_on_page(month: str) -> list[tuple[str, str, str]]:
    rows = rows_of(month)
    return [("Date", "Queue", "Calls"), *((d, q, str(c)) for d, q, c in rows), ("Total", "", str(sum(r[2] for r in rows)))]


def scanned_pdf(path: Path, month: str) -> None:
    from scripts.coredata.ocr_compare import shaped

    image = Image.new("L", (1900, 200 + STEP * (ROWS + 2)), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 44, layout_engine=ImageFont.Layout.BASIC)
    for n, line in enumerate(lines_on_page(month)):
        for x, text in zip(COLUMNS, line):
            if text:
                draw.text((x, 100 + n * STEP), shaped(text) if text == QUEUES[3] and BUNDLE.is_dir() else text, font=font, fill=0)
    image.convert("RGB").save(path, "PDF", resolution=200)


def words_of_page(month: str) -> tuple[ocr_reader.OCRWord, ...]:
    """What the reader gives for the page, with one number in doubt."""
    words = []
    for n, line in enumerate(lines_on_page(month)):
        for column, (x, text) in enumerate(zip(COLUMNS, line)):
            if text:
                doubted = n == 3 and column == 2
                words.append(ocr_reader.OCRWord(text, x, 100 + n * STEP, 30 * len(text), 44, 96,
                                                CROP if doubted else None, "readings_differ" if doubted else ""))
    return tuple(words)


class FileModel(GoodModel):
    """Answers for the columns of the invented report."""

    def table_item(self, p, lines):
        item, subject, field = (p[k]["enum"][0] for k in ("item", "subject", "field"))
        if subject != "T1":
            ref, name = lines[subject]
            value = f"{name} of the queue report" if field == "meaning" else "none" if field == "unit" else name
            return {"item": item, "subject": subject, "field": field, "assertion": assertion(value, ref)}
        handle, ref = next(iter(lines.values()))
        value = {"grain": "one queue on one day", "row_kind": "event", "identity": None, "period": "the day"}[field]
        return {"item": item, "subject": subject, "field": field, "assertion": assertion(value, ref)}

    def column_item(self, p, lines):
        item, source = p["item"]["enum"][0], p["source"]["enum"][0]
        ref, name = lines[source]
        target = next((t for t in p["target"]["enum"] if t in lines and lines[t][1].casefold() == name.casefold()), None)
        return {"item": item, "relation": "same" if target else "different", "source": source, "target": target,
                "meaning": assertion(f"{name} of the queue report", ref),
                "transform": assertion({"cast": "exact", "scale": "1", "offset": "0", "codes": [], "unknown_code": "block"},
                                       lines[target][0]) if target else assertion(None, ref, "no safe conversion"),
                "reason": "same name" if target else "no column of this name"}


def answer_all(service: BuildReviewService, outcome, unanswered: set[int]) -> dict[int, list]:
    """The admin: on a scanned page the true values are typed, except on the pages named in `unanswered`."""
    truth = {(n + 1, row, name): str(value) for n, month in enumerate(MONTHS)
             for row, line in enumerate(rows_of(month), start=1) for name, value in zip(("Date", "Queue", "Calls"), line)}
    asked: dict[int, list] = {}
    pages = 0
    for question in outcome.questions:
        if service._load()[2][question.id] != "open":  # noqa: SLF001 - an earlier answer made it unnecessary
            continue
        entries = service._entries(question)  # noqa: SLF001
        if question.kind == "scan":
            pages += 1
            month = next(n for n in (1, 2) if f"_2025_{n:02d}" in question.wording.split(",")[0])
            cells = service._own_fields(question)["cells"]  # noqa: SLF001
            asked[month] = cells
            if month in unanswered:
                result, _ = service.answer("admin", question.id, question.proposal_hash, "dont_know", {}, False)
            else:
                typed = {c["key"]: truth[(month, int(c["row"]), c["column"])] for c in cells}
                result, found = service.answer("admin", question.id, question.proposal_hash, "other", typed, False)
                assert result == "confirm"
                result, _ = service.answer("admin", question.id, question.proposal_hash, "other", typed, True,
                                           found["confirmation_hash"])
        elif entries:
            result = service.confirm_list("admin", question.id, question.proposal_hash, [e["key"] for e in entries])
        else:
            ids = [c.id for c in question.choices]
            # "identity": every line of these lists has its own day, so the day does tell two lines apart. Without
            # such a column the Build gives no number at all.
            choice = "event" if "event" in ids else ids[0]
            result, _ = service.answer("admin", question.id, question.proposal_hash, choice, {}, False)
            if result == "confirm":
                result, _ = service.answer("admin", question.id, question.proposal_hash, choice, {}, True)
        assert result == "saved", (question.kind, question.wording, result)
    return asked


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    case = unittest.TestCase()
    folder = tmp_path_factory.mktemp("scan")
    data = folder / "data"
    data.mkdir()
    files = []
    for month in MONTHS:
        files.append(folder / f"queue_calls_{month}.pdf")
        scanned_pdf(files[-1], month)
    svc = ConfigService.for_settings_file(folder / "settings.yaml")
    real = BUNDLE.is_dir()
    with pytest.MonkeyPatch.context() as patched:
        if not real:
            supplied = iter(MONTHS)
            patched.setattr(ocr_reader, "recognize_pdf_page", lambda *_a, **_k: words_of_page(next(supplied)))
        adapter = Scripted()
        adapter.model = FileModel()
        made = build_layer.build_layer([], svc=svc, config=svc.load(), data_root=data, adapter=adapter,
                                       token=CancelToken(), files=files)
    service = BuildReviewService(data, svc=svc)
    egress = EgressGuard.from_config(svc.load(), config_service=svc, audit_db_path=folder / "egress.sqlite",
                                     last_block_path=folder / "block.json")
    store = KnowledgeStore(dataclasses_replace(StoreSettings.from_config(svc), store_folder=str(folder / "store")))
    served = {}
    service.publisher = lambda actor: served.update(layer=layer_publish.publish_run(data, svc=svc, store=store,
                                                                                    egress=egress, actor=actor))
    service.served = lambda: str((layer_publish.served_record(store) or {}).get("map", ""))
    print("unread files:", made.unread_files)
    print("questions:", [(q.kind, q.wording.split("\n")[0]) for q in made.outcome.questions])
    print("scan cells:", [{k: v for k, v in c.items() if k != "crops"} for c in build_run.load_scans(data, svc)])
    asked = answer_all(service, made.outcome, {2})
    assert service.finish("admin") == "saved", service.overview()
    assert service.publish("admin") == "saved"
    source, shown = served["layer"]
    confirm_figures(store, source.source_id, shown)
    _outcome, _packages, approved = build_run.approve(data, svc)
    model = gm.current_build(store, source.source_id, config_service=shown, pack={}, hidden_names=())
    print("table:", approved.table_name, "columns:", [c.name for c in approved.map.group.columns])
    print("figures:", [(p.table, p.column, p.decision, p.allowed, p.reason) for p in gm.list_proposals(model)])
    auth = tr._auth(case)  # noqa: SLF001
    auth.grant_resource("analyst", [source.source_id])
    gate = af.make_gate(shown, AuthPolicySource(auth))
    engine, _entry, _admin = app_main.build_source_components(
        source, store=store, config=shown.load(), config_service=shown, pack={}, egress=egress,
        audit=AuditStore(folder / "audit.sqlite"), gate=gate, auth=auth)
    yield {"engine": engine, "approved": approved, "asked": asked, "real": real, "made": made}
    case.doCleanups()


def calls(built, month: int) -> object:
    approved = built["approved"]
    column = next(c.name for c in approved.map.group.columns if c.name.casefold() == "calls")
    last = dt.date(2025, month, ROWS)  # the admin said the month is recorded only up to this day
    rows = tw.ask(built["engine"], {"operation": gm.OP_SUM, "column": f"{approved.table_name}.{column}",
                                    "from": f"2025-{month:02d}-01", "to": last.isoformat()})
    return rows[0][1]


def test_every_value_that_was_not_read_for_certain_was_asked_one_question_a_page(built):
    kinds = [q.kind for q in built["made"].outcome.questions]
    assert kinds.count("scan") <= len(MONTHS)
    if not built["real"]:
        assert kinds.count("scan") == 2 and [c["column"] for c in built["asked"][1]] == ["Calls"]


def test_page_review_chunks_are_limited_by_the_recorded_page_size():
    from autorag.engine.build_questions import _Builder, _scan_pages

    cells = [{"file": "report.pdf", "page": 4, "table_id": "t", "column_id": "c", "row": n,
              "read": str(n), "column": "Revenue", "review_page_size": 24} for n in range(200)]
    builder = _Builder(0)
    _scan_pages(builder, cells)
    sizes = [len(q.choices[0].effect.values) for q in builder.questions]
    assert sizes == [24] * 8 + [8]
    assert sum(sizes) == len(cells)


def test_exact_sum_confirmation_is_attached_as_a_visible_proof():
    from autorag.engine.scan_table import page_table

    raw = (ocr_reader.OCRWord("Queue", 0, 0, 50, 20, 95), ocr_reader.OCRWord("Calls", 200, 0, 50, 20, 95),
           ocr_reader.OCRWord("North", 0, 40, 50, 20, 95), ocr_reader.OCRWord("5", 200, 40, 12, 20, 50),
           ocr_reader.OCRWord("South", 0, 80, 50, 20, 95), ocr_reader.OCRWord("7", 200, 80, 12, 20, 50),
           ocr_reader.OCRWord("Total", 0, 120, 50, 20, 95), ocr_reader.OCRWord("12", 200, 120, 24, 20, 50))
    judged = ocr_reader.judge_words(raw, (raw,), minimum_confidence=70, line_tolerance=20, split_gap_ratio=0.2,
                                    total_words=("total",), column_tolerance=12, sum_confirms=True)
    table = page_table(judged, page=1, minimum_confidence=70, text_confidence=70, line_tolerance=20,
                       gap_ratio=0.2, minimum_rows=3, total_words=("total",))
    assert table is not None
    assert table.proofs == ((1, 1, "12", ("5", "7")),)
    single_read = ocr_reader.judge_words(raw, (), minimum_confidence=70, line_tolerance=20, split_gap_ratio=0.2,
                                         total_words=("total",), column_tolerance=12, sum_confirms=True)
    lone = page_table(single_read, page=1, minimum_confidence=70, text_confidence=70, line_tolerance=20,
                      gap_ratio=0.2, minimum_rows=3, total_words=("total",))
    assert lone is not None and lone.proofs == ()


def test_matching_sum_is_not_a_proof_when_different_readings_cancel_out():
    from autorag.engine.scan_table import page_table

    raw = (ocr_reader.OCRWord("Queue", 0, 0, 50, 20, 95), ocr_reader.OCRWord("Calls", 200, 0, 50, 20, 95),
           ocr_reader.OCRWord("North", 0, 40, 50, 20, 50), ocr_reader.OCRWord("5", 200, 40, 12, 20, 50),
           ocr_reader.OCRWord("South", 0, 80, 50, 20, 50), ocr_reader.OCRWord("7", 200, 80, 12, 20, 50),
           ocr_reader.OCRWord("Total", 0, 120, 50, 20, 50), ocr_reader.OCRWord("12", 200, 120, 24, 20, 50))
    alternate = (ocr_reader.OCRWord("Queue", 0, 0, 50, 20, 95), ocr_reader.OCRWord("Calls", 200, 0, 50, 20, 95),
                 ocr_reader.OCRWord("North", 0, 40, 50, 20, 95), ocr_reader.OCRWord("6", 200, 40, 12, 20, 95),
                 ocr_reader.OCRWord("South", 0, 80, 50, 20, 95), ocr_reader.OCRWord("6", 200, 80, 12, 20, 95),
                 ocr_reader.OCRWord("Total", 0, 120, 50, 20, 95), ocr_reader.OCRWord("12", 200, 120, 24, 20, 95))
    judged = ocr_reader.judge_words(raw, (alternate,), minimum_confidence=70, line_tolerance=20, split_gap_ratio=0.2,
                                    total_words=("total",), column_tolerance=12, sum_confirms=True)
    table = page_table(judged, page=1, minimum_confidence=70, text_confidence=70, line_tolerance=20,
                       gap_ratio=0.2, minimum_rows=3, total_words=("total",))
    assert table is not None and table.proofs == ()


def test_one_right_number_from_the_scanned_table(built):
    assert int(calls(built, 1)) == sum(row[2] for row in rows_of("2025_01"))


def test_a_number_nobody_confirmed_gives_no_answer_and_says_why(built):
    # a doubted number or day blocks the sum; a doubted name of a queue does not
    if not any(c["column"] in ("Date", "Calls") for c in built["asked"].get(2, ())):
        assert int(calls(built, 2)) == sum(row[2] for row in rows_of("2025_02"))  # nothing was in doubt there
        return
    with pytest.raises(LookupError) as refused:
        calls(built, 2)
    print(refused.value)
    assert "scan" in str(refused.value)
    if not built["real"]:
        assert "1 values of" in str(refused.value)  # the chat says how many numbers are left out


# ---- the sum proof: every way two agreeing readings could still let a wrong number through
def _column_page(parts, total="12", confidence=50, label="Total"):
    words = [ocr_reader.OCRWord(value, 0, 40 * n, 30, 20, confidence) for n, value in enumerate(parts)]
    y = 40 * len(parts)
    return (*words, ocr_reader.OCRWord(label, -90, y, 50, 20, 95), ocr_reader.OCRWord(total, 0, y, 30, 20, confidence))


def _sure(primary, others, sum_confirms):
    judged = ocr_reader.judge_words(primary, others, minimum_confidence=70, line_tolerance=10, split_gap_ratio=0.2,
                                    total_words=("total",), column_tolerance=12, sum_confirms=sum_confirms)
    return [w.text for w in judged if ocr_reader._NUMBER_RE.search(w.text) and not ocr_reader._is_unsure(w, 70)]


def test_the_sum_proof_is_shipped_switched_off():
    assert ConfigService().engine_setting("sources_admin", "ocr_sum_confirms") is False


def test_both_readings_wrong_the_same_way_would_pass_the_sum_proof_so_it_is_off():
    wrong = _column_page(("5", "7"))  # printed: 6 and 6
    assert _sure(wrong, (wrong,), True) == ["5", "7", "12"]  # why the proof is off
    assert _sure(wrong, (wrong,), False) == []


@pytest.mark.parametrize("primary,other", [
    (_column_page(("5", "7")), _column_page(("6", "6"))),  # two errors that cancel out
    (_column_page(("5", "7")), _column_page(("5", "7"), total="13")),  # the total read differently
    (_column_page(("5", "7"), total="13"), _column_page(("5", "7"), total="13")),  # a wrong total
    (_column_page(("5", "7", "12", "4"), total="16"), _column_page(("5", "7", "12", "4"), total="16")),  # a subtotal
])
def test_a_column_that_does_not_prove_itself_keeps_its_numbers_asked(primary, other):
    for sum_confirms in (True, False):
        assert _sure(primary, (other,), sum_confirms) == []


def test_a_number_moved_to_the_neighbour_column_is_not_proved():
    page = _column_page(("5", "7"))
    moved = (page[0], ocr_reader.OCRWord("7", 200, 40, 30, 20, 50), *page[2:])
    sure = _sure(page, (moved,), True)
    assert "7" not in sure and "12" not in sure and "5" not in sure


def test_one_document_is_one_review_over_all_its_pages():
    from autorag.engine.build_questions import _Builder, _scan_pages

    cells = [{"file": "report.pdf", "page": page, "table_id": "t", "column_id": "c", "row": page * 100 + n,
              "read": str(n), "column": "Revenue", "review_page_size": 100} for page in (1, 2, 3) for n in range(10)]
    builder = _Builder(0)
    _scan_pages(builder, cells)
    assert [len(q.choices[0].effect.values) for q in builder.questions] == [30]


def test_an_unread_cell_of_a_table_without_a_period_closes_the_column_for_every_day(tmp_path):
    import sqlite3
    from types import SimpleNamespace as N

    from autorag.engine import scan_answers

    ready = tmp_path / "ready.sqlite"
    sqlite3.connect(ready).execute("CREATE TABLE topic_blocks(a,b,c,d,e,f)").connection.close()
    group = N(id="g", members=(N(table_id="t", period_start=None, period_end=None),),
              mappings=(N(table_id="t", source_column_id="s", canonical_column_id="c"),),
              columns=(N(id="c", name="Calls"),), identity=N(canonical_key_ids=()))
    approved = N(map=N(group=group, period_binding=N(canonical_date_column_id="d")))
    readiness = N(blocks=[])
    scan_answers.block(ready, approved, [("t", "s"), ("t", "s")], readiness, ConfigService())
    assert (readiness.blocks[0].start, readiness.blocks[0].end) == (dt.date.min, dt.date.max)
    assert readiness.blocks[0].reason.startswith("2 values of Calls")
