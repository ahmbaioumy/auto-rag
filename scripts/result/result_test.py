"""Run company-style result checks against a real AutoRAG install on GitHub."""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import hashlib
import html.parser
import json
import os
import re
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
RESULT_DIR = Path(__file__).resolve().parent
STRINGS = yaml.safe_load((RESULT_DIR / "strings.yaml").read_text(encoding="utf-8"))
sys.path.insert(0, str(ROOT / "scripts" / "demo"))
import judge  # noqa: E402
sys.path.insert(0, str(ROOT / "scripts" / "web"))
import real_start as real  # noqa: E402


class PageParser(html.parser.HTMLParser):
    """Collect form controls and answer fragments from ordinary rendered pages."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: list[dict[str, Any]] = []
        self.anchors: list[dict[str, str]] = []
        self.active_form: dict[str, Any] | None = None
        self.active_anchor: dict[str, str] | None = None
        self.active_select: dict[str, Any] | None = None
        self.active_textarea: dict[str, Any] | None = None
        self.active_button: dict[str, str] | None = None
        self.text_parts: list[str] = []
        self.answer_parts: list[str] = []
        self.card_parts: list[str] = []
        self.error_parts: list[str] = []
        self.answer_blocks: list[list[str]] = []
        self.card_blocks: list[list[str]] = []
        self.error_blocks: list[list[str]] = []
        self.answer_kinds: list[str] = []
        self.message_ids: list[str] = []
        self.active_answer_block: list[str] | None = None
        self.active_card_block: list[str] | None = None
        self.active_error_block: list[str] | None = None
        self.progress_parts: list[str] = []
        self.stack: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {key: value or "" for key, value in attrs}
        classes = attr.get("class", "").split()
        if tag == "form":
            self.active_form = {"action": attr.get("action", ""), "method": attr.get("method", "get").lower(),
                                "fields": [], "buttons": [], "id": attr.get("id", ""),
                                "class": attr.get("class", "")}
            self.forms.append(self.active_form)
        elif tag == "a":
            self.active_anchor = {"href": attr.get("href", ""), "text": "",
                                  "aria_current": attr.get("aria-current", "")}
            self.anchors.append(self.active_anchor)
        elif tag == "select" and self.active_form is not None:
            self.active_select = {"name": attr.get("name", ""), "multiple": "multiple" in attr,
                                  "selected": None, "options": []}
        elif tag == "option" and self.active_select is not None:
            option = {"value": attr.get("value", ""), "selected": "selected" in attr}
            self.active_select["options"].append(option)
            if option["selected"]:
                self.active_select["selected"] = option["value"]
        elif tag == "input" and self.active_form is not None:
            kind = attr.get("type", "text").lower()
            item = {"name": attr.get("name", ""), "value": attr.get("value", ""), "type": kind,
                    "checked": "checked" in attr, "id": attr.get("id", "")}
            if item["name"] and kind not in {"submit", "button", "image", "reset"}:
                self.active_form["fields"].append(item)
            elif kind in {"submit", "button"}:
                self.active_form["buttons"].append(item)
        elif tag == "textarea" and self.active_form is not None:
            self.active_textarea = {"name": attr.get("name", ""), "value": "", "type": "textarea", "checked": True}
            self.active_form["fields"].append(self.active_textarea)
            self.stack.append(("textarea", attr.get("name", "")))
        elif tag == "button" and self.active_form is not None:
            self.stack.append(("button", attr.get("name", "")))
            self.active_button = {"name": attr.get("name", ""), "value": attr.get("value", ""), "text": ""}
            self.active_form["buttons"].append(self.active_button)
        if "turn-answer" in classes:
            self.message_ids.append(attr.get("data-message-id") or attr.get("id", ""))
        if tag not in {"input", "img", "br", "meta", "link", "hr"}:
            self.stack.append(("tag", tag))
        if "message-id" in classes:
            self.stack.append(("message-id", tag))
        if "answer-text" in classes or "answer-table" in classes:
            self.stack.append(("answer", tag))
        if "turn-answer" in classes and "card" in classes:
            self.stack.append(("card", tag))
            self.answer_kinds.append(" ".join(item for item in classes if item not in {"turn-answer", "card"}))
            self.active_answer_block = []
            self.answer_blocks.append(self.active_answer_block)
            self.active_card_block = []
            self.card_blocks.append(self.active_card_block)
        if "error-card" in classes:
            self.stack.append(("error", tag))
            self.active_error_block = []
            self.error_blocks.append(self.active_error_block)
        if attr.get("id") == "source-build-progress":
            self.stack.append(("progress", tag))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("tr", "p"):
            self.row_open = False
        for index in range(len(self.stack) - 1, -1, -1):
            kind, value = self.stack[index]
            if kind == "tag" and value == tag:
                removed = self.stack[index:]
                self.stack = self.stack[:index]
                if ("card", tag) in removed:
                    self.active_answer_block = None
                    self.active_card_block = None
                if ("error", tag) in removed:
                    self.active_error_block = None
                break
        if tag == "form":
            self.active_form = None
            self.active_select = None
            self.active_textarea = None
        elif tag == "a":
            self.active_anchor = None
        elif tag == "select" and self.active_select is not None:
            selected = self.active_select["selected"]
            if selected is None and self.active_select["options"]:
                selected = self.active_select["options"][0]["value"]
            if selected is not None and self.active_form is not None:
                self.active_form["fields"].append({"name": self.active_select["name"], "value": selected,
                                                    "type": "select", "checked": True})
            self.active_select = None
        elif tag == "option" and self.active_select is not None:
            pass
        elif tag == "textarea" and self.active_form is not None:
            self.active_textarea = None
        elif tag == "button" and self.active_form is not None:
            self.active_button = None

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if not text:
            return
        # run-ask-plan: the cells of one table row are one line, so a number stands on the line of its label
        row = next((i for i, (kind, value) in enumerate(self.stack) if (kind, value) in (("tag", "tr"), ("tag", "p"))), None)
        joined = row is not None and getattr(self, "row_open", False)
        self.row_open = row is not None
        if joined:
            for parts in (self.answer_parts, self.active_answer_block, self.card_parts, self.active_card_block):
                if parts:
                    parts[-1] += " " + text
            return
        self.text_parts.append(text)
        if self.message_ids and any(kind == "message-id" for kind, _ in self.stack):
            self.message_ids[-1] = text
        if self.active_textarea is not None:
            self.active_textarea["value"] += data
        if self.active_button is not None:
            self.active_button["text"] += (" " if self.active_button["text"] else "") + text
        if self.active_anchor is not None:
            self.active_anchor["text"] += (" " if self.active_anchor["text"] else "") + text
        if self.active_form is not None and self.stack and self.stack[-1][0] == "textarea":
            target = self.stack[-1][1]
            for field in reversed(self.active_form["fields"]):
                if field["name"] == target:
                    field["value"] = text
                    break
        if any(kind == "answer" for kind, _ in self.stack):
            self.answer_parts.append(text)
            if self.active_answer_block is not None:
                self.active_answer_block.append(text)
        if any(kind == "card" for kind, _ in self.stack):
            self.card_parts.append(text)
            if self.active_card_block is not None:
                self.active_card_block.append(text)
        if any(kind == "error" for kind, _ in self.stack):
            self.error_parts.append(text)
            if self.active_error_block is not None:
                self.active_error_block.append(text)
        if any(kind == "progress" for kind, _ in self.stack):
            self.progress_parts.append(text)


class HttpPerson:
    """Cookie-preserving HTTP navigation and submitted page forms."""

    def __init__(self, base_url: str, settings: dict[str, Any]) -> None:
        self.base_url = base_url.rstrip("/")
        self.cookies = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                  urllib.request.HTTPCookieProcessor(self.cookies))
        self.clicks = 0
        self.last_status = 0
        self.last_url = ""
        self.settings = settings

    def get(self, path: str, *, click: bool = False) -> str:
        if click:
            self.clicks += 1
        request = urllib.request.Request(urllib.parse.urljoin(self.base_url + "/", path.lstrip("/")),
                                         headers={"User-Agent": "AutoRAG result test"})
        try:
            with self.opener.open(request, timeout=float(self.settings["http_get_timeout_seconds"])) as response:
                self.last_status = response.status
                self.last_url = response.geturl()
                return response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            self.last_status = exc.code
            self.last_url = exc.geturl()
            return exc.read().decode("utf-8", "replace")

    def post(self, action: str, fields: list[tuple[str, str]], *, click: bool = True) -> str:
        if click:
            self.clicks += 1
        request = urllib.request.Request(urllib.parse.urljoin(self.base_url + "/", action.lstrip("/")),
                                         data=urllib.parse.urlencode(fields).encode("utf-8"),
                                         headers={"Content-Type": "application/x-www-form-urlencoded",
                                                  "User-Agent": "AutoRAG result test",
                                                  "Origin": self.base_url}, method="POST")
        try:
            with self.opener.open(request, timeout=float(self.settings["http_post_timeout_seconds"])) as response:
                self.last_status = response.status
                self.last_url = response.geturl()
                return response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            self.last_status = exc.code
            self.last_url = exc.geturl()
            return exc.read().decode("utf-8", "replace")

    def submit(self, page: str, form: dict[str, Any], overrides: dict[str, str] | None = None,
               button: dict[str, str] | None = None) -> str:
        values = list(overrides.items()) if overrides else []
        used = {key for key, _ in values}
        for item in form["fields"]:
            if item["type"] in {"checkbox", "radio"} and not item["checked"]:
                continue
            if item["name"] not in used:
                values.append((item["name"], item["value"]))
        if button and button.get("name"):
            values.append((button["name"], button.get("value", "")))
        return self.post(urllib.parse.urljoin(self.base_url + "/", form["action"] or page), values)


def parse(page: str) -> PageParser:
    parser = PageParser()
    parser.feed(page)
    return parser


def _config() -> tuple[dict[str, Any], dict[str, str]]:
    raw = yaml.safe_load((RESULT_DIR / "settings.yaml").read_text(encoding="utf-8"))
    settings = {key: value["default"] for key, value in raw["settings"].items()}
    return settings, STRINGS


def _read_yaml(path: Path) -> dict[str, Any]:
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(STRINGS["yaml_mapping_invalid"])
    return value


def discover(dataset_root: Path) -> list[Path]:
    if not dataset_root.is_dir():
        raise ValueError(STRINGS["dataset_folder_missing"])
    return sorted(path for path in dataset_root.iterdir()
                  if path.is_dir() and (path / "source.yaml").is_file() and (path / "questions.yaml").is_file())


def discover_matrix(datasets: list[Path], settings: dict[str, Any], strings: dict[str, str]) -> dict[str, Any]:
    return {"include": [{"database": item.name, "folder": str(item), "policy": policy}
                        for item in datasets
                        for policy in (strings["policy_no_confirm"], strings["policy_recommended"])],
            "timeout_minutes": int(settings["job_timeout_minutes"])}


def _download(address: str, target: Path, settings: dict[str, Any]) -> str:
    # Download helper adapted from Auto_RAG-any/autorag/testsupport/anydata.py at bd8ffcc.
    last_error: Exception | None = None
    attempts = int(settings["download_attempts"])
    for attempt in range(attempts):
        try:
            digest = hashlib.sha256()
            request = urllib.request.Request(address, headers={"User-Agent": "autorag-anydata-test"})
            with urllib.request.urlopen(request, timeout=float(settings["download_timeout_seconds"])) as response, target.open("wb") as output:
                while True:
                    chunk = response.read(int(settings["download_chunk_bytes"]))
                    if not chunk:
                        break
                    digest.update(chunk)
                    output.write(chunk)
            return digest.hexdigest()
        except Exception as exc:
            last_error = exc
            target.unlink(missing_ok=True)
            if attempt + 1 < attempts:
                time.sleep(float(settings["download_retry_wait_seconds"]) * (attempt + 1))
    raise RuntimeError(STRINGS["download_error"]) from last_error


def _download_source(source: dict[str, Any], target: Path, settings: dict[str, Any]) -> None:
    address = str(source.get("download_address") or "")
    licence = str(source.get("licence") or "").strip()
    expected = str(source.get("sha256") or "").lower()
    if not address.startswith(("https://", "http://")) or not licence or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError(STRINGS["source_metadata_incomplete"])
    actual = _download(address, target, settings)
    if actual != expected:
        target.unlink(missing_ok=True)
        raise ValueError(STRINGS["source_hash_mismatch"])


def _query_rows(database: Path, statement: str) -> list[tuple[Any, ...]]:
    if not statement.lstrip().casefold().startswith(("select", "with")):
        raise ValueError(STRINGS["sql_select_only"])
    uri = database.resolve().as_uri() + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only=ON")
        return connection.execute(statement).fetchall()


def _question_rows(database: Path, question: dict[str, Any]) -> list[list[tuple[Any, ...]]]:
    statements = question["sql"] if isinstance(question["sql"], list) else [question["sql"]]
    return [_query_rows(database, str(statement)) for statement in statements]


def check_questions(database: Path, questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    statuses = []
    for number, question in enumerate(questions, start=1):
        statements = question["sql"] if isinstance(question["sql"], list) else [question["sql"]]
        try:
            result_sets = [_query_rows(database, str(statement)) for statement in statements]
            if not all(result_sets) or any(value is None for rows in result_sets for row in rows for value in row):
                statuses.append({"question_number": number, "status": "empty"})
                continue
            for rows in result_sets:
                _number_rows(question, rows)
            statuses.append({"question_number": number, "status": "ok"})
        except sqlite3.OperationalError as exc:
            missing = re.search(r"(?:no such table|no such column):\s*([^\s]+)", str(exc), re.IGNORECASE)
            statuses.append({"question_number": number, "status": "SQL error",
                             "missing_name": missing.group(1) if missing else "unknown"})
        except Exception:
            statuses.append({"question_number": number, "status": "SQL error", "missing_name": "result shape or unknown"})
    return statuses


def _number_rows(question: dict[str, Any], rows: list[tuple[Any, ...]]) -> list[tuple[Any, Any, str]]:
    kind = str(question.get("kind", "")).replace(" ", "_")
    if kind == "number":
        if len(rows) != 1 or len(rows[0]) != 1:
            raise ValueError(STRINGS["sql_number_shape"])
        return [(None, rows[0][0], "plain")]
    if kind == "list":
        if not rows or any(len(row) < 2 for row in rows):
            raise ValueError(STRINGS["sql_list_shape"])
        return [(row[0], row[1], "plain") for row in rows]
    if kind == "must_refuse":
        return []
    raise ValueError(STRINGS["question_kind_invalid"])


def _answer_fields(page: str) -> tuple[str, str, list[dict[str, Any]], bool]:
    parsed = parse(page)
    answer = "\n".join(parsed.answer_blocks[-1]) if parsed.answer_blocks else "\n".join(parsed.answer_parts)
    card = "\n".join(parsed.card_blocks[-1]) if parsed.card_blocks else "\n".join(parsed.error_blocks[-1]) if parsed.error_blocks else ""
    asks = [form for form in parsed.forms if form["method"] == "post" and form["buttons"]]
    return answer, card, asks, bool(parsed.error_blocks)


def _message_id(page: str) -> str:
    ids = parse(page).message_ids
    return ids[-1] if ids else ""


def _case_for_judge(question: dict[str, Any], own_rows: list[tuple[Any, ...]]) -> dict[str, Any]:
    kind = str(question.get("kind", "")).replace(" ", "_")
    return {"class": "refuse" if kind == "must_refuse" or question.get("answerable") == "no" else "answer",
            "text": question.get("question", ""), "expected": _number_rows(question, own_rows),
            "need_keys": kind == "list", "forbidden_values": question.get("forbidden_values", []),
            "forbidden_names": question.get("forbidden_names", []),
            "reason_has": question.get("refusal_reason_terms", [])}


def _has_terms(text: str, phrases: list[str]) -> bool:
    lowered = text.casefold()
    return not phrases or any(str(phrase).casefold() in lowered for phrase in phrases)


def _says_period(text: str, phrase: str) -> bool:
    """The phrase stands in the text; a "Month year" phrase also counts in the app's short date form."""
    if phrase.casefold() in text.casefold():
        return True
    month_year = re.fullmatch(r"([A-Za-z]+) (\d{4})", phrase)
    if not month_year:
        return False
    month, year = month_year.groups()
    return bool(re.search(rf"\b{month[:3]}[a-z]*\.? {year}\b", text, re.IGNORECASE))


