"""The whole loop in one run, in the really started app, on GitHub, on a public database, without a pack (test tool only).

Two jobs run side by side: `--part loop` (everything without AI) and `--part ai` (choose the model, ask with AI). Every row of
the table is `works`, `fails` or `not there yet` with seconds, admin clicks and a picture. A row without a result is `fails`
(--aggregate), never silently green. A wrong number stops the job and records question, answer and key.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
import traceback
import urllib.parse
from pathlib import Path
from typing import Any

import yaml

import result_test as rt  # also puts scripts/demo and scripts/web on the path

judge = rt.judge
real = rt.real
HERE = Path(__file__).resolve().parent
TEXT = yaml.safe_load((HERE / "loop_strings.yaml").read_text(encoding="utf-8"))
SET = {k: v["default"] for k, v in yaml.safe_load((HERE / "loop_settings.yaml").read_text(encoding="utf-8"))["settings"].items()}
WORKS, FAILS, NOT_THERE = TEXT["works"], TEXT["fails"], TEXT["not_there"]


class NotThere(Exception):
    def __init__(self, note: str, feature: str) -> None:
        super().__init__(note)
        self.feature = feature


class Fails(Exception):
    pass


class Wrong(Exception):
    """A wrong number: the run stops."""


class Loop:
    Fails = Fails
    settings_admin = SET["admin_username"]

    def __init__(self, part: str, out: Path, app_root: Path) -> None:
        self.part, self.out, self.root = part, out, app_root
        self.rows: list[dict[str, Any]] = []
        self.log: list[str] = []
        self.clicks = 0
        self.stopped = ""
        self.done: set[str] = set()
        self.failed_steps: set[str] = set()
        self.picture_faults: list[str] = []
        self.where = json.loads((HERE / "where.json").read_text(encoding="utf-8")) if (HERE / "where.json").is_file() else {}
        self.settings = rt._config()[0]
        self.passwords = {"admin": "Aa1-" + secrets.token_urlsafe(18), "temp": "Bb2-" + secrets.token_urlsafe(18),
                          "plain": "Cc3-" + secrets.token_urlsafe(18)}
        self.page: Any = None
        self.app: Any = None
        self.url = ""
        self.database = app_root / "source.sqlite"
        self.clock = app_root / "clock.txt"
        self.confirmed: dict[str, Any] = {}
        self.hourly = False
        self.asker: Any = None

    # ---- bookkeeping ----------------------------------------------------------------------------------------------------------
    def say(self, line: str) -> None:
        print(real.redact(line).encode("ascii", "replace").decode(), flush=True)  # a runner console is not UTF-8
        self.log.append(line)

    def fault(self, name: str, what: str, where: str = "") -> None:  # sink of real.pictures
        self.picture_faults.append(f"{name}: {what}")

    def exists_on(self, feature: str) -> str:
        names = self.where.get(feature) or []
        return ", ".join(names[:3]) if names else TEXT["no_branch"]

    def step(self, ident: str, work, *, needs: tuple[str, ...] = (), picture: bool = True) -> None:
        """One row. `work` returns the note of a step that works and raises otherwise."""
        began, clicks = time.monotonic(), self.clicks
        row = {"id": ident, "title": TEXT["rows"][ident], "status": FAILS, "note": "", "exists_on": "", "seconds": 0.0,
               "clicks": 0, "picture": ""}
        blocked = [n for n in needs if n in self.failed_steps]
        try:
            if self.stopped:
                row["note"] = "not run: stopped after a wrong number in step " + self.stopped
            elif blocked:
                row["note"] = "not run: blocked by step " + ", ".join(blocked)
                self.failed_steps.add(ident)
            else:
                row["note"] = work() or ""
                row["status"] = WORKS
        except NotThere as exc:
            row.update(status=NOT_THERE, note=str(exc), exists_on=self.exists_on(exc.feature))
        except Wrong as exc:
            row["note"] = "WRONG NUMBER. " + str(exc)
            self.stopped = ident
        except Fails as exc:
            row["note"] = str(exc)
        except Exception as exc:  # noqa: BLE001 - a row, not the end of the run
            traceback.print_exc()
            row["note"] = f"{type(exc).__name__}: {str(exc).splitlines()[0][:300] if str(exc) else ''}"
        row["seconds"] = round(time.monotonic() - began, 1)
        row["clicks"] = self.clicks - clicks
        if picture and self.page is not None and not (self.stopped and self.stopped != ident) and not blocked:
            name = f"{self.part}-step-{ident}"
            real.pictures(self, self.page, name)
            if (self.out / f"{name}-1100.png").exists():
                row["picture"] = f"{name}-1100.png"
        self.rows.append(row)
        self.say(f"STEP {ident} {row['status']} {row['seconds']} s, {row['clicks']} clicks | {row['title']} | {row['note']}"
                 + (f" | exists on: {row['exists_on']}" if row["exists_on"] else ""))
        self.write()

    def write(self) -> None:
        body = {"part": self.part, "rows": self.rows, "picture_faults": self.picture_faults, "log": self.log}
        (self.out / f"part-{self.part}.json").write_text(real.redact(json.dumps(body, indent=2, default=str)), encoding="utf-8")

    def save_model_log(self) -> None:
        """The model server's own log, when this version has a model."""
        try:
            from autorag import app_main
            from autorag.engine.config import ConfigService

            svc = ConfigService()
            log = app_main.app_root(svc) / str(svc.engine_setting("app_model", "log_file_name"))
            if log.is_file():
                (self.out / f"model-{self.part}.log").write_text(
                    real.redact(log.read_text(encoding="utf-8", errors="replace")[-200000:]), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 - a log, not a step
            self.say(f"NOTE no model log: {type(exc).__name__}")

    # ---- the admin's browser: every click counts --------------------------------------------------------------------------------
    def has(self, selector: str) -> bool:
        return self.page.locator(selector).count() > 0

    def click(self, selector: str, *, navigate: bool = True) -> None:
        self.clicks += 1
        target = self.page.locator(selector).first
        if navigate:
            with self.page.expect_navigation(timeout=int(SET["model_wait_seconds"]) * 1000):
                target.click(timeout=int(SET["model_wait_seconds"]) * 1000)
            self.page.wait_for_load_state("load")
        else:
            target.click()

    def unfold(self, locator: Any) -> None:
        """Open the closed folds around a control, as a person does: one click each."""
        self.clicks += locator.evaluate("el => { let n = 0; for (let p = el.parentElement; p; p = p.parentElement) "
                                        "if (p.tagName === 'DETAILS' && !p.open) { p.open = true; n++ } return n }")

    def go(self, path: str) -> int:
        """To an admin page by its links, as a person does; by the address only when no page links to it."""
        link = f"a[href='{path}']"
        if not self.has(link) and not self.has("a[href='/admin']") and self.has("a[href='/chat']"):
            self.click("a[href='/chat']")  # admin pages link to Chat only; from there to Administration
        if not self.has(link) and self.has("a[href='/admin']"):
            self.click("a[href='/admin']")
        if self.has(link):
            self.click(link)
            return 200
        self.clicks += 1
        response = self.page.goto(self.url + path)
        if response is not None and response.status < 400:
            self.say(f"NOTE no link to {path} found on the pages; opened by its address")
        return response.status if response is not None else 0

    def body(self) -> str:
        return self.page.inner_text("body")

    # ---- the person who asks ----------------------------------------------------------------------------------------------------
    def person(self, username: str, password: str, new_password: str = "") -> Any:
        client = rt.HttpPerson(self.url, self.settings)
        page = client.get("/login")
        form = rt._find_form(rt.parse(page), "/login")
        if form is None:
            raise Fails("no sign-in form")
        page = client.submit(page, form, {"username": username, "password": password})
        change = rt._find_form(rt.parse(page), "/password-change")
        if change is not None and new_password:
            client.submit(page, change, {"current_password": password, "password": new_password, "confirm": new_password})
        if "/login" in client.last_url and "notice" in client.last_url:
            return self.person(username, new_password)
        return client

    def question(self, number: int) -> dict[str, Any]:
        item = dict(self.questions[number - 1])
        item["kind"] = str(item.get("kind", "")).replace(" ", "_")
        if isinstance(item.get("answerable"), bool):
            item["answerable"] = "yes" if item["answerable"] else "no"
        return item

    def key(self, number: int) -> list[tuple[Any, ...]]:
        return rt._question_rows(self.database, self.question(number))[0]

    def keys(self) -> dict[int, list[tuple[Any, ...]]]:
        return {n: self.key(n) for n in SET["questions"]}

    def ask(self, client: Any, number: int) -> dict[str, Any]:
        item = self.question(number)
        reply, asked_back, answer, seconds, message_id = rt._chat(client, item, self.settings, {})
        latest = urllib.parse.urlsplit(client.last_url)
        page = client.get(latest.path + ("?" + latest.query if latest.query else ""))
        last = page.rsplit("<article", 1)[-1]
        how = "with AI" if TEXT["ai_line"] in last else "without AI" if TEXT["no_ai_line"] in last else "no AI line"
        return {"number": number, "question": item["question"], "reply": reply, "answer": answer, "seconds": seconds,
                "message_id": message_id, "asked_back": asked_back, "how": how, "html": page}

    def verdict(self, got: dict[str, Any], rows: list[tuple[Any, ...]]) -> str:
        return rt.grade(self.question(got["number"]), got["reply"], rows)["verdict"]

    def is_right(self, verdict: str) -> bool:
        return verdict in (rt.STRINGS["verdict_right"], rt.STRINGS["verdict_right_not_named"])

    def stop_on_wrong(self, got: dict[str, Any], verdict: str, key: list[tuple[Any, ...]]) -> None:
        if verdict == rt.STRINGS["verdict_wrong"]:
            raise Wrong(f"question: {got['question']} | answer: {got['answer'][:300]} | key: {str(key)[:300]} | "
                        f"own SQL: {self.question(got['number'])['sql']}")

    def five(self, label: str, keys: dict[int, list[tuple[Any, ...]]], client: Any) -> tuple[int, str, list[dict[str, Any]]]:
        right, parts, replies = 0, [], []
        for number in SET["questions"]:
            got = self.ask(client, number)
            verdict = self.verdict(got, keys[number])
            self.say(f"ANSWER {label} Q{number} {verdict} {got['seconds']} s {got['how']} | {got['question']} | "
                     f"{got['answer'][:250]!r} | id={got['message_id']} | key={str(keys[number])[:200]}")
            self.picture_of(client, f"{self.part}-{label}-q{number}")
            self.stop_on_wrong(got, verdict, keys[number])
            right += self.is_right(verdict)
            parts.append(f"Q{number} {verdict} {got['seconds']} s")
            replies.append(got)
        return right, "; ".join(parts), replies

    def picture_of(self, client: Any, name: str) -> None:
        latest = urllib.parse.urlsplit(client.last_url)
        self.pictures_wanted.append((client, latest.path + ("?" + latest.query if latest.query else ""), name))

    def take_question_pictures(self) -> None:
        """One browser for all, inside the running one (the sync browser library allows only one per thread)."""
        context = self.browser.new_context()
        for client, path, name in self.pictures_wanted:
            try:
                context.clear_cookies()
                context.add_cookies([{"name": c.name, "value": c.value, "domain": "127.0.0.1", "path": c.path or "/"}
                                     for c in client.cookies if c.domain.lstrip(".") == "127.0.0.1"])
                page = context.new_page()
                page.goto(self.url + path, wait_until="domcontentloaded")
                page.screenshot(path=str(self.out / f"{name}.png"), full_page=True)
                page.close()
            except Exception as exc:  # noqa: BLE001
                self.fault(name, f"no picture: {type(exc).__name__}")
        context.close()
        self.pictures_wanted.clear()

    # ---- steps ------------------------------------------------------------------------------------------------------------------
    def first_admin(self) -> str:
        from autorag import app_main
        from autorag.engine.config import ConfigService

        token_path = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
        self.page.goto(self.url + "/first-run")
        self.page.fill("input[name=setup_code]", json.loads(token_path.read_text(encoding="utf-8"))["token"])
        self.page.fill("input[name=username]", SET["admin_username"])
        self.page.fill("input[name=password]", self.passwords["admin"])
        self.page.fill("input[name=confirm]", self.passwords["admin"])
        self.click("button[type=submit]")
        self.page.fill("#username", SET["admin_username"])
        self.page.fill("#password", self.passwords["admin"])
        self.click("button[type=submit]")
        if "/login" in self.page.url:
            raise Fails("the new admin cannot sign in")
        return "admin created and signed in"

    def choose_model(self) -> str:
        from autorag import app_main
        from autorag.engine.config import ConfigService

        status = self.go("/admin/model")
        if status >= 400 or not self.has("form[action='/admin/model/test']"):
            raise NotThere(f"no AI model page (/admin/model answers {status})", "model_page")
        if not hasattr(real, "stage_model"):
            raise Fails("the page exists, but this version's real_start.py cannot stage the pinned model")
        svc = ConfigService()
        name = real.stage_model(self.root, app_main.app_root(svc) / str(svc.engine_setting("app_model", "model_folder")))
        self.page.reload()
        self.clicks += 1
        self.page.select_option("select[name=model_file]", name)
        began = time.monotonic()
        self.click("form[action='/admin/model/test'] button")
        ready = real.text("UI-ADMIN-MODEL-STATUS").format(state=real.text("UI-ADMIN-MODEL-STATE-READY"))
        while ready not in self.body() and time.monotonic() - began < float(SET["model_wait_seconds"]):
            time.sleep(2)
            self.page.reload()
        if ready not in self.body():
            raise Fails("the model test did not end Ready: " + self.body()[:300].replace("\n", " "))
        return f"real small model {name}, tested Ready after {time.monotonic() - began:.0f} s"

    def connect(self) -> str:
        self.go("/admin/sources")
        if self.has("a[href*='add=1']"):
            self.click("a[href*='add=1']")
        if not self.has("a[href*='kind=sqlite']"):
            raise Fails("no SQLite choice on the connection page")
        self.click("a[href*='kind=sqlite']")
        self.page.fill("#sqlite-name", "public_db")
        self.page.fill("#sqlite-database", str(self.database))
        self.click("#sqlite-source-form button[type=submit]")
        if real.text("UI-SOURCE-TEST-OK") not in self.body():
            raise Fails("the connection test did not pass: " + self.body()[:300].replace("\n", " "))
        return "SQLite database connected and tested (SQL Server not part of this run)"

    def choose_tables(self) -> str:
        with contextlib.closing(sqlite3.connect(self.database)) as conn:
            total = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchone()[0]
        seen, chosen, number = set(), 0, 0
        if self.has("a[href*='select=all']"):
            self.click("a[href*='select=all']")
        else:
            self.clicks += 1
            self.page.goto(self.url + "/admin/sources?select=all")
        while True:
            seen.add(number)
            chosen += self.page.locator("form[action='/admin/sources/choice'] input[name^='visible:']").count()
            later = [int(m.group(1)) for href in (self.page.locator("a[href*='page=']").evaluate_all(
                "els => els.map(e => e.getAttribute('href'))")) if (m := re.search(r"[?&]page=(\d+)", href or ""))]
            later = sorted(p for p in later if p not in seen and p > number)
            self.click("form[action='/admin/sources/choice'] button")
            if not later:
                break
            number = later[0]
            self.clicks += 1
            self.page.goto(f"{self.url}/admin/sources?select=all&page={number}")
        if chosen != total:
            raise Fails(f"{chosen} of {total} tables offered and saved")
        return f"{chosen} of {total} tables chosen"

    def build(self) -> str:
        if not self.has("form[action='/admin/sources/build']"):
            self.go("/admin/sources")
        self.click("form[action='/admin/sources/build'] button")
        end, state = time.monotonic() + float(SET["build_wait_seconds"]), ""
        began = time.monotonic()
        while time.monotonic() < end:
            state = str(real.build_state().get("state") or "")
            if state and state != "running":
                break
            time.sleep(1)
        self.page.reload()
        if state != "ready":
            raise Fails(f"Build ended '{state}': {json.dumps(real.build_state(), default=str)[:300]}")
        return f"ready in {time.monotonic() - began:.0f} s"

    def confirmed_state(self) -> dict[str, Any]:
        self.page.goto(self.url + "/admin/data")
        cards = self.page.locator("form[action='/admin/data/column']").evaluate_all(
            "els => els.map(f => [f.querySelector('[name=subject]').value, f.querySelector('[name=choice]').value,"
            " f.querySelector('[name=words]').value, f.parentElement.innerText.split('\\n').filter(l => l.startsWith('Confirmed')).join()])")
        links = self.page.locator("li[data-state]").evaluate_all(
            "els => els.map(e => [e.querySelector('p').textContent, e.dataset.state])")
        return {"columns": {c[0]: c[1:] for c in cards if c[3]},
                "links": {l[0]: l[1] for l in links if l[1] in ("confirmed", "unconfirmed", "rejected")}}

    def confirm(self) -> str:
        status = self.go("/admin/data")
        if status >= 400:
            raise NotThere("no confirm page", "columns_page")
        notes, missing, broken = [], [], []
        recommended = "form[action='/admin/data/recommended'] button"
        columns = self.has("form[action='/admin/data/column']")
        links = self.has("#links")
        if self.has("form[action='/admin/data/confirm']"):
            self.click("form[action='/admin/data/confirm'] button")
            notes.append("source review confirmed")
        if self.has(recommended):
            self.click(recommended)
            notes.append("one click 'recommended choices'")
        if columns:
            forms = self.page.locator("form[action='/admin/data/column']")
            target = next((i for i in range(forms.count()) if re.search(
                SET["words_subject_pattern"], forms.nth(i).locator("[name=subject]").get_attribute("value"), re.I)), None)
            if target is None:
                broken.append("words: the figure to name is not offered")
            elif not forms.nth(target).locator("[name=words]").count():
                missing.append(("words", "words_field"))
            else:
                box = forms.nth(target).locator("[name=words]")
                self.unfold(box)
                old = box.input_value()
                box.fill((old + ", " if old else "") + SET["other_word"])
                self.clicks += 1
                with self.page.expect_navigation():
                    forms.nth(target).locator("button[type=submit]").click()
                self.page.wait_for_load_state("load")
                notes.append(f"other word '{SET['other_word']}' saved")
        else:
            missing += [("figures", "columns_page"), ("words", "words_field")]
        if not links:
            missing.append(("links", "links_page"))
        self.confirmed = self.confirmed_state()
        notes.append(f"confirmed: {len(self.confirmed['columns'])} columns, {len(self.confirmed['links'])} links in use")
        waiting = self.page.locator("li[data-state=waiting]").count()
        if waiting:
            notes.append(f"{waiting} links wait undecided (to decide, value overlap only, or unusable)")
        if columns and not self.confirmed["columns"]:
            broken.append("figures: nothing is shown as confirmed")
        if columns and self.confirmed["columns"] and not any(
                SET["other_word"] in c[1] for c in self.confirmed["columns"].values()) and not any(m[0] == "words" for m in missing):
            broken.append("words: the other word is not kept on the page")
        if links and not self.confirmed["links"]:
            broken.append("links: no link is in use")
        if broken:
            raise Fails("; ".join(broken + notes))
        if missing:
            exc = NotThere("; ".join([f"{what}: no control on the page" for what, _ in missing] + notes), missing[0][1])
            raise exc
        return "; ".join(notes)

    def rights(self, role: str = "", skip: tuple[str, ...] = ()) -> int:
        """Tick the table boxes and save, per role. With `role` only that role, without the whole-source box and `skip`."""
        self.go("/admin/users")
        roles = self.page.locator("form[action='/admin/rights'] input[name=role]").evaluate_all("els => els.map(e => e.value)")
        saved = 0
        for name in roles:
            if name != (role or SET["admin_role"]):
                continue
            form = self.page.locator(f"form[action='/admin/rights']:has(input[name=role][value='{name}'])").first
            self.unfold(form)
            boxes = form.locator("input[type=checkbox][name^='r:']")
            for i in range(boxes.count()):
                box = boxes.nth(i)
                resource = box.get_attribute("name")[2:]
                table = resource.split("/", 1)[1] if "/" in resource else ""
                if skip and (not table or table.split(".")[-1].casefold() in [s.casefold() for s in skip]):
                    continue
                if not box.is_checked():
                    box.check()
                    self.clicks += 1
            self.clicks += 1
            with self.page.expect_navigation():
                form.locator("button[type=submit]").click()
            self.page.wait_for_load_state("load")
            saved += 1
        return saved

    def rights_step(self) -> str:
        saved = self.rights()
        if not saved:
            raise Fails("no rights form for the admin's role on the users page")
        return "all tables ticked and saved for the role of the person who asks (the admin)"

    def set_update(self) -> str:
        status = self.go("/admin/update")
        if status >= 400 or not self.has("form[action='/admin/update/schedule']"):
            raise NotThere("no update schedule on the update page", "hourly_schedule")
        pattern = re.compile(SET["hourly_control_pattern"], re.I)
        form = "form[action='/admin/update/schedule']"
        chosen = ""
        selects = self.page.locator(f"{form} select")
        for i in range(selects.count()):
            options = selects.nth(i).locator("option")
            for j in range(options.count()):
                label = options.nth(j).text_content() or ""
                if re.search("hour", label + " " + (options.nth(j).get_attribute("value") or ""), re.I):
                    selects.nth(i).select_option(index=j)
                    self.clicks += 1
                    chosen = label.strip()
                    break
            if chosen:
                break
        if not chosen:
            radios = self.page.locator(f"{form} input[type=radio]")
            for i in range(radios.count()):
                value = radios.nth(i).get_attribute("value") or ""
                if re.search("hour", value, re.I):
                    radios.nth(i).check()
                    self.clicks += 1
                    chosen = value
                    break
        numbers = self.page.locator(f"{form} input:not([type=hidden]):not([type=radio]):not([type=checkbox])")
        for i in range(numbers.count()):
            name = numbers.nth(i).get_attribute("name") or ""
            if name != "daily_time" and pattern.search(name):
                numbers.nth(i).fill(str(SET["hourly_value"]))
                chosen = chosen or name
        if chosen:
            self.click(f"{form} button:not([name=reset])")
            self.hourly = True
            return f"schedule saved: {chosen}, {SET['hourly_value']} hour(s)"
        if not self.has("#daily-time"):
            raise NotThere("no control for every hour and no daily time", "hourly_schedule")
        due = (dt.datetime.now() + dt.timedelta(hours=int(SET["daily_lead_hours"]))).replace(second=0, microsecond=0)
        self.page.fill("#daily-time", due.strftime("%H:%M"))
        self.click(f"{form} button:not([name=reset])")
        self.due = due
        raise NotThere(f"only one daily time can be set, no every-hour choice; daily time set to {due:%H:%M} so that step 10 "
                       "can still see a run by the schedule", "hourly_schedule")

    def change_data(self) -> str:
        self.before_keys = self.keys()
        with contextlib.closing(sqlite3.connect(self.database)) as conn, conn:
            for statement in SET["change_sql"]:
                conn.execute(statement)
        self.after_keys = self.keys()
        same = [n for n in SET["questions"] if self.before_keys[n] == self.after_keys[n]]
        if same:
            raise Fails(f"the change does not alter the key of question(s) {same}")
        return f"{len(SET['change_sql'])} new rows; own SQL key of all {len(SET['questions'])} questions changed"

    def update_rows(self) -> list[list[str]]:
        self.page.goto(self.url + "/admin/update")
        return self.page.locator("#update-panel tbody tr").evaluate_all(
            "els => els.map(r => Array.from(r.cells).map(c => c.textContent.trim()))")

    def scheduled_run(self) -> list[str]:
        """Only the clock of the test start moves; nobody presses anything."""
        not_scheduled = {real.text("UI-ADMIN-UPDATE-TRIGGER-" + k) for k in ("MANUAL", "START", "RETRY")}
        before = len(self.update_rows())

        def new_run(wait: float) -> list[str]:
            end = time.monotonic() + wait
            while time.monotonic() < end:
                rows = self.update_rows()
                for row in rows[:max(0, len(rows) - before)]:
                    if len(row) > 2 and row[2] not in not_scheduled:
                        return row
                time.sleep(3)
            return []

        if "LOOP-CLOCK settable" not in (self.root / "server.log").read_text(encoding="utf-8", errors="replace"):
            raise Fails("this version gives the test start no clock setting (UpdateSupervisor has no clock argument)")
        if self.hourly:
            for jump in range(1, int(SET["clock_jumps"]) + 1):
                self.clock.write_text(str(jump * int(SET["clock_jump_seconds"])), encoding="utf-8")
                row = new_run(float(SET["hourly_jump_wait_seconds"]))
                if row:
                    return row
            return []
        if self.due is None:
            raise Fails("no schedule could be set in step 7")
        ahead = (self.due - dt.datetime.now()).total_seconds() - float(SET["clock_lead_seconds"])
        self.clock.write_text(str(max(0.0, ahead)), encoding="utf-8")
        return new_run(float(SET["scheduled_run_wait_seconds"]))

    def before_after(self) -> str:
        notes = []
        states = []
        for number in SET["questions"]:
            got = self.ask(self.asker, number)
            new, old = self.verdict(got, self.after_keys[number]), self.verdict(got, self.before_keys[number])
            state = "new number" if self.is_right(new) else "old number" if self.is_right(old) else new
            self.say(f"ANSWER before-update Q{number} {state} {got['seconds']} s | {got['answer'][:250]!r} | old key="
                     f"{str(self.before_keys[number])[:150]} | new key={str(self.after_keys[number])[:150]}")
            if not self.is_right(new) and not self.is_right(old):
                self.stop_on_wrong(got, old, self.before_keys[number])
            states.append(f"Q{number} {state}")
        notes.append("before the update: " + ", ".join(states))
        began = time.monotonic()
        row = self.scheduled_run()
        if not row:
            raise Fails("no run by the schedule appeared; " + notes[0])
        if row[0] != real.text("UI-ADMIN-UPDATE-OK"):
            raise Fails("the scheduled run did not succeed: " + " | ".join(row)[:300])
        notes.append(f"run by the schedule ({row[2]}) after {time.monotonic() - began:.0f} s")
        after, right = [], 0
        for number in SET["questions"]:
            got = self.ask(self.asker, number)
            verdict = self.verdict(got, self.after_keys[number])
            self.say(f"ANSWER after-update Q{number} {verdict} {got['seconds']} s | {got['answer'][:250]!r} | new key="
                     f"{str(self.after_keys[number])[:200]}")
            self.picture_of(self.asker, f"{self.part}-after-update-q{number}")
            if not self.is_right(verdict) and self.is_right(self.verdict(got, self.before_keys[number])):
                raise Wrong(f"old number after the update. question: {got['question']} | answer: {got['answer'][:300]} | key: "
                            f"{str(self.after_keys[number])[:300]}")
            self.stop_on_wrong(got, verdict, self.after_keys[number])
            right += self.is_right(verdict)
            after.append(f"Q{number} {verdict}")
        notes.append("after: " + ", ".join(after))
        now = self.confirmed_state()
        lost = [k for kind in ("columns", "links") for k, v in self.confirmed.get(kind, {}).items() if now[kind].get(k) != v]
        notes.append(f"confirmed choices lost or changed: {lost[:5]}" if lost else
                     f"confirmed choices kept ({len(now['columns'])} columns, {len(now['links'])} links)")
        if lost or right != len(SET["questions"]) or not self.confirmed.get("columns"):
            raise Fails("; ".join(notes))
        return "; ".join(notes)

    def make_plain_user(self) -> None:
        if getattr(self, "plain", None) is not None:
            return
        self.go("/admin/users")
        role_form = "form[action='/admin/roles/create']"
        self.page.fill(role_form + " input[name=role]", SET["plain_role"])
        self.click(role_form + " button[type=submit]")
        user_form = "form[action='/admin/users/create']"
        self.page.fill(user_form + " input[name=username]", SET["plain_username"])
        self.page.select_option(user_form + " select[name=role]", SET["plain_role"])
        self.page.fill(user_form + " input[name=temporary_password]", self.passwords["temp"])
        self.click(user_form + " button[type=submit]")
        if not self.rights(SET["plain_role"], tuple(SET["forbidden_tables"])):
            raise Fails("the new role has no rights form")
        self.plain = self.person(SET["plain_username"], self.passwords["temp"], self.passwords["plain"])

    def refused(self) -> str:
        self.make_plain_user()
        number = int(SET["refused_question"])
        control = ""
        if self.asker is not None:
            admin_got = self.ask(self.asker, number)
            if not self.is_right(self.verdict(admin_got, self.key(number))):
                control = ("the admin, with all rights, does not get this answer either, so the refusal proves nothing about "
                           "rights. ")
        got = self.ask(self.plain, number)
        self.picture_of(self.plain, f"{self.part}-no-right")
        keys = [self.key(number)] + ([self.before_keys[number]] if hasattr(self, "before_keys") else [])
        question = got["question"]
        shown = " ".join(str(got["reply"].get(k, "")) for k in ("text", "card", "visible", "saved", "reloaded"))
        parsed = rt.parse(got["html"])
        visible = " ".join(parsed.text_parts + parsed.answer_parts + parsed.card_parts + parsed.error_parts).replace(question, " ")
        leaked = [name for name in SET["forbidden_names"] if name.casefold() in (shown + " " + visible).casefold()]
        for key in keys:
            value = key[0][0]
            if any(judge.same(n[0], n[1], value, "plain") for n in judge.numbers((shown + " " + visible).replace(question, " "))):
                leaked.append(f"the value {value}")
        self.say(f"NO-RIGHT {question!r} -> kind={got['reply'].get('kind')} id={got['message_id']} | {got['answer'][:300]!r}")
        if leaked:
            raise Wrong(f"forbidden content shown to a user without the right: {leaked}. question: {question} | answer: "
                        f"{got['answer'][:300]} | key: none may be shown")
        if not got["reply"].get("refused") and got["reply"].get("kind") == "result":
            raise Fails("answered although the role has no right: " + got["answer"][:200])
        reason = (got["answer"] + " " + str(got["reply"].get("card", ""))).casefold()
        if not any(term in reason for term in TEXT["acl_terms"]):
            raise Fails(control + f"refused, but not with the true reason (no right): {got['answer'][:250]!r} "
                        f"id={got['message_id']}")
        allowed = int(SET["allowed_question"])
        other = self.ask(self.plain, allowed)
        verdict = self.verdict(other, self.key(allowed))
        self.stop_on_wrong(other, verdict, self.key(allowed))
        if control:
            raise Fails(control + f"the other user got: {got['answer'][:120]!r} ({got['message_id']})")
        return (f"refused: {got['answer'][:120]!r} ({got['message_id']}), no forbidden name or value; the same user's allowed "
                f"question: {verdict}")

    def restart(self) -> str:
        self.app.close(float(SET["stop_wait_seconds"]))
        seconds = self.app.start(float(self.settings["startup_timeout_seconds"]))
        self.asker = self.person(SET["admin_username"], self.passwords["admin"])
        self.page.goto(self.url + "/login")
        if self.has("#username"):
            self.page.fill("#username", SET["admin_username"])
            self.page.fill("#password", self.passwords["admin"])
            self.click("button[type=submit]")
        keys = self.after_keys if hasattr(self, "after_keys") else self.keys()
        right, detail, _ = self.five("after-restart", keys, self.asker)
        if right != len(SET["questions"]):
            raise Fails(f"started again in {seconds} s; {right} of {len(SET['questions'])} right: {detail}")
        return f"started again in {seconds} s; {right} of {len(SET['questions'])} right: {detail}"

    def ask_off(self) -> str:
        self.asker = self.person(SET["admin_username"], self.passwords["admin"])
        right, detail, _ = self.five("ai-off", self.keys(), self.asker)
        note = f"{right} of {len(SET['questions'])} right: {detail}"
        if right != len(SET["questions"]):
            raise Fails(note)
        return note

    def switch_file(self) -> Path:
        from autorag import app_main
        from autorag.engine import ai_path
        from autorag.engine.config import ConfigService

        svc = ConfigService()
        return Path(str(app_main.settings_path(None, svc)) + str(ai_path.setting(svc, "options_file_suffix")))

    def ask_on(self) -> str:
        if "2" in self.failed_steps or "2" in {r["id"] for r in self.rows if r["status"] != WORKS}:
            row = next(r for r in self.rows if r["id"] == "2")
            if row["status"] == NOT_THERE:
                raise NotThere("AI cannot be switched on: " + row["note"], "model_page")
            raise Fails("not run: blocked by step 2")
        try:
            switch = self.switch_file()
        except (ImportError, AttributeError):
            raise NotThere("this version has no AI answering", "ai_answers") from None
        self.asker = self.person(SET["admin_username"], self.passwords["admin"])
        keys = self.keys()
        _, off_detail, off = self.five("compare-off", keys, self.asker)
        how = "the admin switches AI answering in the settings file (no switch found on the AI model page)"
        switch.write_text(yaml.safe_dump({"ai.answers_questions": True}), encoding="utf-8")
        right, led, parts, asked = 0, 0, [], 0
        end = time.monotonic() + float(SET["ai_budget_seconds"])
        for before in off:
            number = before["number"]
            if time.monotonic() > end:
                parts.append(f"Q{number} NOT ASKED (job time used up)")
                continue
            waited = time.monotonic()
            usual = self.asker.settings
            self.asker.settings = dict(usual, http_post_timeout_seconds=SET["ai_question_seconds"])
            try:
                got = self.ask(self.asker, number)
            except (TimeoutError, OSError) as exc:  # listed, and the next question is still asked
                line = f"Q{number} NO ANSWER after {time.monotonic() - waited:.0f} s ({type(exc).__name__})"
                self.say(f"ANSWER ai-on {line} | {self.question(number)['question']}")
                parts.append(line)
                asked += 1
                continue
            finally:
                self.asker.settings = usual
            asked += 1
            verdict = self.verdict(got, keys[number])
            self.picture_of(self.asker, f"{self.part}-ai-on-q{number}")
            self.say(f"ANSWER ai-on Q{number} {verdict} {got['seconds']} s answered {got['how']} | {got['answer'][:250]!r}")
            self.stop_on_wrong(got, verdict, keys[number])
            right += self.is_right(verdict)
            led += got["how"] == "with AI"
            parts.append(f"Q{number} {verdict} {got['seconds']} s {got['how']}")
        note = (f"AI on: {right} of {len(SET['questions'])} right, {led} answered with AI; {'; '.join(parts)} | AI off in the same "
                f"app: {off_detail} | {how}")
        if right != len(SET["questions"]) or not led:
            raise Fails(note)
        return note

    def refused_with_ai(self) -> str:
        row = next(r for r in self.rows if r["id"] == "8b")
        if row["status"] == NOT_THERE:
            raise NotThere("AI cannot be switched on: see step 8b", "model_page")
        if not self.switch_file().exists():
            raise Fails("not run: AI was not switched on in step 8b")
        return self.refused()

    # ---- the run -----------------------------------------------------------------------------------------------------------------
    def run(self) -> None:
        keyless = self.part.startswith("nokeys")
        if keyless:
            import nokeys

            nokeys.prepare(self, self.part)
        else:
            self.questions = rt._read_yaml(rt.ROOT / SET["dataset"] / "questions.yaml")["questions"]
            rt._download_source(rt._read_yaml(rt.ROOT / SET["dataset"] / "source.yaml"), self.database, self.settings)
        loaded = real.write_settings({"sources": {"sql_connections": []}})
        self.url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
        self.pictures_wanted: list[tuple[Any, str, str]] = []
        self.due, self.plain = None, None
        self.app = real.App(self.root / "server.log", self.url, ("scripts/result/loop_start.py", str(self.clock)))
        self.app.start(float(self.settings["startup_timeout_seconds"]))
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            self.browser = pw.chromium.launch()
            self.page = self.browser.new_context().new_page()
            self.page.set_default_timeout(int(SET["page_wait_seconds"]) * 1000)
            if keyless:
                nokeys.run(self, self.part)
                self.browser.close()
                return
            setup = [("1", self.first_admin, ()), ("3", self.connect, ("1",)), ("4", self.choose_tables, ("3",)),
                     ("5", self.build, ("4",)), ("6", self.confirm, ("5",)), ("6r", self.rights_step, ("5",))]
            if self.part == "ai":
                setup.insert(1, ("2", self.choose_model, ("1",)))
            for ident, work, needs in setup:
                self.step(ident, work, needs=needs)
                if self.rows[-1]["status"] == FAILS:
                    self.failed_steps.add(ident)
            if self.part == "loop":
                rest = [("7", self.set_update, ("5",)), ("8a", self.ask_off, ("5", "6r")), ("9", self.change_data, ("1",)),
                        ("10", self.before_after, ("5", "6r", "9")), ("11", self.refused, ("5",)),
                        ("12", self.restart, ("5", "6r"))]
            else:
                rest = [("8b", self.ask_on, ("5", "6r")), ("11b", self.refused_with_ai, ("5",))]
            for ident, work, needs in rest:
                self.step(ident, work, needs=needs, picture=ident not in ("8a", "8b", "9"))
                if self.rows[-1]["status"] == FAILS:
                    self.failed_steps.add(ident)
                self.take_question_pictures()
            self.browser.close()


def run_part(part: str, out: Path) -> int:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError(rt.STRINGS["github_download_only"])
    out.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="loop-proof-", dir=os.environ.get("RUNNER_TEMP") or None)).resolve()
    old = os.environ.get("LOCALAPPDATA")
    if old:
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(old) / "ms-playwright"))
    os.environ["LOCALAPPDATA"] = str(root / "localappdata")
    os.environ["PYTHONUTF8"] = "1"
    loop = Loop(part, out, root)
    try:
        loop.run()
    finally:
        if loop.app is not None:
            loop.app.stop()
        log = root / "server.log"
        if log.exists():
            (out / f"server-{part}.log").write_text(real.redact(log.read_text(encoding="utf-8", errors="replace")[-200000:]),
                                                     encoding="utf-8")
        loop.save_model_log()
        loop.write()
        if old is not None:
            os.environ["LOCALAPPDATA"] = old
        shutil.rmtree(root, ignore_errors=True)
    return 0 if all(r["status"] == WORKS for r in loop.rows) else 1


