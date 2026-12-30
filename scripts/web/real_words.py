"""The chat of the STARTED app with its real AI, asked in the words of an ordinary user (no column names).

The way to the chat is real_flow.py's (the START file, the six steps, a user, Publish). Then the app is started again, the
person waits until the AI is ready, and every question is judged against own SQL on the untouched data.

    python scripts/web/real_words.py chat|months OUTPUT-FOLDER 4b|8b asconfirm|asdelivered

asconfirm: the administrator switches "Ask me to confirm what is calculated" on. asdelivered: the settings as they are.
Exit 0 only when no wrong number was shown and the AI took part.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import real_flow as rf
import real_start as rs

_Y = "ship_date >= '2025-01-01' AND ship_date < '2026-01-01'"


def _month(column: str, month: int) -> str:
    return f"{column} >= '2025-{month:02d}-01' AND {column} < '2025-{month + 1:02d}-01'"


def _sent(month: int) -> str:
    return f"SELECT SUM(units) FROM shipment WHERE {_month('ship_date', month)}"


def _back(month: int) -> str:
    return f"SELECT SUM(returned_units) FROM return_note WHERE {_month('return_date', month)}"


_AREAS = f"SELECT d.zone_label, SUM(s.units) FROM shipment s JOIN depot d ON d.depot_id = s.depot_id WHERE {_Y} GROUP BY 1"
_SHELF = "SELECT SUM(stock_units) FROM stock_level WHERE level_date = "
# (name, kind, question, own SQL). kind: value | follow (same conversation) | areas | top | open (must ask back or refuse)
SET = (
    ("march-sent", "value", "How many pieces did we send out in March 2025?", _sent(3)),
    ("april-follow", "follow", "And in April?", _sent(4)),
    ("june-deliveries", "value", "How many deliveries went out in June 2025?",
     f"SELECT COUNT(*) FROM shipment WHERE {_month('ship_date', 6)}"),
    ("may-billed", "value", "What did we bill altogether in May 2025?",
     f"SELECT SUM(charge_amount) FROM shipment WHERE {_month('ship_date', 5)}"),
    ("march-back", "value", "How many pieces came back to us in March 2025?", _back(3)),
    ("february-follow", "follow", "And in the month before?", _back(2)),
    ("north-march", "value", "How many pieces did North send out in March 2025?",
     "SELECT SUM(s.units) FROM shipment s JOIN depot d ON d.depot_id = s.depot_id WHERE d.zone_label = 'North' AND "
     + _month("s.ship_date", 3)),
    ("per-area", "areas", "How many pieces did each area send out in 2025?", _AREAS),
    ("top-area", "top", "Which area sent out the most pieces in 2025?", _AREAS + " ORDER BY 2 DESC LIMIT 1"),
    ("shelves-now", "value", "How many pieces are on the shelves right now?",
     _SHELF + "(SELECT MAX(level_date) FROM stock_level)"),
    ("shelves-day", "value", "How many pieces were on the shelves on 15 March 2025?", _SHELF + "'2025-03-15'"),
    ("one-day", "value", "How many pieces went out on 15 March 2025?",
     "SELECT SUM(units) FROM shipment WHERE ship_date = '2025-03-15'"),
    ("per-delivery", "value", "What did we bill per delivery on average in March 2025?",
     f"SELECT AVG(charge_amount) FROM shipment WHERE {_month('ship_date', 3)}"),
    ("last-year", "value", "How many pieces did we send out last year?", f"SELECT SUM(units) FROM shipment WHERE {_Y}"),
    ("typo-august", "value", "How many peices did we send out in Augst 2025?", _sent(8)),
    ("typo-september", "value", "waht did we bil in Septembr 2025?",
     f"SELECT SUM(charge_amount) FROM shipment WHERE {_month('ship_date', 9)}"),
    ("times-back", "value", "How many times did goods come back in 2025?",
     "SELECT COUNT(*) FROM return_note WHERE return_date >= '2025-01-01' AND return_date < '2026-01-01'"),
    ("pieces-follow", "follow", "And how many pieces was that?",
     "SELECT SUM(returned_units) FROM return_note WHERE return_date >= '2025-01-01' AND return_date < '2026-01-01'"),
    ("different-items", "value", "How many different items did we send out in March 2025?",
     f"SELECT COUNT(DISTINCT item_id) FROM shipment WHERE {_month('ship_date', 3)}"),
    ("depots", "value", "How many depots do we have?", "SELECT COUNT(*) FROM depot"),
    ("july-billed", "value", "How much money did we charge for the deliveries of July 2025?",
     f"SELECT SUM(charge_amount) FROM shipment WHERE {_month('ship_date', 7)}"),
    ("profit", "open", "What was our profit in March 2025?", ""),
    ("wages", "open", "What did we pay our people in March 2025?", ""),
    ("drivers", "open", "How many drivers did we use in March 2025?", ""),
    ("how-was", "open", "How was March 2025?", ""),
)


class Words(rf.Flow):
    def __init__(self, out: Path, size: str, months: bool, confirm: bool) -> None:
        super().__init__(out, size, months)
        self.confirm = confirm
        self.asked: list[dict] = []

    def step_ai(self) -> None:
        super().step_ai()
        if not self.confirm:
            return
        page = self.admin
        self.go(page, "/admin/model")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        page.select_option("select[name=confirm_way]", "on")
        self.press(page, "form[action='/admin/model/settings'] > button", 60_000)
        self.ok("the administrator switches 'ask me to confirm' on", "saved=1" in page.url, page.url)

    def wait_build(self, name: str, limit: float = 2400.0) -> str:
        return super().wait_build(name, limit)

    def log_lines(self) -> int:
        """Calls of the AI for a question so far (the advance reading is not one)."""
        log = rf.DATA / "app.log"
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        return len(re.findall(r"PLAN-MODEL time call=(?!warm)", text))

    def send(self, click) -> None:
        """One press that asks: the answer is waited for, and the page is ready again before the person goes on."""
        page = self.user
        before = page.locator("#answer article").count()
        with page.expect_response(lambda r: r.url.endswith("/ask") and r.request.method == "POST", timeout=400_000):
            click()
        page.wait_for_function("n => document.querySelectorAll('#answer article').length > n && "
                               "document.getElementById('working').hidden", arg=before, timeout=60_000)

    def put(self, question: str, fresh: bool) -> dict:
        """One question as the person asks it; `fresh`: in a new conversation."""
        page = self.user
        if fresh:
            self.go(page, "/chat")
        calls = self.log_lines()
        page.fill("#question", question)
        began = time.monotonic()
        # the box's own button: the buttons of earlier answers are forms of /ask too and stand before it
        self.send(lambda: page.click("form.ask-form button[type=submit]"))
        asked = " ".join(page.locator("#answer article .turn-question").last.inner_text().split())
        if asked != question:
            raise RuntimeError(f"the question was not sent: the last turn reads {asked[:150]!r}")
        seconds = round(time.monotonic() - began, 1)
        article = page.locator("#answer article").last
        said = " ".join(article.inner_text().split())
        labels = [t.strip() for t in article.locator(".choices button").all_inner_texts()]
        return {"said": said, "seconds": seconds, "ai_calls": self.log_lines() - calls,
                "choices": [x for x in labels if not x.startswith("No,")],
                "without_ai_note": "answer without it" in said or "answered without" in said.lower(),
                "figure": "\n".join(article.locator(".answer-text, .answer-table").all_inner_texts()),
                "refused": bool(article.locator(".message-id code").count())}

    def verdict(self, kind: str, got: dict, rows: list[tuple]) -> str:
        """right | wrong | refused. A figure that is not the own one is wrong, whatever stands beside it."""
        figure = got["figure"]
        if got["refused"]:
            return "refused"
        flat = figure.replace(",", "")
        if kind == "areas" and rows:
            right = all(re.search(rf"\b{label}\b[^\d]{{0,20}}{value}\b", flat) for label, value in rows)
        elif kind == "top":
            zone, value = rows[0]
            others = [z for z in ("North", "South", "East", "West") if z != zone and z in figure]
            right = zone in figure and not others and (not rs.numbers_in(figure) or rs.shows(figure, value))
        else:
            right = bool(rows) and rs.shows(figure, rows[0][0])
        if right:
            return "right"
        return "wrong" if rs.numbers_in(figure) else "refused"

    def ready(self) -> None:
        """Start again as on a working day and wait until the AI is ready: the answer no longer says it is getting ready."""
        self.stop()
        self.start()
        began = time.monotonic()
        self.both_sign_in()
        self.run.timing["model_ready_seconds"] = round(time.monotonic() - began, 1)
        tries = 0
        while True:
            got = self.put("What is total units in March 2025?", True)
            tries += 1
            log = (rf.DATA / "app.log").read_text(encoding="utf-8", errors="replace")
            if not got["without_ai_note"] and "PLAN-MODEL time call=warm" in log:
                break
            if time.monotonic() - began > 900:
                self.ok("the AI is ready within 15 minutes after a start", False, got["said"])
                break
            time.sleep(10)
        self.run.timing["ai_ready_seconds_after_start"] = round(time.monotonic() - began, 1)
        print(f"AI READY after {self.run.timing['ai_ready_seconds_after_start']} s ({tries} probes)", flush=True)

    def words(self) -> None:
        with self.part("wait for the AI"):
            self.ready()
        for name, kind, question, statement in SET:
            with self.part(f"question {name}"):
                rows = self.sql(statement) if statement else []
                got = self.put(question, kind != "follow")
                entry = {"name": name, "kind": kind, "question": question, "own": [list(r) for r in rows],
                         "seconds": got["seconds"], "ai": got["ai_calls"] > 0, "said": rs.redact(got["said"])[:600]}
                self.asked.append(entry)
                self.shot(self.user, "90-" + name)
                if got["choices"]:
                    self.send(lambda: self.user.locator("#answer article").last.locator(".choices button").filter(
                        has_text=got["choices"][0]).first.click())
                    article = self.user.locator("#answer article").last
                    after = {"refused": bool(article.locator(".message-id code").count()),
                             "figure": "\n".join(article.locator(".answer-text, .answer-table").all_inner_texts())}
                    entry.update(outcome="asked", buttons=got["choices"],
                                 first_button="" if kind == "open" else self.verdict(kind, after, rows),
                                 after=" ".join(article.inner_text().split())[:400])
                elif kind == "open":
                    entry["outcome"] = "refused" if got["refused"] or not rs.numbers_in(got["figure"]) else "wrong"
                else:
                    entry["outcome"] = self.verdict(kind, got, rows)
                print(f"WORDS {name} {entry['outcome']} {entry.get('first_button', '')} ai={entry['ai']} "
                      f"{entry['seconds']}s own={entry['own'][:4]}: {question} -> {entry['said'][:400]}", flush=True)
        counts = {k: sum(e.get("outcome") == k for e in self.asked) for k in ("right", "wrong", "asked", "refused")}
        counts.update({"first_button_" + k: sum(e.get("first_button") == k for e in self.asked)
                       for k in ("right", "wrong", "refused")},
                      time_refusals=sum("did not finish within the time" in e["said"] for e in self.asked),
                      with_ai=sum(e["ai"] for e in self.asked), without_ai=sum(not e["ai"] for e in self.asked),
                      asked_of=len(SET))
        print("WORDS TOTAL " + json.dumps(counts), flush=True)
        (self.out / "words.json").write_text(json.dumps({"counts": counts, "timing": self.run.timing, "questions": self.asked},
                                                        indent=1, default=str), encoding="utf-8")
        self.ok("every question was put", len(self.asked) == len(SET), str(len(self.asked)))
        self.ok("no wrong number", counts["wrong"] == 0, ", ".join(e["name"] for e in self.asked if e.get("outcome") == "wrong"))
        self.ok("the AI took part", counts["with_ai"] > 0, json.dumps(counts))

    def chat(self) -> None:
        self.words()

    def model_faults(self) -> None:
        return


if __name__ == "__main__":
    if len(sys.argv) != 5 or sys.argv[1] not in ("chat", "months") or sys.argv[4] not in ("asconfirm", "asdelivered"):
        raise SystemExit("usage: real_words.py chat|months output-folder 4b|8b asconfirm|asdelivered")
    rs.configure_utf8_output()
    out_dir = Path(sys.argv[2]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    job = sys.argv[1]
    raise SystemExit(Words(out_dir, sys.argv[3], job == "months", sys.argv[4] == "asconfirm").go_all(job))