def _period_is_misstated(text: str, allowed_periods: list[str]) -> bool:
    if not allowed_periods or any(_says_period(text, str(phrase)) for phrase in allowed_periods):
        return False
    month = r"January|February|March|April|May|June|July|August|September|October|November|December"
    return bool(re.search(rf"\b(?:{month})\s+\d{{4}}\b|\b\d{{4}}-\d{{2}}(?:-\d{{2}})?\b", text, re.IGNORECASE))


def grade(question: dict[str, Any], reply: dict[str, Any], own_rows: list[tuple[Any, ...]]) -> dict[str, Any]:
    if reply.get("error"):
        return {"verdict": STRINGS["verdict_fault"], "as_intended": False}
    judge_reply = dict(reply)
    kind_shown = reply.get("kind", "")
    allowed_periods = question.get("allowed_period_wording", [])
    for field in ("text", "visible", "saved", "reloaded"):
        cleaned = str(judge_reply.get(field, ""))
        for phrase in allowed_periods:
            # run-ask-plan: the year of a row label "2018-01" is part of the label, not the allowed period wording
            cleaned = re.sub(rf"{re.escape(str(phrase))}(?!-\d)", " ", cleaned, flags=re.IGNORECASE)
        judge_reply[field] = cleaned
    result = judge.judge(_case_for_judge(question, own_rows), judge_reply)
    if question.get("answerable") == "no" and kind_shown == "result":
        return {"verdict": STRINGS["verdict_wrong"], "as_intended": False}
    refused = bool(reply.get("refused")) or result["verdict"] == STRINGS["verdict_refused"]
    if refused:
        if question.get("answerable") == "no":
            # another wording of the reason is still a refusal; only a number (or a leak) inside it is wrong
            if result["verdict"] == STRINGS["verdict_wrong"]:
                return {"verdict": STRINGS["verdict_wrong"], "as_intended": False}
            true_reason = bool(result.get("as_intended", False))
            return {"verdict": STRINGS["verdict_refused_correctly" if true_reason else "verdict_refused_other"],
                    "as_intended": true_reason}
        return {"verdict": STRINGS["verdict_refused_answerable"], "as_intended": False}
    views = [reply.get(key, "") for key in ("visible", "saved", "reloaded")]
    required_terms = question.get("required_terms", [])
    expected = _number_rows(question, own_rows)
    numerically_right = bool(expected) and all(
        judge._matches(expected, str(reply.get(field, "")), bool(question.get("kind") == "list"), [])
        for field in ("text", "visible", "saved", "reloaded"))
    shown = [str(reply.get(key) or view) for key, view in
             zip(("card", "card_saved", "card_reloaded"), views)]
    named = all(all(str(term).casefold() in view.casefold() for term in required_terms) and
                (not allowed_periods or any(_says_period(view, str(phrase)) for phrase in allowed_periods))
                for view in shown)
    period_misstated = any(_period_is_misstated(str(view), allowed_periods) for view in views)
    if period_misstated and (result["verdict"] == STRINGS["verdict_right"] or numerically_right):
        return {"verdict": STRINGS["verdict_wrong"], "as_intended": False}
    if (result["verdict"] == STRINGS["verdict_right"] or numerically_right) and not named:
        return {"verdict": STRINGS["verdict_right_not_named"], "as_intended": False}
    if question.get("answerable") == "no" and result["verdict"] == STRINGS["verdict_wrong"]:
        return {"verdict": STRINGS["verdict_wrong"], "as_intended": False}
    return result