def aggregate(source: Path, out: Path, version: str) -> int:
    """One table. A row no job reported is `fails`."""
    found, faults = {}, []
    for path in source.rglob("part-*.json"):
        body = json.loads(path.read_text(encoding="utf-8"))
        faults += body.get("picture_faults", [])
        for row in body["rows"]:
            if row["id"] in TEXT["parts"][body["part"]]:
                found[row["id"]] = row
    rows = [found.get(i) or {"id": i, "title": title, "status": FAILS, "note": "no result from its job", "exists_on": "",
                             "seconds": "-", "clicks": "-", "picture": ""} for i, title in TEXT["rows"].items()]
    clicks = {i: found[i]["clicks"] for i in ("2", "3", "4", "5", "6", "6r") if i in found}
    setup = sum(clicks.values())
    lines = [f"# {TEXT['title']}", "", f"Version: {version}", "",
             "| Step | What | Result | Seconds | Admin clicks | Picture | Exists on | Note |",
             "| --- | --- | --- | ---: | ---: | --- | --- | --- |"]
    for row in rows:
        note = str(row["note"]).replace("|", "/").replace("\n", " ")
        lines.append(f"| {row['id']} | {row['title']} | {row['status']} | {row['seconds']} | {row['clicks']} | {row['picture']} | "
                     f"{row['exists_on']} | {note} |")
    missing = [i for i in ("2", "3", "4", "5", "6") if i not in found or found[i]["status"] != WORKS]
    lines += ["", f"Admin clicks of the setup (bar {SET['click_bar']}): steps 2 to 6 = {setup - clicks.get('6r', 0)}, with the "
              f"rights step = {setup}." + (f" NOT comparable with the bar: step(s) {', '.join(missing)} did not work." if missing else ""),
              "", f"Rows: {sum(r['status'] == WORKS for r in rows)} work, {sum(r['status'] == FAILS for r in rows)} fail, "
              f"{sum(r['status'] == NOT_THERE for r in rows)} not there yet. Picture faults: {len(faults)}."]
    out.mkdir(parents=True, exist_ok=True)
    (out / "table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "table.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print("\n".join(lines))
    return 0 if all(r["status"] == WORKS for r in rows) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=TEXT["title"])
    parser.add_argument("--part", choices=sorted(TEXT["parts"]))
    parser.add_argument("--aggregate", type=Path)
    parser.add_argument("--version", default="")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.aggregate:
        return aggregate(args.aggregate, args.out, args.version)
    return run_part(args.part, args.out.resolve())


if __name__ == "__main__":
    sys.exit(main())
