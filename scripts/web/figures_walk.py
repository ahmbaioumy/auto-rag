"""The list "Your business figures" on the started app (GitHub Windows runner only; never shipped).

    python scripts/web/figures_walk.py cc|repair OUTPUT-FOLDER [8b|4b|small]

cc: the invented contact centre (scripts/fields/cc_a.py) with figures_walk_data/MEANINGS.md (a copy of branch app-base2,
scripts/web/base_walk_data) uploaded as the company's PDF document; from sign-in to publish by the ordinary way, every
click counted, opened sections included. repair: the repair business of the bench, no document, up to the list.
The proposed figures are scored against figures_walk_data/reference.json, written from the descriptions before the walk.
No question file is read. Way to the app: real_flow.py. Exit 0 = the walk ran to its end.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sqlite3
import sys
import textwrap
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]

import real_flow as rf  # noqa: E402
import real_start as rs  # noqa: E402
import walk_build as wb  # noqa: E402

DATA = HERE / "figures_walk_data"
NOVEMBER = "How many calls did we get in November 2026?"
CARDS = """() => [...document.querySelectorAll('section#figures article.card')].map(a => {
  const note = a.querySelector(':scope > p.notice');
  const facts = {};
  a.querySelectorAll(':scope > dl > dt').forEach(t => facts[t.textContent] = t.nextElementSibling.textContent);
  const value = a.querySelector(':scope > p > strong');
  return {id: a.id, extra: !!a.closest('details.bf-extra'), name: a.querySelector('h3').textContent, meaning: a.querySelector(':scope > p').textContent,
          standing: !note ? 'sure' : note.querySelector('strong') ? 'asked' : 'blocked',
          note: note ? note.textContent : '', example: value ? value.parentElement.textContent : '', facts};
})"""


class Figures(rf.Flow):
    most_questions = 120

    def __init__(self, out: Path, size: str, business: str) -> None:
        super().__init__(out, size)
        self.business, self.counts, self.bucket = business, {}, "before"
        self.clicked: list[str] = []
        self.pictures = out / "pictures"
        self.pictures.mkdir(parents=True, exist_ok=True)
        self.result: dict = {"business": business, "model": size}
        self.company_tables: list[str] = []
        self.keys: dict[str, str] = {}

    # ---- the source ------------------------------------------------------------------------------------------------------
    def install(self) -> None:
        super().install()
        self.database.unlink()
        if self.business == "cc":
            from scripts.fields import base as fields_base
            from scripts.fields import cc_a, sets

            tables = sets.generate("cc_a")
            fields_base.write_sqlite(self.database, tables)
            self.company_tables, self.keys = list(tables), dict(cc_a.KEYS)
            self.documents = self.work / "company_documents"
            self.documents.mkdir()
            self.pdf(self.documents / "company_definitions.pdf", (DATA / "MEANINGS.md").read_text(encoding="utf-8"))
        else:
            from autorag.tests.test_confirm_way import _make

            _make(self.database)
            self.company_tables = ["workshops", "jobs", "fittings"]
            self.keys = {"workshops": "workshop_id", "jobs": "job_id"}
        self.tables = len(self.company_tables)
        self.truth = self.database

    @staticmethod
    def pdf(path: Path, text: str) -> None:
        """One text line per line of the description, as a company would print it."""
        from autorag.tests.fixtures.g6 import builders

        lines = [part for line in text.splitlines() for part in (textwrap.wrap(line, 120) or [""])]
        streams = []
        for at in range(0, len(lines), 55):
            shown = [ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for ln in lines[at:at + 55]]
            streams.append("BT /F1 8 Tf 12 TL 36 760 Td " + " ".join(f"({ln}) Tj T*" for ln in shown) + " ET")
        builders.make_pdf_streams(path, streams=streams, title="Company definitions")

    # ---- counted acts of the administrator --------------------------------------------------------------------------------
    def count(self, kind: str, what: str) -> None:
        bucket = self.counts.setdefault(self.bucket, {"click": 0, "typed": 0})
        bucket[kind] += 1
        self.clicked.append(f"{self.bucket} {kind} {what}")

    def hit(self, target, what: str, limit: int = rf.SHORT) -> None:
        self.count("click", what)
        self.press(self.admin, target, limit)

    def touch(self, locator, what: str) -> None:
        """A click that loads no page: a tick, a fold."""
        self.count("click", what)
        locator.click()

    def type(self, selector: str, text: str) -> None:
        self.count("typed", selector)
        self.admin.fill(selector, text)

    def pick(self, selector: str, value: str) -> None:
        self.count("click", "select " + value)
        self.admin.select_option(selector, value)

    def unfold(self, inside: str) -> None:
        """Opens the folded sections that hide `inside`, each by its own click."""
        page = self.admin
        for fold in page.locator("details").filter(has=page.locator(inside)).all():
            if fold.get_attribute("open") is None:
                self.touch(fold.locator(":scope > summary"), "open section for " + inside)

    def nav(self, path: str) -> None:
        link = self.admin.locator(f"a[href='{path}']:visible")
        if link.count():
            self.hit(link.first, "link " + path)
        else:
            self.count("click", "address " + path)  # no link on this page: counted as one click
            self.go(self.admin, path)

    def picture(self, name: str) -> None:
        self.admin.screenshot(path=str(self.pictures / f"{self.business}-{name}.png"), full_page=True)

    def note(self, **values) -> None:
        self.result.update(values)
        self.result["clicks"] = self.counts
        (self.out / "figures.json").write_text(rs.redact(json.dumps(self.result, indent=1, default=str)), encoding="utf-8")
        (self.out / "clicks.txt").write_text("\n".join(self.clicked), encoding="utf-8")

    # ---- the steps ---------------------------------------------------------------------------------------------------------
    def enter(self) -> None:
        self.start()
        self.first_password()  # the installation's own step, before the counted way
        page = self.admin
        page.context.clear_cookies()
        page.goto(self.url + "/login")
        self.bucket = "setup"
        self.count("typed", "username")
        self.count("typed", "password")
        self.count("click", "sign in")
        self.sign_in(page, rs.ADMIN_USER, self.passwords["admin"])
        self.nav("/admin/model")
        self.pick("select[name=model_file]", self.model)
        self.hit("form[action='/admin/model/test'] button", "test the model", rf.SLOW)
        status = self.model_status()
        self.ok("the model is ready", rs.text("UI-ADMIN-MODEL-STATE-READY") in status, status)

    def switch_on(self) -> None:
        """Only while the new Build is not the delivered way: counted on its own."""
        self.bucket = "switch the new Build on"
        page = self.admin
        self.nav("/admin/core-settings")
        self.nav("/admin/core-settings/group/reading")
        box = page.locator("input[name='v:build_route.new_build']")
        self.unfold("input[name='v:build_route.new_build']")
        self.touch(box, "new Build")
        self.hit("form.core-form button[type=submit]", "save settings")
        if page.locator("form[action='/admin/core-settings/confirm']").count():
            self.hit("form[action='/admin/core-settings/confirm'] button[type=submit]", "confirm settings")
        self.bucket = "setup"

    def connect(self) -> None:
        page = self.admin
        self.nav("/admin/sources")
        for href in ("kind=database", "kind=sqlite"):
            link = page.locator(f"a[href*='{href}']")
            if link.count() and not page.locator("#sqlite-source-form").count():
                self.unfold(f"a[href*='{href}']")
                self.hit(link.first, href)
        self.type("#sqlite-name", "larkspur" if self.business == "cc" else "repairs")
        self.type("#sqlite-database", str(self.database))
        self.hit("#sqlite-source-form button[type=submit]", "test and save", 120_000)
        self.picture("1-connected")
        boxes = page.locator("form[action='/admin/sources/choice'] input[type=checkbox]")
        every = page.locator("a[href*='select=all']:visible")
        if every.count() and not all(box.is_checked() for box in boxes.all()):
            self.hit(every.first, "select all tables")
        for box in boxes.all():
            if not box.is_checked():
                self.touch(box, "table")
        self.ok("every table is chosen", boxes.count() == self.tables, f"{boxes.count()} of {self.tables}")
        self.hit(self.button(page, "UI-SOURCE-SAVE-TABLES"), "save tables")
        if self.business == "cc":
            self.nav("/admin/sources")
            self.unfold("#pdf-folder")
            self.type("#pdf-folder", str(self.documents))
            self.hit("form:has(#pdf-folder) button", "show the documents")
            self.unfold("form[action='/admin/sources/pdfs']")
            for box in page.locator("form[action='/admin/sources/pdfs'] input[type=checkbox]").all():
                if not box.is_checked():
                    self.touch(box, "document")
            self.hit("form[action='/admin/sources/pdfs'] button", "save documents", 120_000)

    def build_it(self) -> None:
        self.bucket = "build"
        page = self.admin
        self.nav("/admin/data")
        if not page.locator("form[action='/admin/sources/storage-consent'] button, "
                            "form[action='/admin/sources/build'] button").count():
            self.nav("/admin/sources")
        consent = page.locator("form[action='/admin/sources/storage-consent'] button")
        target = consent if consent.count() else page.locator("form[action='/admin/sources/build'] button")
        self.unfold("form[action='/admin/sources/build'] button")
        self.hit(target.first, "read my data", 120_000)
        state = self.wait_build("build", 3 * 3600)
        self.ok("the Build ends ready", state == "ready", f"{state} after {self.run.timing['build']} s")

    def decide(self, title: str, said: str, choices: list[str]) -> str:
        """The answers of one who knows the descriptions (the same rules as the base walk's admin)."""
        named = [t for t in self.company_tables if re.search(rf"\b{t}\b", said)]
        start = lambda key: title.startswith(rs.text(key).split("\n")[0].split("{")[0])  # noqa: E731
        column = re.match(r'Can "([^"]+)" tell', title)
        if column and "no" in choices:
            return "yes" if named and all(self.keys.get(t) == column[1] for t in named) else "no"
        if "out" in choices and "belongs" in choices:
            return "belongs" if named and all(t.startswith("acd_") for t in named) else "out"
        if start("BUILD-Q-RENAME") and "no" in choices:
            return "no"
        if start("BUILD-Q-DATE"):
            for value in choices:
                if "call_date" in value:
                    return value
        for wanted in ("same", "both"):
            if wanted in choices:
                return wanted
        return next((v for v in choices if v != "other"), choices[0])

    def answer_and_publish_figures(self) -> None:
        page = self.admin
        self.nav("/admin/data")
        self.hit(f"main a[href='{rf.REVIEW}']", "answer the questions", 60_000)
        self.picture("2-questions")
        seen: list[str] = []
        review = "input[name=question_id], form[action='/admin/build-review/rows']"
        while page.locator(review).count() and len(seen) < self.most_questions:
            if page.locator("form[action='/admin/build-review/rows']").count():
                def choose(ident, title, text, values):
                    seen.append(ident)
                    return self.decide(title, title + " " + text, values)

                for _ in range(wb.answer_rows(page, choose)):
                    self.count("click", "row answer")
                self.hit("form[action='/admin/build-review/rows'] button[name=save]", "save rows", 300_000)
                continue
            ident = page.locator("input[name=question_id]").first.get_attribute("value")
            title = " ".join(page.locator("main article h2").first.inner_text().split())
            if ident in seen:
                raise RuntimeError("the same question came again: " + title[:150])
            seen.append(ident)
            print(f"ADMINQ {len(seen)} {title[:200]}", flush=True)
            if page.locator("input[name^='include:']").count():
                self.hit(self.button(page, "BUILD-REVIEW-BATCH-CONFIRM").first, "confirm the list", 300_000)
            else:
                values = [b.get_attribute("value") or "" for b in page.locator("button[name=choice]").all()]
                picked = self.decide(title, page.locator("main article").first.inner_text(), values)
                self.hit(f"button[name=choice][value='{picked}']", "answer", 300_000)
            if page.locator("input[name=confirmed]").count():
                self.hit(self.button(page, "BUILD-REVIEW-CONFIRM"), "confirm answer", 300_000)
        self.note(build_questions=len(seen))
        finish = self.button(page, "BUILD-REVIEW-FINISH")
        if finish.count():
            self.hit(finish, "finish the questions", rf.SLOW)
        publish = self.button(page, "BUILD-REVIEW-PUBLISH")
        if not publish.count():
            raise RuntimeError("nothing can be published: " + page.locator("main").inner_text()[:900])
        for box in page.locator("input[name=without]").all():
            self.touch(box, "publish without")
        self.hit(publish, "publish the figures", rf.SLOW)
        self.published = self.ok("the layer is published",
                                 rs.text("BUILD-REVIEW-PUBLISHED") in " ".join(page.locator("main").inner_text().split()))

    def wait_list(self) -> None:
        page, began = self.admin, time.monotonic()
        self.nav("/admin/data")
        while time.monotonic() - began < 3 * 3600:
            if page.locator("section#figures").count() and not page.locator("section#figures meta").count():
                break
            if not page.locator("section#figures").count():
                raise RuntimeError("the data page has no list of figures: " + page.locator("main").inner_text()[:900])
            page.wait_for_timeout(20_000)
            self.go(page, "/admin/data")  # the page updates itself; no click of the administrator
        self.run.timing["figures_seconds"] = round(time.monotonic() - began, 1)
        page.wait_for_timeout(1000)
        self.picture("3-list")
        said = " ".join(page.locator("section#figures").inner_text().split())
        for key in ("BF-FAILED", "BF-PARTLY"):
            self.ok("the AI answered for every table" if key == "BF-PARTLY" else "the AI proposed",
                    rs.text(key) not in said, said[:300])

    def score(self) -> list[dict]:
        """Right / wrong / missed / waiting against the reference."""
        cards = self.admin.evaluate(CARDS)
        for select in self.admin.locator("section#figures select[id$='-pick']").all():
            print("DATES {} {}".format(select.get_attribute("id"), select.locator("option").all_inner_texts()), flush=True)
        found = sorted(rf.DATA.rglob("business_figures_proposed.json"), key=lambda p: p.stat().st_mtime)
        specs = {f["ident"]: f["spec"] for f in json.loads(found[-1].read_text(encoding="utf-8"))["figures"]} if found else {}
        reference = json.loads((DATA / "reference.json").read_text(encoding="utf-8"))[self.business]
        wanted = [(group, entry) for group in ("main", "plain", "also_right") for entry in reference[group]]
        for _group, entry in wanted:  # lines of totals the Build already took out of the data need no leaving out
            if entry.get("leave_out"):
                entry["leave_out"] = [pair for pair in entry["leave_out"] if self.in_layer(entry["table"], *pair)]
        matched: set[str] = set()
        for card in cards:
            spec = specs.get(card["id"])
            card["spec"] = spec
            hit = next((e for _g, e in wanted if spec and self.same(spec, e)), None)
            card["verdict"], card["reference"] = ("right", hit["name"]) if hit else ("wrong", "")
            if hit and card["standing"] != "blocked":
                matched.add(hit["name"])
        self.note(extra=sum(c["extra"] for c in cards), to_decide=sum(
            not c["extra"] and c["standing"] != "blocked" for c in cards))
        missed = [f"{g}: {e['name']}" for g, e in wanted if g != "also_right" and e["name"] not in matched]
        table: dict = {}
        for card in cards:
            origin = (card["spec"] or {}).get("source", "?").split(":")[0]
            row = table.setdefault(origin, {"right": 0, "wrong": 0, "right_asked": 0, "wrong_asked": 0, "blocked": 0})
            key = "blocked" if card["standing"] == "blocked" else \
                card["verdict"] + ("_asked" if card["standing"] == "asked" else "")
            row[key] += 1
            print("FIGURE {verdict} {standing} | {name} | {how} | {unit} | {date} | {example} | {origin} | {note}".format(
                how=card["facts"].get(rs.text("BF-HOW"), ""), unit=card["facts"].get(rs.text("BF-UNIT"), ""),
                date=card["facts"].get(rs.text("BF-DATE"), ""), origin=(card["spec"] or {}).get("source", "?"),
                **{k: card[k] for k in ("verdict", "standing", "name", "example", "note")}), flush=True)
        main = [e["name"] for e in reference["main"]]
        print("SCORE " + json.dumps({"by_source": table, "missed": missed,
                                     "main_found": f"{sum(n in matched for n in main)} of {len(main)}"}), flush=True)
        self.note(figures=cards, score=table, missed=missed)
        return cards

    def in_layer(self, table: str, column: str, value: str) -> bool:
        for path in rf.DATA.rglob("topic.sqlite"):
            with contextlib.closing(sqlite3.connect(path)) as db:
                try:
                    if db.execute(f'SELECT 1 FROM "{table}" WHERE "{column}" = ?', (value,)).fetchone():
                        return True
                except sqlite3.Error:
                    pass
        return False

    def same(self, spec: dict, entry: dict) -> bool:
        table = str(spec.get("table", "")).rsplit(".", 1)[-1].lower()
        if not table.startswith(entry["table"]) or (entry["table"] == "agents" and table.startswith("agent_")):
            return False
        kind = spec.get("kind")
        if entry["kind"] == "rows" and kind == "different":
            return list(spec.get("add") or ()) == [self.keys.get(entry["table"])]
        if kind != entry["kind"]:
            return False
        if kind != "rows" and any(sorted(spec.get(k) or ()) != sorted(entry.get(k) or ())
                                  for k in ("add", "subtract", "over_add", "over_subtract")):
            return False
        left = [list(p) for p in spec.get("leave_out") or () if self.in_layer(entry["table"], *p)]
        return sorted(left) == sorted(entry.get("leave_out") or ())

    def decide_figures(self, cards: list[dict]) -> None:
        """Cross what is wrong, tick the counts of lines that are right, then the rest in one go."""
        self.bucket = "figures"
        page = self.admin
        together = "section#figures form[action='/admin/data/figures/all'] input[name='i:{}']"
        # wrong ones are crossed; a right one "tick all" leaves out (a count of lines, a date to pick) is ticked by itself
        alone = [c["id"] for c in cards if not page.locator(together.format(c["id"])).count()]
        for card in [c for c in cards if c["standing"] != "blocked" and not c["extra"]
                     and (c["verdict"] == "wrong" or c["id"] in alone)]:
            state = "closed" if card["verdict"] == "wrong" else "approved"
            form = page.locator(f"article#{card['id']} form[action='/admin/data/figures/decide']").filter(
                has=page.locator(f"input[name=state][value='{state}']"))
            self.unfold(f"article#{card['id']}")
            dates = form.locator("select[name=date]")
            if dates.count() and not dates.input_value():  # the reference names no date: the first one offered
                self.count("click", "pick a date " + card["name"])
                dates.select_option(index=1)
            self.hit(form.locator("button[type=submit]"), f"{state} {card['name']}", 300_000)
        every = page.locator("section#figures form[action='/admin/data/figures/all']").filter(
            has=page.locator("input[name=state][value='approved']"))
        if every.count():
            self.hit(every.locator("button[type=submit]"), "tick all", 300_000)
        self.picture("4-list-decided")
        self.go(page, "/admin/data")
        left = [c["name"] for c in page.evaluate(CARDS) if c["standing"] != "blocked"]
        fold = page.locator("section#figures > details:not(.bf-extra) > summary")
        self.ok("the ticked figures stand as confirmed", fold.count() > 0, " | ".join(fold.all_inner_texts()) + str(len(left)))
        if fold.count():
            self.touch(fold.first, "open the confirmed figures")  # every section the walk opens is a click
            change = page.locator("section#figures > details:not(.bf-extra) article details > summary")
            if change.count():
                self.touch(change.first, "open a line")
            self.picture("5-list-opened")

    def users_and_publish(self) -> None:
        self.bucket = "users and rights"
        page = self.admin
        self.nav("/admin/users")
        own = page.locator("tr#my-account td").nth(1).inner_text().split(",")[0].strip()

        def rights(role: str):
            form = page.locator("form[action='/admin/rights']").filter(has=page.locator(f"input[name=role][value='{role}']"))
            self.unfold(f"input[name=role][value='{role}']")
            return form

        def grant(role: str) -> None:
            form = rights(role)
            every = form.locator("button[name=all_source]")
            if every.count():
                self.hit(every.first, "all tables for " + role)
                return
            for box in form.locator("input[type=checkbox][name^='r:']").all():
                if not box.is_checked():
                    self.touch(box, "right")
            self.hit(form.locator("button[type=submit]"), "save rights")

        grant(own)
        self.unfold("form[action='/admin/roles/create']")
        self.type("form[action='/admin/roles/create'] input[name=role]", rs.ROLE)
        self.hit("form[action='/admin/roles/create'] button", "create role")
        self.unfold("form[action='/admin/users/create']")
        self.type("form[action='/admin/users/create'] input[name=username]", rs.PLAIN_USER)
        self.pick("form[action='/admin/users/create'] select[name=role]", rs.ROLE)
        self.type("form[action='/admin/users/create'] input[name=temporary_password]", self.passwords["first"])
        self.hit("form[action='/admin/users/create'] button", "create user")
        grant(rs.ROLE)
        self.bucket = "check and publish"
        self.nav("/admin/setup/publish")
        for _ in range(6):
            button = page.locator("form[action='/admin/publish'] button")
            if button.count() and button.is_enabled():
                self.hit(button, "publish", 300_000)
                break
            missing = page.locator("main li[data-step-state] a")
            if not missing.count():
                break
            href = missing.first.get_attribute("href")
            print("MISSING BEFORE PUBLISH " + " | ".join(page.locator("main li[data-step-state]").all_inner_texts()), flush=True)
            self.nav(href)
            self.do_missing(href)
            self.nav("/admin/setup/publish")
        self.go(page, "/admin/setup/publish")
        self.ok("the app is published", page.locator("form[action='/admin/publish']").count() == 0,
                page.locator("main").inner_text()[:600])
        self.picture("6-published")

    def do_missing(self, href: str) -> None:
        page = self.admin
        if href == "/admin/setup/check":
            self.hit("form[action='/admin/setup/check'] button", "check the connection", rf.SLOW)
            known = self.sql("SELECT SUM(offered) FROM (" + " UNION ALL ".join(
                f"SELECT offered FROM {t}" for t in self.company_tables if t.startswith("acd_2026_11")) + ")")[0][0]
            if not page.locator("#setup-question").count():
                self.nav("/admin/setup/check")  # the page after the check shows its result only
            self.unfold("#setup-question")
            self.type("#setup-question", NOVEMBER)
            self.type("#known-number", str(known))
            self.type("#known-unit", "count")
            self.hit("form[action='/admin/setup/own-number'] button:not([name=reading_question])", "own number", rf.SLOW)
            offered = page.locator("input[name=reading_question]")
            if offered.count():
                labels = [offered.nth(n).get_attribute("value") or "" for n in range(offered.count())]
                meant = [n for n, v in enumerate(labels) if "offered" in v.lower() and "November 2026" in v]
                if meant:
                    self.touch(offered.nth(meant[0]), "reading")
                    self.hit("form[action='/admin/setup/own-number'] button", "compare", rf.SLOW)
            print("OWN NUMBER " + " ".join(page.locator("main").inner_text().split())[:600], flush=True)
        elif href == "/admin/update":
            self.count("click", "update now")
            self.update_now("update-now", 1800)

    # ---- the walk ------------------------------------------------------------------------------------------------------------
    def go_walk(self) -> int:
        from playwright.sync_api import sync_playwright

        done = False
        try:
            self.install()
            with sync_playwright() as pw:
                self.browser = pw.chromium.launch()
                self.admin = self.new_page()
                self.enter()
                self.switch_on()
                self.connect()
                self.build_it()
                self.answer_and_publish_figures()
                self.wait_list()
                self.bucket = "figures"
                cards = self.score()
                self.decide_figures(cards)
                if self.business == "cc":
                    with self.part("users and publish"):
                        self.users_and_publish()
                done = True
                self.browser.close()
        except Exception as exc:  # noqa: BLE001
            self.run.crashed("run", exc)
            if self.admin is not None:
                try:
                    self.picture("error")
                    print("FAILED PAGE " + self.admin.url + ": "
                          + rs.redact(" ".join(self.admin.locator("body").inner_text(timeout=3000).split()))[:900], flush=True)
                except Exception:  # noqa: BLE001
                    pass
        finally:
            try:
                self.stop()
            except Exception:  # noqa: BLE001
                pass
            log = rf.DATA / "app.log"
            text = rs.redact(log.read_text(encoding="utf-8", errors="replace")) if log.exists() else ""
            (self.out / "server.log").write_text(text, encoding="utf-8")
            for line in [ln for ln in text.splitlines() if re.search(r"Traceback|Error|business_figures|ai_no_reply", ln)][-200:]:
                print("APP LOG " + line[:1500], flush=True)
            for name in rf.DATA.rglob("business_figures_proposed.json"):
                shutil.copy(name, self.out / "proposed.json")
            self.ok("the browser asked only 127.0.0.1", not self.run.external, ", ".join(sorted(set(self.run.external))))
            total = {kind: sum(v[kind] for k, v in self.counts.items() if k != "before") for kind in ("click", "typed")}
            print("CLICKS " + json.dumps({"by_step": self.counts, "total": total}), flush=True)
            self.note(total=total, done=done)
            self.run.write()
        red = [s["step"] for s in self.run.steps if not s["works"]]
        for name in red:
            print("RED " + name, flush=True)
        print(f"RESULT figures {self.business} {'COMPLETE' if done else 'INCOMPLETE'} failed={len(red)}", flush=True)
        return 0 if done else 1


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4) or sys.argv[1] not in ("cc", "repair"):
        raise SystemExit("usage: figures_walk.py cc|repair output-folder [8b|4b|small]")
    if not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("GitHub runner only")
    rs.configure_utf8_output()
    out_dir = Path(sys.argv[2]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    raise SystemExit(Figures(out_dir, (sys.argv + ["8b"])[3], sys.argv[1]).go_walk())