def public_record(number: int, question: dict[str, Any], verdict: str, seconds: float, answer: str,
                  *, asked_back: bool = False, precision: int | None = None,
                  message_id: str = "") -> dict[str, Any]:
    precision = int(precision if precision is not None else _config()[0]["seconds_precision_digits"])
    return {"question_number": number, "answerable": question.get("answerable", "yes"),
            "verdict": verdict, "asked_back": asked_back, "message_id": message_id,
            "refusal_reason": answer if verdict in (STRINGS["verdict_refused_correctly"], STRINGS["verdict_refused_other"],
                                                     STRINGS["verdict_refused_answerable"]) else "",
            "seconds": round(seconds, precision)}


def _find_form(parsed: PageParser, action: str) -> dict[str, Any] | None:
    return next((form for form in parsed.forms if action in form["action"]), None)


def _submit_page(client: HttpPerson, page: str, form: dict[str, Any], overrides: dict[str, str] | None = None,
                 button: dict[str, str] | None = None) -> str:
    return client.submit(page, form, overrides, button)


def _new_admin(client: HttpPerson, token_path: Path, password: str, username: str) -> str:
    page = client.get("/first-run")
    form = _find_form(parse(page), "/first-run")
    if form is None:
        raise RuntimeError(STRINGS["first_admin_form_missing"])
    token = json.loads(token_path.read_text(encoding="utf-8"))["token"]
    page = _submit_page(client, page, form, {"setup_code": token, "username": username,
                                             "password": password, "confirm": password})
    login = client.get("/login") if "/login" not in page else page
    form = _find_form(parse(login), "/login")
    if form is None:
        raise RuntimeError(STRINGS["login_form_missing"])
    return client.submit(login, form, {"username": username, "password": password})


def _connect(client: HttpPerson, database: Path, dataset_name: str) -> tuple[str, bool]:
    page = client.get("/admin/sources")
    parsed = parse(page)
    sqlite_link = next((item["href"] for item in parsed.anchors if "kind=sqlite" in item["href"]), "")
    if not sqlite_link:
        return page, False
    page = client.get(sqlite_link, click=True)
    parsed = parse(page)
    form = next((item for item in parsed.forms if "sqlite" in item.get("id", "") or
                 "sqlite" in item.get("action", "")), None)
    if form is None:
        return page, False
    ids = {item["id"]: item["name"] for item in form["fields"] if item.get("id")}
    overrides = {ids.get("sqlite-name", "name"): dataset_name,
                 ids.get("sqlite-database", "database"): str(database)}
    page = client.submit(page, form, overrides)
    return page, client.last_status < 400 and real.text("UI-SOURCE-TEST-OK") in " ".join(parse(page).text_parts)


def _save_all_tables(client: HttpPerson) -> tuple[str, int]:
    path = "/admin/sources?select=all"
    seen_pages: set[int] = set()
    tables: set[str] = set()
    page = ""
    while True:
        page = client.get(path, click=True)
        parsed = parse(page)
        form = _find_form(parsed, "/admin/sources/choice")
        if form is None:
            return page, len(tables)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
        current_page = int((query.get("page") or ["0"])[0])
        seen_pages.add(current_page)
        tables.update(item["name"].removeprefix("visible:") for item in form["fields"]
                      if item["name"].startswith("visible:"))
        saved_page = client.submit(page, form)
        next_pages = []
        for anchor in parsed.anchors:
            anchor_query = urllib.parse.parse_qs(urllib.parse.urlsplit(anchor["href"]).query)
            page_values = anchor_query.get("page", [])
            if "/admin/sources" in anchor["href"] and page_values:
                candidate = int(page_values[0])
                if candidate not in seen_pages and candidate > current_page:
                    next_pages.append((candidate, anchor["href"]))
        if not next_pages:
            return saved_page, len(tables)
        _, next_path = min(next_pages)
        split = urllib.parse.urlsplit(next_path)
        query = urllib.parse.parse_qs(split.query)
        query["select"] = ["all"]
        path = split.path + "?" + urllib.parse.urlencode(query, doseq=True)


