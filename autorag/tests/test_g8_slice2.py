"""Round-three tests for the early G8 UI slice."""
from __future__ import annotations

from html import escape as html_escape
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from autorag.engine.config import ConfigService
from autorag.ui.csv_import import preview_users_csv
from autorag.ui.pages import render_ask_answer, render_first_run, render_login, render_password_change, render_status, render_users
from autorag.ui.render import render_settings_page


ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / "AutoRAG_Opus_Handoff" / "auto_rag_v6_4_agent_kit" / "CX_Knowledge_Assistant_Build_Kit" / "config"
CATALOG = {
    "UI-CURRENT-PASSWORD": "Current password",
    "UI-USERNAME": "Username", "UI-PASSWORD": "Password", "UI-SIGN-IN": "Sign in",
    "UI-CURRENT-PASSWORD": "Current password", "UI-NEW-PASSWORD": "New password", "UI-CONFIRM-PASSWORD": "Confirm password",
    "UI-CHANGE-PASSWORD": "Change password", "UI-QUESTION": "Question", "UI-ASK": "Ask",
    "UI-ANSWER": "Answer", "UI-SOURCES": "Sources", "UI-WHY": "Why this answer",
    "UI-CANCEL": "Cancel", "UI-THUMB-UP": "Helpful", "UI-THUMB-DOWN": "Not helpful",
    "UI-REFRESH-HEALTH": "Refresh health", "UI-ENGINE-STATE": "Engine state",
    "UI-MODEL-STATE": "Model state", "UI-ROLE": "Role", "UI-STATUS": "Status",
    "UI-DEFAULT": "Default", "UI-RECOMMENDED": "Recommended", "UI-ALLOWED": "Allowed values",
    "UI-LEVEL": "Level", "UI-LOCKED": "Locked", "UI-HIDDEN": "Hidden", "UI-ON": "On",
    "UI-OFF": "Off", "UI-EMPTY": "Empty", "UI-NONE": "Not set", "UI-NONE-SELECTED": "None selected",
    "UI-CHANGED-ON-PAGE": "Changed on its own page", "UI-NOT-DECIDED": "Not decided yet",
     "UI-SAVE": "Save", "UI-SETTINGS-INDEX": "Settings index", "UI-BASIC": "Basic",
    "UI-ADVANCED": "Advanced", "UI-RUNNING": "Working",
    "UI-SECRET-SAVED": "Saved; leave empty to keep it", "UI-SECRET-NOT-SET": "Not set",
    "UI-CHOICE-UNAVAILABLE": "Saved value is not one of the current choices.",
    "UI-CSV-SIZE": "CSV file is too large.", "UI-CSV-MALFORMED": "CSV file is not valid.",
    "UI-CSV-HEADER": "Use username, role, and temporary_password columns.",
    "UI-CSV-ROWS": "CSV file has too many rows.", "UI-CSV-COLUMNS": "Enter three values.",
    "UI-CSV-FORMULA": "Formula-like username or role is not allowed.",
    "UI-CSV-USER-ROLE": "Username or role is not allowed.",
    "UI-CSV-DUPLICATE": "Username is already used.",
    "UI-CSV-PASSWORD": "Temporary password is too short.",
}
SHELL = {"app_title": "Assistant", "navigation": [{"label": "Main", "href": "/"}]}
FORM = {"action": "/submit", "csrf_token": "token"}
AUTOCOMPLETE = {"username": "username", "current_password": "current-password", "password": "new-password", "confirm": "new-password"}


