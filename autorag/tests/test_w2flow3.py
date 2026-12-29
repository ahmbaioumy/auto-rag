"""GitHub-only browser walk and dependency-reopen regressions for FLOW."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_walk2_workflow_runs_both_sources_and_keeps_pictures_on_failure() -> None:
    path = ROOT / ".github" / "workflows" / "walk2.yml"
    raw = path.read_text(encoding="utf-8")
    workflow = yaml.safe_load(raw)
    triggers = workflow.get("on", workflow.get(True))
    assert triggers["push"]["branches"] == ["ci/walk2*"]
    assert raw.count("scripts/web/walk2.py") >= 2
    assert "sqlite" in raw and "excel" in raw
    assert "if: always()" in raw and "actions/upload-artifact@" in raw
    assert "@11bd71901bbe5b1630ceea73d27597364c9af683" in raw


def test_walk2_can_inject_a_failed_page_and_keeps_its_screenshot_before_red() -> None:
    source = (ROOT / "scripts" / "web" / "walk2.py").read_text(encoding="utf-8")
    assert 'os.environ.get("WALK2_BREAK_STEP") == picture' in source
    assert "self.shot(picture)" in source
    assert "raise RuntimeError(f\"walk2 step failed: {self.name}\")" in source


def test_walk2_uses_visible_steps_and_checks_all_five_user_questions() -> None:
    source = (ROOT / "scripts" / "web" / "walk2.py").read_text(encoding="utf-8")
    signed_in = source.index("rs.sign_in_on")
    assert ".goto(" not in source[signed_in:]
    assert "page.reload(" in source
    assert "exactly one visible enabled red" in source
    for question in ("Hello, what can you do?", "What is total units in March 2025?",
                     "What is total units by depot in March 2025?", "blurfle", "What is total staff cost in March 2025?"):
        assert question in source
    assert "get_by_role(\"status\")" in source
    assert 'rs.text("UI-SOURCE-TEST-AND-SAVE")' in source
    assert 'rs.text("UI-SOURCE-EXCEL-READ-PATH")' in source
    assert "form[action='/admin/sources/choice'] input[name=id]" in source
    assert 'rs.text("UI-SOURCE-SAVE-TABLES")' in source
    assert 'status.count() == 1' in source
    assert 'UI-PUBLISH-OPENED-DETAIL' in source
    assert "user-" in source


def test_walk2_workflow_exposes_hash_checked_model_choice() -> None:
    raw = (ROOT / ".github" / "workflows" / "walk2.yml").read_text(encoding="utf-8")
    assert "model:" in raw and "type: choice" in raw
    assert "options: [4b, 8b, small]" in raw
    assert "WALK2_MODEL: ${{ inputs.model || '4b' }}" in raw
    assert "autorag.tests.test_app6_integrated" in raw
    assert "autorag.tests.test_app_update_integration" in raw


def test_walk2_counts_user_sign_in_and_captures_user_page() -> None:
    source = (ROOT / "scripts" / "web" / "walk2.py").read_text(encoding="utf-8")
    user = source.index('user = context.new_page()')
    assert source.index("walk.attach(user)", user) < source.index("rs.sign_in_on(user", user)
    assert 'walk.done(True, "user-sign-in")' in source


def test_walk2_grants_only_the_existing_demo_allow_list() -> None:
    source = (ROOT / "scripts" / "web" / "walk2.py").read_text(encoding="utf-8")
    assert "rs.GRANTED" in source
    assert 'name.rsplit("/", 1)[-1] in rs.GRANTED' in source