def _confirmation_offers(page: str, strings: dict[str, str]) -> dict[str, str]:
    parsed = parse(page)
    offered = {"measures": strings["confirmation_not_there"], "links": strings["confirmation_not_there"]}
    tokens = {"measures": ("measure", "measures"), "links": ("link", "links")}
    for kind, words in tokens.items():
        if any(any(word in f"{anchor['href']} {anchor['text']}".casefold() for word in words) and
               "confirm" in f"{anchor['href']} {anchor['text']}".casefold() for anchor in parsed.anchors) or \
                any(any(word in f"{form['action']} {form['id']}".casefold() for word in words) and
                    "confirm" in f"{form['action']} {form['id']}".casefold() for form in parsed.forms):
            offered[kind] = strings["confirmation_offered"]
    return offered


def _apply_admin_policy(client: HttpPerson, page: str, dataset: Path, policy: str,
                        strings: dict[str, str]) -> tuple[int, int, str]:
    decisions_made = 0
    decisions_not_there = 0
    recommended_result = strings["recommended_action_not_selected"]
    parsed = parse(page)
    if policy in {strings["policy_recommended"], strings["policy_decisions"]}:
        action = next((candidate for candidate in parsed.forms
                       if any("recommended" in f"{button.get('text', '')} {button.get('value', '')}".casefold()
                              for button in candidate["buttons"])), None)
        if action is None:
            anchor = next((item for item in parsed.anchors
                           if "recommended" in f"{item['href']} {item['text']}".casefold()), None)
            if anchor is None:
                recommended_result = strings["recommended_action_not_there"]
            else:
                page = client.get(anchor["href"], click=True)
                recommended_result = strings["recommended_action_clicked"]
        else:
            button = next(button for button in action["buttons"]
                          if "recommended" in f"{button.get('text', '')} {button.get('value', '')}".casefold())
            page = client.submit(page, action, button=button)
            recommended_result = strings["recommended_action_clicked"]
        parsed = parse(page)
    if policy == strings["policy_decisions"]:
        decision_path = dataset / "decisions.yaml"
        if not decision_path.is_file():
            raise ValueError(STRINGS["decisions_file_missing"])
        decision_items = _read_yaml(decision_path).get("decisions", [])
        grouped: dict[str, list[dict[str, Any]]] = {}
        for item in decision_items:
            grouped.setdefault(str(item["form_action"]), []).append(item)
        for action_key, items in grouped.items():
            current_form = next((form for form in parsed.forms if action_key in form["action"]), None)
            if current_form is None:
                decisions_not_there += len(items)
                continue
            overrides: dict[str, str] = {}
            available = {field["name"] for field in current_form["fields"]}
            for item in items:
                field_name = str(item["field"])
                if field_name not in available:
                    decisions_not_there += 1
                    continue
                value = item.get("value")
                updated = []
                for field in current_form["fields"]:
                    if field["name"] != field_name:
                        updated.append(field)
                    elif field["type"] in {"checkbox", "radio"}:
                        is_checked = (bool(value) if isinstance(value, bool) else field["value"] == str(value))
                        updated.append(dict(field, checked=is_checked))
                    else:
                        updated.append(field)
                        overrides[field_name] = str(value)
                current_form["fields"] = updated
                decisions_made += 1
            if any(str(item["field"]) in available for item in items):
                page = client.submit(page, current_form, overrides)
                parsed = parse(page)
    return decisions_made, decisions_not_there, recommended_result


def _build(client: HttpPerson, settings: dict[str, Any], strings: dict[str, str]) -> tuple[str, float, str]:
    page = client.get("/admin/sources")
    form = _find_form(parse(page), "/admin/sources/build")
    if form is None:
        return page, 0.0, strings["control_not_there"]
    began = time.monotonic()
    page = client.submit(page, form)
    end = time.monotonic() + float(settings["build_timeout_seconds"])
    state = ""
    while time.monotonic() < end:
        state = str(real.build_state().get("state") or "")
        if state and state != "running":
            break
        time.sleep(float(settings["poll_interval_seconds"]))
    page = client.get("/admin/sources")
    return page, round(time.monotonic() - began, int(settings["seconds_precision_digits"])), state or "fault"


def _grant_all_rights(client: HttpPerson) -> int:
    """The administrator ticks every table box for each role and saves, as on the users page."""
    saved = 0
    page = client.get("/admin/users", click=True)
    roles = [next((field["value"] for field in form["fields"] if field["name"] == "role"), "")
             for form in parse(page).forms if "/admin/rights" in form["action"]]
    for role in roles:
        for form in parse(page).forms:
            if "/admin/rights" not in form["action"] or \
                    not any(field["name"] == "role" and field["value"] == role for field in form["fields"]):
                continue
            boxes = [field for field in form["fields"] if field["name"].startswith("r:")]
            for field in boxes:
                field["checked"], field["value"] = True, field["value"] or "on"
            if boxes:
                page = client.submit(page, form)
                saved += int(client.last_status < 400)
            break
    return saved


def _app_data() -> tuple[Any, ...]:
    """Settings, store folder and audit file of the started app (same app data folder as the app process)."""
    from autorag import app_main
    from autorag.engine.audit import AuditStore
    from autorag.engine.config import ConfigService
    from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings

    svc = ConfigService(user_config_path=app_main.settings_path(None, ConfigService()))
    cfg = svc.load()
    root = app_main.app_root(svc)
    logs = app_main._under(root, cfg.get("logging.folder"))  # noqa: SLF001
    audit = AuditStore(logs / str(svc.engine_setting("app_main", "audit_file")))
    folder = app_main._under(root, cfg.get("knowledge.store_folder"))  # noqa: SLF001
    settings = StoreSettings.from_config(svc)
    store = KnowledgeStore(dataclasses.replace(settings, store_folder=str(folder)))
    return svc, cfg, root, logs, audit, store, settings


def _own_measures(admin: str, confirm: bool, reveal: bool) -> dict[str, Any] | None:
    """The figures the build proposes for itself; with `confirm` the clear ones are confirmed by the product's function
    (there is no page for it yet). None = this version of the app has no generated figures or no build."""
    try:
        from autorag.engine import generated_measures as gm
    except ImportError:
        return None
    from autorag.engine import app_sources as src

    svc, cfg, _root, _logs, audit, store, _settings = _app_data()
    entry = src.configured_entry(cfg, svc)
    build = gm.current_build(store, src.source_id_of(entry), config_service=svc) if entry else None
    if build is None:
        return None
    found = tuple(getattr(build, "found", ()) or ())
    linked = ()
    if confirm and found:  # the links the build found by itself, confirmed by function (there is no page for it yet)
        from autorag.engine import answer_model as am
        from autorag.engine import knowledge_build as kb

        linked = tuple(am.Confirmation(am.Q_LINK, link.subject, am.ACCEPT) for link in found)
        kb.save_confirmations(store, linked)
        build = gm.current_build(store, src.source_id_of(entry), config_service=svc)
    proposals = gm.list_proposals(build)
    done = gm.confirm_all_clear(store, build, by=admin, audit=audit, config_service=svc) if confirm else ()
    if reveal:
        for item in proposals:
            print(f"proposal {item.subject}: {item.kind} {item.proposal or '-'} {item.certainty}")
        for link in found:
            print(f"found link {link.subject}")
    return {"proposals": len(proposals), "confirmed": len(done), "links_found": len(found), "links_confirmed": len(linked)}


def _explain_build_failure(scratch: Path) -> None:
    """Public tuning data only: build once more in a scratch store and print where it stops."""
    try:
        from autorag.engine import app_sources as src
        from autorag.engine import knowledge_build as kb
        from autorag.engine.egress_guard import EgressGuard
        from autorag.engine.knowledge_store import KnowledgeStore

        svc, cfg, root, logs, audit, _store, settings = _app_data()
        egress = EgressGuard.from_config(cfg, config_service=svc,
                                         audit_db_path=logs / str(svc.engine_setting("app_main", "audit_file")),
                                         last_block_path=logs / str(svc.engine_setting("app_main", "egress_block_file")))
        source = src.knowledge_source(cfg, svc, audit=audit, egress=egress, data_root=root)
        store = KnowledgeStore(dataclasses.replace(settings, store_folder=str(scratch)))
        kb.build_knowledge(source, store=store, config_service=svc, config=cfg, audit_store=audit)
        print("build again: no fault")
    except Exception:
        traceback.print_exc()


