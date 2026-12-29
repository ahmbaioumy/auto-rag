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
    assert "red buttons:" in source and "self.findings.append(line)" in source
    assert "return 1 if walk.findings or walk.reds else 0" in source
    assert "WRONG NUMBER" in source and "soft=True" in source
    for question in ("Hello, what can you do?", "What is total units in March 2025?",
                     "What is total units by depot in March 2025?", "blurfle", "What is total staff cost in March 2025?"):
        assert question in source
    assert "get_by_role(\"status\")" in source
    assert 'rs.text("UI-SOURCE-TEST-AND-SAVE")' in source
    assert 'rs.text("UI-SOURCE-EXCEL-CHOOSE-WINDOW")' in source
    assert "excel-workbook-path" not in source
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
    assert "autorag/tests/test_w2flow3.py" in raw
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


def test_walk2_uses_formatted_comparisons_and_follows_the_joined_build_link() -> None:
    source = (ROOT / "scripts" / "web" / "walk2.py").read_text(encoding="utf-8")
    assert "rs.shows(right_text, known)" in source
    assert "rs.shows(wrong_text, known + 1)" in source
    assert 'visible_link(page, rs.text("UI-SOURCE-GO-BUILD"), walk)' in source
    assert 'menu(page, "UI-SETUP-BUILD", walk)' not in source
    assert "rs.redact(self.page.locator(\"body\").inner_text()[:600])" in source


def test_web_scripts_bind_password_change_submit_to_its_own_form() -> None:
    scripts = ROOT / "scripts" / "web"
    names = ("real_start.py", "walk2.py", "ui_shots.py", "columns_real.py",  # links_real.py changes no password
            
             "excel_real.py", "pdf_real.py", "askback_real.py")  # the scripts that change a password
    for name in names:
        path = scripts / name
        if not path.exists():
            continue
        source = path.read_text(encoding="utf-8")
        assert 'form[action=\'/password-change\'] button' in source, name


def test_source_checkbox_labels_are_inline_and_excel_ack_is_conditional() -> None:
    view = (ROOT / "autorag" / "ui" / "sources_view.py").read_text(encoding="utf-8")
    css = (ROOT / "autorag" / "ui" / "static" / "app.css").read_text(encoding="utf-8")
    assert "state.get(\"has_source\")" in view
    assert 'label:has(input[type="checkbox"])' in css


def test_answer_source_generation_pair_is_pinned_and_chat_has_no_build_lock() -> None:
    server = (ROOT / "autorag" / "ui" / "server.py").read_text(encoding="utf-8")
    app = (ROOT / "autorag" / "app_main.py").read_text(encoding="utf-8")
    engine = (ROOT / "autorag" / "engine" / "answer_engine.py").read_text(encoding="utf-8")
    refresh = (ROOT / "autorag" / "engine" / "knowledge_refresh.py").read_text(encoding="utf-8")
    assert "ask_with_source_lock" not in server
    assert '"generation" in takes' in app
    assert "self._tls.generation" in engine
    assert "generation: int | None = None" in refresh
    assert "self._pair_version" in app and "source_change_pending" in app


def test_build_page_has_two_line_result_and_one_next_action() -> None:
    view = (ROOT / "autorag" / "ui" / "sources_view.py").read_text(encoding="utf-8")
    admin = (ROOT / "autorag" / "ui" / "admin_pages.py").read_text(encoding="utf-8")
    assert 't("UI-SOURCE-BUILD-LATEST"' in view
    assert '"UI-ADMIN-NEXT-CHECK"' in admin
    assert '"" if recommended else form' in admin


def test_ui_shots_builds_before_it_assigns_user_table_rights() -> None:
    source = (ROOT / "scripts" / "web" / "ui_shots.py").read_text(encoding="utf-8")
    build = source.index('submit(page, yes)')
    rights = source.index('rs.add_plain_user(page, url, passwords["first"], submit)')
    assert build < rights

