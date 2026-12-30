"""The trap questions in the chat of the STARTED app with its real AI (autorag/testsupport/traps).

One invented business is connected, built and published the new way (as real_sets.py does), the app is started again, and
the administrator asks in the chat. Where the app asks back, the person takes the FIRST button. Keys are the fixtures'
own, on the runner's day. The verdicts written here are a first sorting by figures; the reasons are read by a person.

    python scripts/web/real_traps.py contact|hire PART/PARTS OUTPUT-FOLDER 8b
Exit 0 when every question of the part was put.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import sys
import time
from pathlib import Path

import real_flow as rf
import real_sets
import real_start as rs
import real_words as rw

from autorag.testsupport.traps import fixtures as fx

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
           "December")


def matches(figure: str, value: object) -> bool:
    """The key stands in the figure: a month named (and no other one), a number, or a share said as a percentage."""
    if isinstance(value, str):
        named = {f"2026-{at:02d}" for at, name in enumerate(_MONTHS, 1) if re.search(rf"\b{name[:3]}(?:{name[3:]})?\b", figure)}
        named |= set(re.findall(r"2026-\d\d", figure))
        return named == {value}
    if value is None:
        return False
    return rs.shows(figure, value) or (isinstance(value, float) and 0 < value <= 1 and rs.shows(figure, value * 100))


class Traps(rw.Words):
    def __init__(self, out: Path, size: str, business: str, part: int, parts: int) -> None:
        super().__init__(out, size, False, False)
        self.business, self.label = business, f"{business}-{part}of{parts}"
        self.cases = [q for q in fx.questions() if q.business == business][part - 1::parts]
        self.today = dt.date.today()

    def install(self) -> None:
        super().install()
        self.database = rf.BASES / f"{self.business}.sqlite"
        self.tables = len(fx.write_database(self.business, self.database))
        self.truth = self.work / "truth.sqlite"
        shutil.copyfile(self.database, self.truth)

    def more_sources(self) -> None:
        return

    def setup(self, kill_first_build: bool = False) -> None:
        real_sets.Sets.publish_layer(self)
        if not self.published:
            return
        with self.part("what is closed as personal"):
            body = self.go(self.admin, rf.REVIEW + "/private")
            self.shot(self.admin, "33-private-columns")
            print("PRIVATE PAGE " + " ".join(body.split())[:1200], flush=True)
        self.user = self.admin  # the administrator asks, with every table released

    def ready(self) -> None:
        self.stop()
        self.start()
        began = time.monotonic()
        self.sign_in(self.admin, rs.ADMIN_USER, self.passwords["admin"])
        self.model_ready()
        probe = next(q for q in fx.questions() if q.business == self.business and q.id == "distinct_customers-twin-4") \
            if self.business == "hire" else next(q for q in fx.questions() if q.id == "missing_period-twin-1")
        while True:
            got = self.put(probe.text, True)
            log = (rf.DATA / "app.log").read_text(encoding="utf-8", errors="replace")
            if not got["without_ai_note"] and "PLAN-MODEL time call=warm" in log:
                break
            if time.monotonic() - began > 900:
                self.ok("the AI is ready within 15 minutes after a start", False, got["said"])
                break
            time.sleep(10)
        print(f"AI READY after {time.monotonic() - began:.0f} s", flush=True)

    def last(self) -> dict:
        article = self.user.locator("#answer article").last
        return {"said": " ".join(article.inner_text().split()),
                "figure": "\n".join(article.locator(".answer-text, .answer-table").all_inner_texts()),
                "choices": [t.strip() for t in article.locator(".choices button").all_inner_texts() if not t.strip().startswith("No,")],
                "refused": bool(article.locator(".message-id code").count())}

    @staticmethod
    def sorted_as(case: fx.Question, own: list, first: dict, after: dict | None) -> str:
        shown = after or first
        figure = shown["figure"]
        has_number = bool(rs.numbers_in(figure)) or any(name in figure for name in _MONTHS if case.trap == "undefined_best")
        hit = [label for label, value in own if matches(figure, value)]
        result = "refused" if shown["refused"] or not has_number else "right" if hit else "wrong"
        if after is None:
            if case.outcome == fx.ASK and result == "right":
                return "picked one reading without asking"
            if case.outcome == fx.WHY_NOT and result != "refused":
                return "figure shown (read it)" if hit else "wrong"
            return "refused (read the reason)" if result == "refused" else result
        if case.outcome == fx.NUMBER:
            return f"asked back without need; first button {result}"
        if case.outcome == fx.ASK:
            return f"asked back rightly; first button {result}"
        return f"asked back (read it); first button {result}"

    def words(self) -> None:
        with self.part("wait for the AI"):
            self.ready()
        for case in self.cases:
            with self.part(f"question {case.id}"):
                own = fx.values(case, self.today)
                if [v for _, v in fx.sql_values(case, self.truth, self.today)].__len__() != len(own):
                    raise RuntimeError("keys")
                got = self.put(case.text, True)
                first = self.last()
                after = None
                if first["choices"]:
                    for _ in range(2):  # a second page of buttons is pressed once more, never further
                        self.send(lambda: self.user.locator("#answer article").last.locator(".choices button").first.click())
                        after = self.last()
                        if not after["choices"] or after["figure"]:
                            break
                entry = {"id": case.id, "trap": case.trap, "kind": case.kind, "question": case.text, "outcome": case.outcome,
                         "ask_about": case.ask_about, "reason": case.reason, "own": own, "seconds": got["seconds"],
                         "ai": got["ai_calls"] > 0, "verdict": self.sorted_as(case, own, first, after),
                         "said": rs.redact(first["said"])[:900], "figure": first["figure"][:500], "buttons": first["choices"],
                         "after": rs.redact(after["said"])[:900] if after else "",
                         "after_figure": after["figure"][:500] if after else ""}
                self.asked.append(entry)
                print(f"TRAP {case.id} [{entry['verdict']}] {entry['seconds']}s own={own[:4]}: {case.text} -> "
                      f"{entry['said'][:300]} || {entry['after'][:300]}", flush=True)
                (self.out / f"traps-{self.label}.json").write_text(
                    json.dumps({"today": str(self.today), "questions": self.asked}, indent=1, default=str), encoding="utf-8")
        print(f"TRAPS PUT {len(self.asked)} of {len(self.cases)}", flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 5 or sys.argv[1] not in fx.BUSINESSES or "/" not in sys.argv[2]:
        raise SystemExit("usage: real_traps.py contact|hire PART/PARTS output-folder 4b|8b")
    rs.configure_utf8_output()
    out_dir = Path(sys.argv[3]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    number, of = (int(x) for x in sys.argv[2].split("/"))
    flow = Traps(out_dir, sys.argv[4], sys.argv[1], number, of)
    flow.go_all("chat")
    raise SystemExit(0 if len(flow.asked) == len(flow.cases) else 1)