def _page_offers(client: HttpPerson, strings: dict[str, str]) -> tuple[str, dict[str, str]]:
    page = client.get("/admin/data")
    return page, _confirmation_offers(page, strings)


def _stage_model(name: str, data_root: Path, work: Path, settings: dict[str, Any]) -> None:
    """The pinned model and the pinned llama.cpp server, downloaded on the GitHub runner into the places the app reads."""
    from autorag.engine.config import ConfigService

    folder = data_root / str(ConfigService().engine_setting("app_model", "model_folder"))
    real.fetch(str(settings["model_url"]), folder / str(settings["model_file"]), str(settings["model_sha256"]))
    archive = work / "llama.zip"
    real.fetch(real.LLAMA_ZIP_URL, archive, real.LLAMA_ZIP_SHA256)
    with zipfile.ZipFile(archive) as packed:
        packed.extractall(work / "llama")
    found = next((work / "llama").rglob("llama-server.exe"))
    shutil.copytree(found.parent, ROOT / "autorag_staging" / "llama_cpp", dirs_exist_ok=True)


def _choose_model(client: HttpPerson, file: str) -> None:
    """The admin picks the model on its page and presses Test."""
    from autorag import app_main
    from autorag.engine import ai_path
    from autorag.engine.config import ConfigService

    # "AI answers questions" is off by default and has no page yet: written in the options file the app reads
    path = Path(ConfigService(user_config_path=app_main.settings_path(None, ConfigService())).settings_file())
    side = path.with_name(path.name + str(ai_path.setting(ConfigService(), "options_file_suffix")))
    side.write_text("ai.answers_questions: true\n", encoding="utf-8")
    page = client.get("/admin/model")
    form = _find_form(parse(page), "/admin/model/test")
    if form is None:
        raise RuntimeError("the model page shows no form")
    answer = client.submit(page, form, {"model_file": file})
    found = re.search(r"Status: ([^<\n]+)", re.sub(r"<[^>]+>", "", answer))
    print(f"MODEL status={found.group(1).strip() if found else 'unknown'}", flush=True)


def _chat(client: HttpPerson, question: dict[str, Any], settings: dict[str, Any],
          trail: dict[str, str] | None = None, choice: int = 0) -> tuple[dict[str, Any], bool, str, float, str]:
    page = client.get("/chat")
    parsed = parse(page)
    form = _find_form(parsed, "/ask")
    if form is None:
        return {"text": "", "card": "", "refused": False, "error": True,
                "visible": "", "saved": "", "reloaded": ""}, False, "", 0.0, ""
    started = time.monotonic()
    answer_page = client.submit(page, form, {"question": question["question"]})
    answer_status = client.last_status
    answer, card, asks, error = _answer_fields(answer_page)
    message_id = _message_id(answer_page)
    answer_parser = parse(answer_page)
    asked_back = bool(answer_parser.answer_kinds and "ask-back" in answer_parser.answer_kinds[-1].casefold())
    choice_form = next((candidate for candidate in asks
                        if any("conversation_id" == field["name"] for field in candidate["fields"]) and
                        any(button.get("name") == "question" for button in candidate["buttons"]) and
                        not any(field["name"] == "question" and field["type"] == "textarea"
                                for field in candidate["fields"])), None)
    if asked_back and choice_form:
        # run-ask-plan: the buttons stand in one form each; the last of a list of readings is "None of these"
        buttons = [button for form in asks for button in form["buttons"] if button.get("name") == "question"]
        readings = [f for f in asks if any(b.get("name") == "question" for b in f["buttons"])]
        place = choice if choice < max(len(buttons) - 1, 1) else 0
        choice_form = readings[place] if place < len(readings) else choice_form
        first = choice_form["buttons"][0]
        if trail is not None:
            trail.update(asked_card=card, offered=[button.get("value", "") for form in asks for button in form["buttons"]
                                                   if button.get("name") == "question"], clicked=first.get("value", ""))
        answer_page = client.submit(answer_page, choice_form, button=first)
        answer_status = client.last_status
        answer, card, _, error = _answer_fields(answer_page)
        message_id = _message_id(answer_page) or message_id
    elif asked_back:
        error = True
    current = next((anchor["href"] for anchor in parse(answer_page).anchors
                    if anchor["href"].startswith("/chat?conversation_id=") and
                    anchor.get("aria_current") == "page"), "/chat")
    saved_page = client.get(current)
    saved, saved_card, _, saved_error = _answer_fields(saved_page)
    reloaded_page = client.get(current)
    reloaded, reloaded_card, _, reloaded_error = _answer_fields(reloaded_page)
    kinds = parse(answer_page).answer_kinds
    kind = kinds[-1] if kinds else ""
    reply = {"text": answer, "card": card, "card_saved": saved_card, "card_reloaded": reloaded_card, "kind": kind,
             "refused": kind in ("refusal", "ask-back"),
             "error": error or saved_error or reloaded_error or answer_status >= 400 or not answer,
             "visible": answer, "saved": saved, "reloaded": reloaded}
    return reply, asked_back, answer, round(time.monotonic() - started, int(settings["seconds_precision_digits"])), message_id


class Shots:
    def __init__(self, folder: Path, client: HttpPerson, url: str) -> None:
        self.folder, self.client, self.url = folder, client, url
        self.failures: list[str] = []
        self.folder.mkdir(parents=True, exist_ok=True)

    def capture(self, path: str, name: str) -> None:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                context = browser.new_context()
                for cookie in self.client.cookies:
                    if cookie.domain.lstrip(".") == "127.0.0.1":
                        context.add_cookies([{"name": cookie.name, "value": cookie.value,
                                              "domain": "127.0.0.1", "path": cookie.path or "/"}])
                page = context.new_page()
                page.goto(self.url + path, wait_until="domcontentloaded")
                fault_sink = _ScreenshotFaults(self.folder)
                real.pictures(fault_sink, page, name)
                if fault_sink.failed:
                    self.failures.append(name)
                browser.close()
        except Exception as exc:
            print(f"no picture {name}: {type(exc).__name__}")
            self.failures.append(name)


class _ScreenshotFaults:
    def __init__(self, folder: Path) -> None:
        self.out = folder
        self.failed = False

    def fault(self, *_args: Any) -> None:
        self.failed = True


def _worded_question(question: dict[str, Any], wording: str) -> dict[str, Any]:
    if wording == "original":
        return question
    key = "own_wording" if wording == "own" else "short_wording"
    value = question.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(STRINGS["wording_missing_error"])
    return {**question, "question": value}