class Dom(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.ids = []
        self.labels = []
        self.headings = []
        self.setting_values = []
        self.selected_options = {}
        self.selected_values = {}
        self.current_select = None
        self._capture_value = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "label":
            self.labels.append(attrs.get("for"))
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.headings.append(int(tag[1]))
        if tag == "span" and "setting-value" in attrs.get("class", "").split():
            self._capture_value = True
            self.setting_values.append("")
        if tag == "select":
            self.current_select = attrs.get("name")
        if tag == "option" and self.current_select:
            selected = "selected" in attrs
            self.selected_options.setdefault(self.current_select, []).append(selected)
            if selected and "disabled" not in attrs:
                self.selected_values.setdefault(self.current_select, []).append(attrs.get("value", ""))
        if tag in ("input", "select", "textarea", "button", "form"):
            pass

    def handle_data(self, data):
        if self._capture_value:
            self.setting_values[-1] += data.strip()

    def handle_endtag(self, tag):
        if tag == "span":
            self._capture_value = False
        if tag == "select":
            self.current_select = None


def page(renderer, data):
    return renderer(data, CATALOG, SHELL)


def load_schema_defaults():
    schema = ConfigService._read_yaml_dict(KIT / "config.schema.yaml", "schema")
    defaults = ConfigService._read_yaml_dict(KIT / "default.yaml", "defaults")
    return schema, defaults


def dotted(data, key):
    value = data
    for part in key.split("."):
        value = value[part]
    return value


def missing_fields(meta):
    missing = []
    for name in ("admin_label", "description", "help", "default", "recommended", "tier"):
        if name not in meta or meta[name] is None:
            missing.append(name)
        elif name in ("admin_label", "description", "help", "tier") and isinstance(meta[name], str) and not meta[name].strip():
            missing.append(name)
    return missing


def real_gaps():
    schema, _ = load_schema_defaults()
    return ["{}.{}: {}".format(group, key, ", ".join(missing_fields(meta)))
            for group, entries in schema.items() for key, meta in entries.items() if missing_fields(meta)]


GAPS = real_gaps()


def settings_metadata(schema, defaults):
    groups = []
    for group, entries in schema.items():
        items = []
        for key, spec in entries.items():
            item = dict(spec)
            item.update({
                "key": group + "." + key,
                "value": dotted(defaults, group + "." + key),
                "action": None,
                "csrf_token": None,
                "locked_reason": spec.get("locked_reason"),
                "has_value": bool(dotted(defaults, group + "." + key)) if spec.get("secret") else False,
                "null_fields_name": "null_fields",
                "present_fields_name": "present_fields",
                "enum_choice_suffix": "__choice",
            })
            items.append(item)
        groups.append({"label": group, "action": "/settings/" + group, "csrf_token": "csrf-" + group,
                       "present_fields_name": "present_fields", "null_fields_name": "null_fields",
                       "enum_choice_suffix": "__choice", "settings": items})
    return {"app_title": "Assistant", "settings_title": "Settings", "navigation": [], "groups": groups}


def test_fixture_schema_metadata_gap_is_detected():
    fixture = {"admin_label": "", "description": None, "help": " ", "default": False, "recommended": 0, "tier": ""}
    assert missing_fields(fixture) == ["admin_label", "description", "help", "tier"]


@pytest.mark.xfail(condition=bool(GAPS), strict=True, reason="real schema gaps are recorded in G8-SETTINGS-GAPS.md")
def test_real_schema_has_no_true_metadata_gaps():
    assert not GAPS


_ADDED_AFTER_G8 = (
    "answer.exclusion_words", "answer.metric_ids", "answer.search_ignore_words", "answer.text_cue_words",
    "doc_worker.active_process_limit", "doc_worker.icacls_timeout_sec", "doc_worker.pipe_buffer_bytes", "doc_worker.teardown_wait_sec",
    "doc_worker.wait_poll_sec", "privacy.release_check_min_length", "refresh_capture.default_max_pages",
    "refresh_capture.default_max_records", "refresh_capture.default_sql_page_size", "refresh_capture.lookahead_rows",
    "retrieval.embedding_model_path", "retrieval.parent_max_words", "retrieval.text_match_share", "verifier.display_decimals",
    "verifier.display_percent_decimals",
)


def test_all_real_schema_settings_render_with_readable_values_and_group_forms():
    schema, defaults = load_schema_defaults()
    metadata = settings_metadata(schema, defaults)
    html = render_settings_page(metadata, CATALOG)
    parser = Dom()
    parser.feed(html)
    count = sum(1 for tag, attrs in parser.tags if tag == "section" and "data-setting-key" in attrs)
    # 279 = 5 schedule settings (update page) and 5 of the model-led loop on top of 269 = the 248 of G8, minus knowledge.embedding_model_path (moved to retrieval.), plus the 19 settings that G4, G5, G6 and G9 and the 3 join safety settings of the links part
    # added (_ADDED_AFTER_G8 lists the first 19). Each of them must render with its label, help text and default, checked below.
    assert count == sum(len(entries) for entries in schema.values()) == 279
    for key in _ADDED_AFTER_G8 + tuple(f"refresh.{name}" for name in ("schedule_kind", "every_hours", "window_from", "window_to", "weekdays")):
        group, name = key.split(".")
        meta = schema[group][name]
        assert str(meta.get("admin_label") or "").strip() and str(meta.get("help") or "").strip(), key
        assert name in defaults[group], key
        assert 'data-setting-key="{}"'.format(key) in html, key
        assert html_escape(str(meta["admin_label"])) in html, key
    assert len(parser.ids) == len(set(parser.ids))
    assert len(parser.setting_values) == count
    for tag, attrs in parser.tags:
        if tag in ("input", "select") and attrs.get("id", "").startswith("setting-"):
            ident = attrs["id"]
            assert attrs.get("aria-describedby") == ident + "-description " + ident + "-help"
            assert ident + "-description" in parser.ids and ident + "-help" in parser.ids
    assert not re.search(r'>(?:True|False|None|\[\])<|value="(?:True|False|None|\[\])"', html)
    forms = [attrs for tag, attrs in parser.tags if tag == "form"]
    csrf = [attrs for tag, attrs in parser.tags if tag == "input" and attrs.get("name") == "csrf_token"]
    assert len(forms) == len(csrf)
    assert all(attrs.get("action") for attrs in forms)
    for group, entries in schema.items():
        for key in entries:
            assert group + "." + key in html
    assert '<h2>Basic</h2>' in html
    assert "<details><summary>Advanced</summary>" in html
    for group, entries in schema.items():
        for key, spec in entries.items():
            if spec.get("secret"):
                ident = "setting-" + group.replace(".", "-") + "-" + key.replace(".", "-")
                secret_field = next(attrs for tag, attrs in parser.tags
                                    if tag == "input" and attrs.get("type") == "password")
                assert "value" not in secret_field
                assert secret_field.get("id") == ident


def test_settings_controls_follow_schema_types_and_locks():
    schema, defaults = load_schema_defaults()
    html = render_settings_page(settings_metadata(schema, defaults), CATALOG)
    parser = Dom()
    parser.feed(html)
    controls = {attrs.get("name"): attrs for tag, attrs in parser.tags if tag in ("input", "select")}
    for group, entries in schema.items():
        for key, spec in entries.items():
            name = group + "." + key
            kind = str(spec.get("type", "string")).lower()
            is_simple = kind in ("bool", "boolean", "enum", "int", "integer", "float", "number", "string", "path", "time", "date")
            if spec.get("locked") or spec.get("secret") or not is_simple:
                continue
            field = controls[name]
            expected = "checkbox" if kind in ("bool", "boolean") else "select" if kind == "enum" and isinstance(spec.get("allowed"), list) else "number" if kind in ("int", "integer", "float", "number") else "text"
            actual = field.get("type", "select" if field.get("id") and field.get("name") == name and any(t == "select" for t, a in parser.tags if a is field) else "")
            if expected == "select":
                assert any(tag == "select" and attrs.get("name") == name for tag, attrs in parser.tags)
                assert sum(parser.selected_options[name]) == (1 if dotted(defaults, name) in spec.get("allowed", []) else 0)
            else:
                assert actual == expected
            if expected == "number" and spec.get("range"):
                assert field.get("min") == str(spec["range"][0])
                assert field.get("max") == str(spec["range"][1])
    for group, entries in schema.items():
        for key, spec in entries.items():
            name = group + "." + key
            field = controls.get(name)
            if field is not None and spec.get("locked"):
                assert "disabled" in field
            if field is not None and spec.get("secret") and not spec.get("locked"):
                assert field.get("type") == "password" and "value" not in field


def test_settings_index_targets_groups_and_advanced_stays_collapsed():
    schema, defaults = load_schema_defaults()
    html = render_settings_page(settings_metadata(schema, defaults), CATALOG)
    parser = Dom()
    parser.feed(html)
    anchors = [attrs["href"][1:] for tag, attrs in parser.tags if tag == "a" and attrs.get("href", "").startswith("#group-")]
    assert anchors
    assert all(anchor in parser.ids for anchor in anchors)
    assert html.index("<h2>Basic</h2>") < html.index("<details><summary>Advanced</summary>")
    assert len([1 for tag, attrs in parser.tags if tag == "form"]) == len(schema)
    assert CATALOG["UI-CHANGED-ON-PAGE"] in html


def test_answer_page_has_four_states_and_state_scoped_actions():
    common = {"title": "Ask", "question_form": FORM, "question": "Q"}
    ready = page(render_ask_answer, {**common, "state": "ready"})
    running = page(render_ask_answer, {**common, "state": "running", "running_text": "Working", "cancel_form": FORM})
    answered = page(render_ask_answer, {**common, "state": "answered", "answer": "A", "source_lines": ["Source: x"], "why": "Reason", "thumb_forms": {"up": FORM, "down": FORM}})
    refused = page(render_ask_answer, {**common, "state": "refused", "refusal": "Cannot answer"})
    assert ready.count("<form") == 1
    assert running.count("<form") == 2 and "Cancel" in running
    assert answered.count("<form") == 3 and "Helpful" in answered and "Source: x" in answered
    assert refused.count("<form") == 1 and "Cannot answer" in refused and "Answer</h2>" not in refused
    with pytest.raises(ValueError):
        page(render_ask_answer, {**common, "state": "mystery"})
    with pytest.raises(ValueError):
        page(render_ask_answer, {**common, "state": "answered", "answer": "A", "refusal": "No"})
    with pytest.raises(ValueError):
        page(render_ask_answer, {**common, "state": "ready", "answer": "A", "refusal": "No"})


def test_other_pages_escape_hostile_text_and_have_accessible_fields():
    hostile = '<script>alert("x")</script>'
    login = page(render_login, {**FORM, "title": hostile, "autocomplete": {"username": "username", "password": "current-password"}})
    change = page(render_password_change, {**FORM, "title": hostile, "autocomplete": {"current_password": "current-password", "password": "new-password", "confirm": "new-password"}})
    others = [
        page(render_first_run, {"title": hostile, "steps": [hostile]}),
        page(render_status, {"title": hostile, "sources": [{"source": hostile, "refresh_health": hostile}], "engine_state": hostile, "model_state": hostile}),
        page(render_users, {"title": hostile, "users": [{"username": hostile, "role": hostile, "status": hostile}]}),
    ]
    for html in [login, change, *others]:
        assert '<script>alert("x")</script>' not in html
        assert "&lt;script&gt;" in html
        assert "<script" not in html.lower() and "style=" not in html.lower()
        assert "https://" not in html
    for html in (login, change):
        parser = Dom()
        parser.feed(html)
        assert len(parser.ids) == len(set(parser.ids))
        assert all(label in parser.ids for label in parser.labels)
        assert all(any(attrs.get("id") == label for tag, attrs in parser.tags if tag == "input") for label in parser.labels)


def test_csv_preview_is_atomic_and_never_returns_password_values():
    secret = "SentinelPassword-value"
    text = "username,role,temporary_password\nAlice,reader," + secret + "\nALICE,reader," + secret + "\n"
    result = preview_users_csv(text, max_bytes=1000, max_rows=10, min_password_length=12,
                               allowed_roles=["reader"], existing_usernames=["Existing"], catalog=CATALOG)
    assert result["accepted"] == []
    assert [row["line"] for row in result["rejected"]] == [3]
    assert secret not in repr(result)
    assert result["rejected"][0]["password"] == "ok"
    bom = "\ufeffusername,role,temporary_password\nBob,reader,LongPassword123\n"
    assert preview_users_csv(bom, max_bytes=1000, max_rows=10, min_password_length=12,
                             allowed_roles=["reader"], existing_usernames=[], catalog=CATALOG)["accepted"]
    assert preview_users_csv("username;role;temporary_password\n", max_bytes=100, max_rows=10,
                             min_password_length=12, allowed_roles=["reader"], existing_usernames=[],
                             catalog=CATALOG)["rejected"][0]["reason"] == CATALOG["UI-CSV-HEADER"]


def test_manual_sections_are_schema_grounded_and_distinct():
    schema, _ = load_schema_defaults()
    # the fixture is an exact copy of the G8 manual proposal work order (CI has no project HQ folder)
    text = (Path(__file__).resolve().parent / "fixtures" / "G8-MANUAL-PROPOSAL.md").read_text(encoding="utf-8")
    sections = {}
    for group in schema:
        marker = "### " + group + "\n"
        assert marker in text
        start = text.index(marker) + len(marker)
        end_candidates = [i for i in (text.find("\n### ", start), text.find("\n## Glossary", start)) if i >= 0]
        end = min(end_candidates)
        sections[group] = text[start:end].strip()
        assert "Purpose:" in sections[group]
        assert "Settings an administrator may change:" in sections[group]
        if group == "refresh":
            assert "Typical problem and remedy:" in sections[group]
        else:
            assert "Typical problem and remedy:" not in sections[group]
    assert len(set(sections.values())) == len(schema)
    for internal in ("OWN-", "OI-", "PM DBA", "PM Ruling", "owner principle", "lead architect",
                     "Spike mark", "v6.1", "Q26a", "proof gate", "WO-", "D19", "G4", "ACC-", "2026-"):
        assert internal.casefold() not in text.casefold()
    assert not re.search(r"\\b20\\d{2}-\\d{2}-\\d{2}\\b", text)
    for group, entries in schema.items():
        markers = ("OWN-", "OI-", "PM DBA", "PM Ruling", "owner principle", "lead architect",
                   "v6.1", "Q26a", "Spike mark", "legacy fixture-only", "legacy test-only", "proof gate")
        candidates = [(key, spec) for key, spec in entries.items()
                      if not spec.get("locked") and not spec.get("secret")
                      and spec.get("type") in ("bool", "enum", "int", "float", "string", "time", "date")
                      and not any(marker.casefold() in (str(spec.get("admin_label", "")) + " " + str(spec.get("help", ""))).casefold()
                                  for marker in markers)][:3]
        for _, spec in candidates:
            if spec.get("admin_label") and spec.get("help"):
                assert spec["admin_label"] in sections[group]
                assert spec["help"] in sections[group]
