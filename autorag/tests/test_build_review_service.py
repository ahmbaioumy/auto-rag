"""The review service reads the actual Build journal and invented source packages."""
from __future__ import annotations

import json
import unittest
from types import SimpleNamespace

from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_runner import build_chain
from autorag.tests.test_build_chain import work
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.source_package import package_hash
from scripts.coredata import step2_scripted as scripted
from scripts.coredata import step2_world
from autorag.tests.test_app8_admin_users import AdminWorld


def test_review_service_uses_saved_questions_and_package_evidence(tmp_path):
    world = step2_world.World(tmp_path / "invented-freight", 100, months=("2024-12", "2025-01", "2025-02"))
    run = work(tmp_path, scripted.GoodModel(), name="review-run")
    packages = list(world.packages)
    original = packages[0]
    columns = list(original.payload.columns)
    columns[0] = columns[0].model_copy(update={"privacy": "private"})
    profiles = [profile.model_copy(update={"method": "none", "examined_rows": 0, "population_rows": None,
                 "truncated": False, "null_count": None, "distinct_count": None, "minimum": None,
                 "maximum": None, "examples": ()}) if profile.column_id == columns[0].resource.id else profile
                for profile in original.payload.profiles]
    payload = original.payload.model_copy(update={"columns": tuple(columns), "profiles": tuple(profiles)})
    changed = original.model_copy(update={"payload": payload})
    packages[0] = changed.model_copy(update={"package_hash": package_hash(changed)})
    packages = tuple(packages)
    outcome = build_chain(run, packages, world)
    far_figures = SimpleNamespace(result="far", typical=100, typical_others=1)
    service = BuildReviewService(run.journal, packages=packages,
                                 settings=lambda name: {"example_count": 3}[name],
                                 figures_for_question=lambda question: far_figures if question.kind == "unit" else None)

    page = service.review_page("admin")

    assert len(page["questions"]) == len(outcome.questions)
    assert page["questions"]
    assert page["questions"][0]["choices"]
    conversions = [question for question in page["questions"] if question.get("typical")]
    assert conversions
    assert conversions[0]["typical"] == {"converted": 100, "other_months": 1, "far": True,
                                          "not_comparable": False, "near": False}
    assert page["click_count"] == 0
    with run.journal._connect() as db:
        stored_click_count = db.execute("SELECT payload FROM claims WHERE claim_id=?",
                                        ("build-review-click-count",)).fetchone()
    assert json.loads(stored_click_count[0]) == {"count": 0}
    private = [column for question in page["questions"] for column in question.get("columns", ())
               if column["private"]]
    assert all(not column["values"] for column in private)
    public = [column for question in page["questions"] for column in question.get("columns", ())
              if not column["private"]]
    assert all(len(column["values"]) <= 3 for column in public)
    assert page["clear_matches"]
    clear_question_id = page["clear_matches"][0]["question_id"]
    selected_target_id = page["clear_matches"][0]["target_id"]
    assert service.confirm_clear_matches("admin", clear_question_id, (selected_target_id,)) == "saved"
    with run.journal._connect() as db:
        selected_answer = db.execute("SELECT choice_id,verbatim FROM answers WHERE question_id=? AND suspended=0",
                                     (clear_question_id,)).fetchone()
    assert selected_answer[0] == "yes"
    assert json.loads(selected_answer[1]) == {"selected_subject_ids": [selected_target_id]}


def test_answer_is_saved_once_and_stale_hash_is_asked_again(tmp_path):
    journal = BuildJournal(tmp_path / "review.sqlite")
    journal.store_question("q", "a" * 64, json.dumps({"id": "q", "proposal_hash": "a" * 64,
        "kind": "membership", "subject_ids": [], "scope": {"subject_ids": [], "period_start": None,
        "period_end": None}, "choices": [{"id": "yes", "label": "Yes", "consequence": "Keep it.",
        "effect": {"kind": "approve", "target_ids": [], "values": []}}], "evidence": [], "dependencies": [],
        "wording": "Check this.", "state": "open"}))
    service = BuildReviewService(journal, packages=())

    assert service.answer("admin", "q", "a" * 64, "yes", "", False) == "saved"
    assert service.answer("admin", "q", "a" * 64, "yes", "", False) == "saved"
    assert journal.answer_count("q") == 1
    assert service.answer("admin", "q", "b" * 64, "yes", "", False) == "stale"


def test_private_column_uses_existing_rights_and_keeps_actor_and_time(tmp_path):
    case = unittest.TestCase()
    world = AdminWorld(case, extra_sql=(
        "ALTER TABLE customers ADD COLUMN weight_class TEXT",
        "UPDATE customers SET weight_class = CASE WHEN id % 2 = 0 THEN 'Zulufeather' ELSE 'Zuluheavy' END"))
    source = step2_world.World(tmp_path / "invented-freight", 100, months=("2024-12", "2025-01", "2025-02"))
    run = work(tmp_path, scripted.GoodModel(), name="private-review")
    build_chain(run, source.packages, source)
    service = BuildReviewService(run.journal, packages=source.packages, knowledge=world.knowledge,
        settings=lambda name: {"example_count": 3}[name])
    from autorag.engine import generated_measures as gm
    assert world.knowledge.choose("customers.weight_class", gm.HIDDEN, by="ada", name="", words=(), time_column="") == "saved"

    assert service.set_private_open("ada", "customers.weight_class", True) == "saved"
    opened = next(column for column in service.review_page("ada")["private_columns"]
                  if column["id"] == "customers.weight_class")
    assert opened["open"] is True
    assert opened["last_opened_by"] == "ada"
    assert opened["last_opened_at"]
    assert service.set_private_open("ada", "customers.weight_class", False) == "saved"