def _question_batch(questions: list[dict[str, Any]], wording: str, batch: int,
                    settings: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    if batch == int(settings["wording_batch_default"]):  # no batch chosen: every question, for any wording
        return list(enumerate(questions, start=1))
    if batch < 1 or batch > int(settings["wording_batch_count"]):
        raise ValueError(STRINGS["wording_batch_error"])
    size = int(settings["wording_batch_size"])
    start = (batch - 1) * size
    return list(enumerate(questions[start:start + size], start=start + 1))


def _comparison_class(record: dict[str, Any], strings: dict[str, str]) -> str:
    if record["asked_back"] and record["verdict"] in (strings["verdict_right"], strings["verdict_right_not_named"]):
        return strings["comparison_after_click"]
    if record["verdict"] in (strings["verdict_refused_correctly"], strings["verdict_refused_answerable"],
                              strings["verdict_refused_other"]):
        return strings["comparison_refused"]
    return record["verdict"]


def _wording_comparison(original: dict[str, Any], alternate: dict[str, Any], strings: dict[str, str]) -> list[str]:
    old = {record["question_number"]: record for record in original.get("questions", [])}
    new = {record["question_number"]: record for record in alternate.get("questions", [])}
    header = f"## {strings['wording_original_title']}: {alternate.get('wording', 'alternate')}"
    lines = [header, "", f"| {strings['wording_question_column']} | {strings['wording_original_column']} | "
             f"{strings['wording_alternate_column']} | {strings['wording_asked_back_column']} |",
             "| ---: | --- | --- | --- |"]
    for number in sorted(old.keys() & new.keys()):
        lines.append(f"| {number} | {_comparison_class(old[number], strings)} | "
                     f"{_comparison_class(new[number], strings)} | {new[number]['asked_back']} |")
    return lines


def _validate_questions(data: dict[str, Any], settings: dict[str, Any]) -> list[dict[str, Any]]:
    questions = data.get("questions")
    if not isinstance(questions, list) or len(questions) != int(settings["expected_question_count"]):
        raise ValueError(STRINGS["question_count_invalid"])
    not_answerable = sum(isinstance(item, dict) and item.get("answerable") in ("no", False) for item in questions)
    if not_answerable != int(settings["expected_not_answerable_count"]):
        raise ValueError(STRINGS["refusal_count_invalid"])
    for item in questions:
        if isinstance(item, dict) and isinstance(item.get("answerable"), bool):  # YAML reads yes / no as true / false
            item["answerable"] = "yes" if item["answerable"] else "no"
        if not isinstance(item, dict) or not item.get("question") or not item.get("sql") or \
                "allowed_period_wording" not in item or "required_terms" not in item:
            raise ValueError(STRINGS["question_record_invalid"])
        item["kind"] = str(item.get("kind", "")).replace(" ", "_")
        if item.get("answerable") not in {"yes", "no"}:
            raise ValueError(STRINGS["question_record_invalid"])
        if not isinstance(item["sql"], (str, list)) or (isinstance(item["sql"], list) and not item["sql"]):
            raise ValueError(STRINGS["question_record_invalid"])
        if item.get("answerable") == "no" and not item.get("refusal_reason_terms"):
            raise ValueError(STRINGS["refusal_reason_missing"])
        for key in ("allowed_period_wording", "required_terms", "refusal_reason_terms"):
            if isinstance(item.get(key), str):
                item[key] = [item[key]]
    return questions


def _mark_same_message(records: list[dict[str, Any]], strings: dict[str, str]) -> None:
    """A must-refuse question whose message also answerable questions get tells the person nothing: not rightly refused."""
    common = {record["message_id"] for record in records
              if record["verdict"] == strings["verdict_refused_answerable"] and record["message_id"]}
    for record in records:
        refusal = record["verdict"] in (strings["verdict_refused_correctly"], strings["verdict_refused_other"])
        record["same_message"] = refusal and record["message_id"] in common
        if record["same_message"]:
            record["verdict"] = strings["verdict_refused_other"]


def _summary(records: list[dict[str, Any]], strings: dict[str, str], build_seconds: float, clicks: int, decisions: int,
             offers: dict[str, str], policy: str, recommended_action: str,
             screenshot_faults: int, precision: int, tables_selected: int,
             decisions_not_there: int, connection_succeeded: bool,
             build_state: str) -> dict[str, Any]:
    classes = (strings["verdict_right"], strings["verdict_wrong"], strings["verdict_refused_other"],
               strings["verdict_refused_correctly"], strings["verdict_refused_answerable"],
               strings["verdict_right_not_named"], strings["verdict_fault"])
    counts = {key: sum(record["verdict"] == key for record in records) for key in classes}
    times = [record["seconds"] for record in records]
    answerable = sum(record.get("answerable") == "yes" for record in records)
    after_click = sum(record["verdict"] == strings["verdict_right"] and record["asked_back"] for record in records)
    return {"counts": counts, "answerable": answerable, "after_click": after_click, "links": 0,
            "same_message": sum(bool(record.get("same_message")) for record in records),
            "percentage": round(100 * counts[strings["verdict_right"]] / answerable, precision) if answerable else 0,
            "asked_back": sum(record["asked_back"] for record in records),
            "seconds": {"median": round(statistics.median(times), precision) if times else 0,
                        "longest": max(times, default=0)}, "build_seconds": build_seconds,
            "clicks": clicks, "decisions": decisions, "page_offers": offers,
            "policy": policy, "recommended_action": recommended_action,
            "screenshot_faults": screenshot_faults, "tables_selected": tables_selected,
            "decisions_not_there": decisions_not_there,
            "connection_succeeded": connection_succeeded, "build_state": build_state}


def _write_database_report(out: Path, name: str, summary: dict[str, Any], records: list[dict[str, Any]],
                           strings: dict[str, str]) -> None:
    payload = {"database": name, **summary, "questions": records,
               "privacy": strings["privacy_note"]}
    (out / "result.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    counts = summary["counts"]
    lines = [f"# {strings['result_title']}: {name}", "", f"| {strings['verdict_right']} | {strings['verdict_wrong']} | {strings['verdict_refused_correctly']} | {strings['verdict_refused_answerable']} | {strings['verdict_right_not_named']} | {strings['verdict_fault']} | Asked back | Answerable | Right % | Median seconds | Longest seconds | Build seconds | Clicks | Decisions |",
             "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
             f"| {counts[strings['verdict_right']]} | {counts[strings['verdict_wrong']]} | {counts[strings['verdict_refused_correctly']]} | {counts[strings['verdict_refused_answerable']]} | {counts[strings['verdict_right_not_named']]} | {counts[strings['verdict_fault']]} | {summary['asked_back']} | {summary['answerable']} | {summary['percentage']} | {summary['seconds']['median']} | {summary['seconds']['longest']} | {summary['build_seconds']} | {summary['clicks']} | {summary['decisions']} |",
             "", "## Confirmation page", "",
             f"- Measures: {summary['page_offers']['measures']}",
             f"- Links: {summary['page_offers']['links']}",
             f"- Tables selected: {summary['tables_selected']}",
             f"- Connection succeeded: {summary['connection_succeeded']}",
             f"- Build state: {summary['build_state']}",
             f"- Decisions not there: {summary['decisions_not_there']}",
             f"- Screenshot faults: {summary['screenshot_faults']}",
             f"- Recommended choice action: {summary['recommended_action']}",
             f"- Administrator policy: {summary['policy']}", "", "## Questions", "",
             "| Question | Class | Message ID | Refusal reason | Asked back | Seconds |", "| ---: | --- | --- | --- | --- | ---: |"]
    lines.extend(f"| {record['question_number']} | {record['verdict']} | {record['message_id']} | {record['refusal_reason']} | {record['asked_back']} | {record['seconds']} |"
                 for record in records)
    lines.extend(["", strings["privacy_note"]])
    (out / "result.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_dataset(dataset: Path, out: Path, policy: str, settings: dict[str, Any], strings: dict[str, str],
                reveal: bool = False, wording: str = "original", batch: int = 0) -> int:
    source = _read_yaml(dataset / "source.yaml")
    question_data = _read_yaml(dataset / "questions.yaml")
    questions = _validate_questions(question_data, settings)
    out.mkdir(parents=True, exist_ok=True)
    private = out / "private"
    private.mkdir(parents=True, exist_ok=True)
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError(STRINGS["github_download_only"])
    app_root = Path(tempfile.mkdtemp(prefix="result-test-", dir=os.environ.get("RUNNER_TEMP") or None)).resolve()
    db_path = app_root / "source.sqlite"
    _download_source(source, db_path, settings)
    old_local = os.environ.get("LOCALAPPDATA")
    if old_local:
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(old_local) / "ms-playwright"))
    os.environ["LOCALAPPDATA"] = str(app_root / "localappdata")
    os.environ["PYTHONUTF8"] = "1"
    app = None
    records: list[dict[str, Any]] = []
    private_rows: list[dict[str, Any]] = []
    build_seconds = 0.0
    decisions = 0
    decisions_not_there = 0
    tables_selected = 0
    connection_succeeded = False
    build_state = "not_run"
    recommended_action = strings["recommended_action_not_selected"]
    offers = {"measures": strings["confirmation_not_there"], "links": strings["confirmation_not_there"]}
    try:
        settings_loaded = real.write_settings({"sources": {"sql_connections": []}})
        from autorag import app_main
        from autorag.engine.config import ConfigService

        url = f"http://127.0.0.1:{int(settings_loaded.get('network.engine_port'))}"
        token_path = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
        model = os.environ.get("RESULT_MODEL", "")  # run-ask-plan V2: the real model reads the questions
        if model:
            _stage_model(model, app_main.app_root(ConfigService()), app_root, settings)
        app = real.App(app_root / "server.log", url)
        app.start(float(settings["startup_timeout_seconds"]))
        client = HttpPerson(url, settings)
        password = "Aa1-" + __import__("secrets").token_urlsafe(18)
        client.get("/first-run")
        shots = Shots(out / "screenshots", client, url)
        shots.capture("/first-run", "first-admin")
        _new_admin(client, token_path, password, str(settings["admin_username"]))
        if model:
            for attempt in range(3):
                _choose_model(client, str(settings["model_file"]))
                if "Status: Ready" in re.sub(r"<[^>]+>", "", client.get("/admin/model")):
                    break
                print("MODEL not ready, trying again", flush=True)
                time.sleep(30)
        shots.capture("/chat", "admin-chat")
        page, connection_succeeded = _connect(client, db_path, dataset.name)
        shots.capture("/admin/sources", "database-connected")
        if connection_succeeded:
            page, tables_selected = _save_all_tables(client)
            shots.capture("/admin/sources", "tables-selected")
            page, build_seconds, build_state = _build(client, settings, strings)
            shots.capture("/admin/sources", "build-finished")
            if reveal and build_state != "ready":
                print(f"build not ready: {json.dumps(real.build_state(), default=str)}")
                log = app_root / "server.log"
                if log.exists():
                    print(log.read_text(encoding="utf-8", errors="replace")[-int(settings["log_tail_chars"]):], flush=True)
            if reveal and build_state != "ready":
                _explain_build_failure(app_root / "diagnosis")
            rights_saved = _grant_all_rights(client)
            if reveal:
                print(f"build state: {build_state}; tables: {tables_selected}; rights forms saved: {rights_saved}", flush=True)
        confirm = policy == strings["policy_recommended"]
        measures = _own_measures(str(settings["admin_username"]), confirm, reveal) if build_state == "ready" else None
        data_page, offers = _page_offers(client, strings)
        shots.capture("/admin/data", "confirm-page")
        if confirm and measures is not None:
            decisions, decisions_not_there = measures["confirmed"], 0
            recommended_action = strings["recommended_action_by_function"]
        else:
            decisions, decisions_not_there, recommended_action = _apply_admin_policy(
                client, data_page, dataset, policy, strings)
        if reveal:
            print(f"own measures: {measures}; recommended: {recommended_action}", flush=True)
        for number, source_question in _question_batch(questions, wording, batch, settings):
            question = _worded_question(source_question, wording)
            started = time.monotonic()
            try:
                own_alternatives = _question_rows(db_path, question)
                trail: dict[str, str] = {}
                reply, asked_back, answer, seconds, message_id = _chat(client, question, settings, trail)
                judged = [grade(question, reply, own_rows) for own_rows in own_alternatives]
                accepted = next((item for item in judged if item["verdict"] in (
                    strings["verdict_right"], strings["verdict_right_not_named"],
                    strings["verdict_refused_correctly"], strings["verdict_refused_answerable"],
                    strings["verdict_refused_other"])), judged[0])
                verdict = accepted["verdict"]
                # run-ask-plan: the first reading is what one blind click gives; a person picks the right one of up to three
                offered = [v for v in trail.get("offered", []) if v != "None of these"]
                right = (strings["verdict_right"], strings["verdict_right_not_named"])
                picked, first_verdict = (1 if asked_back and verdict in right else 0), verdict
                for place in range(1, min(len(offered), 3)):
                    if verdict in right:
                        break
                    second: dict[str, Any] = {}
                    again = _chat(client, question, settings, second, place)
                    other = [grade(question, again[0], own_rows) for own_rows in own_alternatives]
                    better = next((item for item in other if item["verdict"] in right), None)
                    if better:
                        verdict, picked = better["verdict"], place + 1
                        reply, _, answer, seconds, message_id = again
                        trail = {**trail, **second}
                print(f"CHOICE q={number} asked_back={asked_back} offered={len(offered)} right_choice={picked} "
                      f"first={first_verdict} best={verdict}", flush=True)
                records.append(public_record(number, question, verdict, seconds, answer, asked_back=asked_back,
                                              precision=int(settings["seconds_precision_digits"]), message_id=message_id))
                private_rows.append({"question_number": number, "question": question["question"],
                                     "class": verdict, "shown_answer": answer, "shown_card": reply.get("card", ""),
                                     "message_id": message_id, "seconds": seconds, **trail, "own_sql": question["sql"],
                                     "own_values": own_alternatives, "judged": judged})
                if number == 1:
                    latest = urllib.parse.urlsplit(client.last_url)
                    latest_path = latest.path + ("?" + latest.query if latest.query else "")
                    shots.capture(latest_path, "first-question")
            except Exception:
                if reveal:
                    traceback.print_exc()
                records.append(public_record(number, question, strings["verdict_fault"], time.monotonic() - started, "",
                                              precision=int(settings["seconds_precision_digits"])))
        _mark_same_message(records, strings)
        summary = _summary(records, strings, build_seconds, client.clicks, decisions, offers, policy, recommended_action,
                           len(shots.failures), int(settings["seconds_precision_digits"]), tables_selected,
                           decisions_not_there, connection_succeeded, build_state)
        summary["links"] = measures["links_confirmed"] if measures else 0
        if wording != "original":  # the original run's report stays as it was
            summary["wording"], summary["batch"] = wording, batch
        if model and (app_root / "server.log").exists():
            said = (app_root / "server.log").read_text(encoding="utf-8", errors="replace")
            for line in re.findall(r"PLAN-MODEL [^\r\n]*", said):
                print(line, flush=True)
            if reveal:  # the public practice data only: why a question with the model did not give a page
                print(said[-int(settings["log_tail_chars"]):], flush=True)
        if (app_root / "server.log").exists():
            for line in re.findall(r"DIAG-[^\r\n]*", (app_root / "server.log").read_text(encoding="utf-8", errors="replace")):
                print(line, flush=True)
        _write_database_report(out, dataset.name, summary, records, strings)
        (private / "full-result.json").write_text(json.dumps(private_rows, indent=2, default=str), encoding="utf-8")
        if reveal and dataset.resolve().is_relative_to((RESULT_DIR / "tuning").resolve()):
            print(json.dumps(private_rows, indent=2, default=str))
        return 1 if summary["counts"][strings["verdict_wrong"]] or summary["counts"][strings["verdict_fault"]] or summary["screenshot_faults"] else 0
    except Exception:
        if reveal:  # public tuning data only: without this a failed set-up leaves no trace on the runner
            traceback.print_exc()
            log = app_root / "server.log"
            if log.exists():
                print(log.read_text(encoding="utf-8", errors="replace")[-int(settings["log_tail_chars"]):])
        raise
    finally:
        if app is not None:
            app.stop()
        if old_local is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old_local
        shutil.rmtree(app_root, ignore_errors=True)


def _by_message(records: list[dict[str, Any]], verdict: str) -> str:
    counted: dict[str, int] = {}
    for record in records:
        if record["verdict"] == verdict:
            key = record.get("message_id") or "-"
            counted[key] = counted.get(key, 0) + 1
    return ", ".join(f"{key}: {number}" for key, number in sorted(counted.items())) or "-"


def aggregate(folder: Path, out: Path, strings: dict[str, str], settings: dict[str, Any]) -> int:
    results = [json.loads(path.read_text(encoding="utf-8")) for path in folder.rglob("result.json")]
    results = [item for item in results if "questions" in item]
    if not results:
        raise SystemExit(strings["no_results_error"])
    all_records = [record for item in results for record in item["questions"]]
    total = _summary(all_records, strings, sum(item.get("build_seconds", 0) for item in results),
                      sum(item.get("clicks", 0) for item in results),
                      sum(item.get("decisions", 0) for item in results), {}, "", "",
                      sum(item.get("screenshot_faults", 0) for item in results),
                      int(settings["seconds_precision_digits"]),
                      sum(item.get("tables_selected", 0) for item in results),
                      sum(item.get("decisions_not_there", 0) for item in results),
                      all(item.get("connection_succeeded", False) for item in results), "aggregate")
    out.mkdir(parents=True, exist_ok=True)
    payload = {"databases": [{"database": item["database"], **{key: item[key] for key in
                ("counts", "links", "after_click", "same_message", "asked_back", "seconds", "build_seconds", "clicks", "decisions", "page_offers",
                 "policy", "recommended_action", "screenshot_faults", "tables_selected",
                 "decisions_not_there", "connection_succeeded", "build_state")}}
                for item in results], "total": total, "privacy": strings["privacy_note"]}
    (out / "result.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    columns = [("Right at once", lambda s: s["counts"][strings["verdict_right"]] - s["after_click"]),
               ("Right after one click", lambda s: s["after_click"]),
               ("Right, not named", lambda s: s["counts"][strings["verdict_right_not_named"]]),
               ("WRONG", lambda s: s["counts"][strings["verdict_wrong"]]),
               ("FAULT", lambda s: s["counts"][strings["verdict_fault"]]),
               ("Refused though answerable", lambda s: s["counts"][strings["verdict_refused_answerable"]]),
               ("Rightly refused", lambda s: s["counts"][strings["verdict_refused_correctly"]]),
               ("Refused, not the true reason", lambda s: s["counts"][strings["verdict_refused_other"]]),
               ("of these: same message as all others", lambda s: s["same_message"]),
               ("Asked back", lambda s: s["asked_back"]), ("Median s", lambda s: s["seconds"]["median"]),
               ("Slowest s", lambda s: s["seconds"]["longest"]), ("Build s", lambda s: s["build_seconds"]),
               ("Build", lambda s: s["build_state"]), ("Clicks", lambda s: s["clicks"]),
               ("Recommended", lambda s: s["recommended_action"]), ("Figures confirmed", lambda s: s["decisions"]), ("Links confirmed", lambda s: s.get("links", 0))]
    lines = [f"# {strings['result_title']}", "",
             "| Database / policy | " + " | ".join(name for name, _ in columns) + " |",
             "| --- |" + " ---: |" * len(columns)]
    for item in results:
        label = f"{item['database']} / {item['policy']}" + (f" / {item['wording']}" if item.get("wording") else "")
        lines.append(f"| {label} | " + " | ".join(str(value(item)) for _, value in columns) + " |")
    total.update(build_state="-", recommended_action="-", decisions=sum(item.get("decisions", 0) for item in results))
    lines.append("| Total | " + " | ".join(str(value(total)) for _, value in columns) + " |")
    originals = {(item["database"], item["policy"]): item for item in results
                 if item.get("wording", "original") == "original"}
    for alternate in results:
        if alternate.get("wording", "original") == "original":
            continue
        original = originals.get((alternate["database"], alternate["policy"]))
        if original:
            lines.extend(["", *_wording_comparison(original, alternate, strings)])
    lines.extend(["", f"## {strings['by_message_title']}", "",
                  f"| Database / policy | {strings['verdict_refused_answerable']} | {strings['verdict_refused_correctly']} | {strings['verdict_refused_other']} |",
                  "| --- | --- | --- | --- |"])
    for item in results:
        lines.append(f"| {item['database']} / {item['policy']} | "
                     f"{_by_message(item['questions'], strings['verdict_refused_answerable'])} | "
                     f"{_by_message(item['questions'], strings['verdict_refused_correctly'])} | "
                     f"{_by_message(item['questions'], strings['verdict_refused_other'])} |")
    lines.extend(["", strings["privacy_note"]])
    (out / "result.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 1 if total["counts"][strings["verdict_wrong"]] or total["counts"][strings["verdict_fault"]] or \
        total["screenshot_faults"] else 0


def _write_setup_failure(dataset: Path, out: Path, policy: str, settings: dict[str, Any],
                         strings: dict[str, str], wording: str = "original") -> None:
    try:
        questions = _read_yaml(dataset / "questions.yaml").get("questions", [])
    except Exception:
        questions = []
    records = [public_record(number, {}, strings["verdict_fault"], 0, "")
               for number, _question in enumerate(questions, start=1)]
    if not records:
        records = [public_record(1, {}, strings["verdict_fault"], 0, "")]
    summary = _summary(records, strings, 0, 0, 0,
                       {"measures": strings["confirmation_not_there"],
                        "links": strings["confirmation_not_there"]},
                       policy, strings["recommended_action_not_selected"], 0,
                       int(settings["seconds_precision_digits"]), 0, 0, False, "fault")
    if wording != "original":
        summary["wording"] = wording
    out.mkdir(parents=True, exist_ok=True)
    _write_database_report(out, dataset.name, summary, records, strings)


def main(argv: list[str] | None = None) -> int:
    settings, strings = _config()
    parser = argparse.ArgumentParser(description=STRINGS["cli_description"])
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--datasets", type=Path, default=Path(settings["dataset_root"]))
    parser.add_argument("--out", type=Path, default=Path(settings["output_root"]))
    parser.add_argument("--policy", choices=(strings["policy_no_confirm"], strings["policy_recommended"],
                                               strings["policy_decisions"]), default=settings["policy"])
    parser.add_argument("--wording", choices=("original", "own", "short"), default="original")
    parser.add_argument("--batch", type=int, default=int(settings["wording_batch_default"]))
    parser.add_argument("--aggregate", type=Path)
    parser.add_argument("--discover-matrix", action="store_true")
    parser.add_argument("--check-questions", action="store_true")
    parser.add_argument("--reveal", action="store_true")
    args = parser.parse_args(argv)
    if args.discover_matrix:
        try:
            datasets = discover(args.datasets)
        except ValueError:
            raise SystemExit(strings["no_datasets_error"]) from None
        if not datasets:
            raise SystemExit(strings["no_datasets_error"])
        print(json.dumps(discover_matrix(datasets, settings, strings)))
        return 0
    if args.check_questions:
        if not args.dataset:
            raise SystemExit(strings["cli_mode_missing"])
        if os.environ.get("GITHUB_ACTIONS") != "true":
            raise RuntimeError(STRINGS["github_download_only"])
        question_data = _read_yaml(args.dataset / "questions.yaml")
        questions = _validate_questions(question_data, settings)
        source = _read_yaml(args.dataset / "source.yaml")
        with tempfile.TemporaryDirectory(prefix="result-keys-", dir=os.environ.get("RUNNER_TEMP") or None) as temporary:
            database = Path(temporary) / "source.sqlite"
            _download_source(source, database, settings)
            statuses = check_questions(database, questions)
        broken = False
        for item in statuses:
            if item["status"] == "SQL error":
                print(f"question {item['question_number']}: SQL error ({item['missing_name']})")
                broken = True
            else:
                print(f"question {item['question_number']}: {item['status']}")
                broken = broken or item["status"] == "empty"
        if broken:
            print(strings["key_broken"])
            return 1
        return 0
    if args.aggregate:
        return aggregate(args.aggregate, args.out, strings, settings)
    if args.dataset:
        try:
            if args.reveal and not args.dataset.resolve().is_relative_to((RESULT_DIR / "tuning").resolve()):
                raise ValueError(strings["reveal_tuning_only"])
            return run_dataset(args.dataset, args.out, args.policy, settings, strings, reveal=args.reveal, wording=args.wording, batch=args.batch)
        except Exception:
            _write_setup_failure(args.dataset, args.out, args.policy, settings, strings, args.wording)
            print(strings["dataset_error"])
            return 1
        raise SystemExit(strings["cli_mode_missing"])


if __name__ == "__main__":
    raise SystemExit(main())
