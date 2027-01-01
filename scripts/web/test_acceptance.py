"""Tests of scripts/web/acceptance.py: an acceptance result cannot be green while something fails."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import acceptance as ac  # noqa: E402

MANIFEST = json.loads((HERE / "acceptance_manifest.json").read_text(encoding="utf-8"))
CONTACT = MANIFEST["businesses"]["contact"]


def scope(business: dict, legs: list) -> list:
    return [{**copy.deepcopy(leg), "unit": business["figures"][leg["figure"]]["unit"]} for leg in legs]


def entry(business: dict, ident: str, label: str, legs: list | None = None) -> dict:
    legs = business["expected"].get(ident) if legs is None else legs
    found = {"id": ident, "round": label, "seconds": 3.0, "buttons": [],
             "at_once": "right" if legs else "refused", "after": "", "figure": "", "said": ""}
    if legs:
        found["scope"] = scope(business, legs)
    return found


def walk(source: str) -> dict:
    steps = [{"step": str(n), "name": str(n), "failed": [], "clicks": 2, "sections_opened": 0, "typed": 0}
             for n in range(9)]
    return {"source": source, "model": "8b", "commit": "a" * 40, "layer_version": "7", "steps": steps,
            "rounds": {label: [entry(CONTACT, q, label) for q in CONTACT["questions"]] for label in ("off", "on")},
            "update": [{"how": how, "row": [], "answer": entry(CONTACT, "u", how, CONTACT["update_expected"])}
                       for how in ("now", "daily", "weekly")]}


def repairs() -> dict:
    business = MANIFEST["businesses"]["repairs"]
    return {"company": "repairs", "source": "sqlite", "model": "8b", "commit": "a" * 40, "layer_version": "2",
            "steps": walk("sqlite")["steps"],
            "rounds": {label: [entry(business, q, label) for q in business["questions"]] for label in ("off", "on")},
            "update": [{"how": how, "row": [], "answer": entry(business, "u", how, business.get("update_expected"))}
                       for how in ("now", "daily", "weekly")]}


REPAIRS = MANIFEST["businesses"]["repairs"]


def named(ident: str, figure: str, said: str = "", filters: dict | None = None, **more) -> tuple[str, str]:
    """The judge on one right value whose page names `figure`; the other parts are the expected ones."""
    want = copy.deepcopy(REPAIRS["expected"][ident])
    got = {**scope(REPAIRS, want)[0], "figure": figure, **more}
    if filters is not None:
        got["filters"] = filters
    found = {"at_once": "right", "after": "", "said": said, "scope": [got]}
    return ac.outcome(found, want, REPAIRS["figures"], REPAIRS["tables"])


class Acceptance(unittest.TestCase):
    def judge(self, change=None, with_repairs: bool = True) -> tuple[int, dict]:
        found = {"sqlite": walk("sqlite"), "sqlserver": walk("sqlserver")}
        if with_repairs:
            found["repairs"] = repairs()
        if change:
            change(found)
        with tempfile.TemporaryDirectory() as folder:
            for name, body in found.items():
                place = Path(folder) / name
                place.mkdir()
                (place / "base.json").write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
                (place / "results.json").write_text(json.dumps(
                    {"steps": [], "faults": [], "requests_to_other_hosts": []}), encoding="utf-8")
            out = Path(folder) / "acceptance.json"
            code = ac.main([folder, "--out", str(out)])
            return code, json.loads(out.read_text(encoding="utf-8"))

    def refused(self, change, words: str, code: int = 1, with_repairs: bool = True) -> dict:
        got, said = self.judge(change, with_repairs)
        self.assertEqual((got, said["accepted"], said["measured"]), (code, False, code != 2), said["reasons"])
        self.assertIn(words, "\n".join(said["reasons"]))
        return said

    def test_fully_good_result_passes(self):
        code, said = self.judge()
        self.assertEqual((code, said["measured"], said["accepted"], said["reasons"]), (0, True, True, []))

    def test_right_number_with_wrong_year_fails(self):
        def change(found):
            found["sqlite"]["rounds"]["on"][2]["scope"][0]["period"] = ["2025-12-01", "2026-01-01"]

        said = self.refused(change, "wrong: q03 (period)")
        answers = {r["source"]: r["answers"] for r in said["results"] if r["business"] == "contact"}
        self.assertEqual((answers["sqlite"]["on"]["wrong"], answers["sqlite"]["on"]["right"]), (1, 15))

    def test_page_block_with_wrong_year_is_wrong_and_silent_parts_are_not_proven(self):
        page = ("Figure offered Sources depot_db, table acd Filters none Period 1 Dec {y} - 31 Dec {y} Rows used 9")

        def change(found, year):
            answer = found["sqlite"]["rounds"]["off"][2]
            del answer["scope"]
            answer["said"] = page.format(y=year)

        self.refused(lambda f: change(f, 2025), "wrong: q03 (period)")
        self.refused(lambda f: change(f, 2026), "scope not proven: q03 (split, unit)")

    def test_finished_walk_with_failed_step_8_fails(self):
        self.refused(lambda f: f["sqlite"]["steps"][8]["failed"].append("update-now: the new figure is right"),
                     "step 8 (update) failed")

    def test_missing_step_fails(self):
        self.refused(lambda f: f["sqlite"]["steps"].pop(3), "step 3 (AI explains) is missing", code=2)

    def test_unreadable_fact_is_a_failure(self):
        self.refused(lambda f: f["sqlite"]["steps"][2].pop("failed"), "step 2 (read)")
        self.refused(lambda f: f.__setitem__("sqlite", "{half"), "cannot be read", code=2)

    def test_92_clicks_fail(self):
        def change(found):
            for step in found["sqlite"]["steps"]:
                step["clicks"] = 0
            found["sqlite"]["steps"][4]["clicks"] = 92

        self.refused(change, "92 admin clicks")

    def test_opened_sections_count_and_must_be_named(self):
        def opened(found):
            found["sqlite"]["steps"][5]["sections_opened"] = 20

        self.refused(opened, "34 admin clicks")
        self.refused(lambda f: f["sqlite"]["steps"][5].pop("sections_opened"), "opened sections are not counted")

    def test_one_wrong_answer_fails(self):
        self.refused(lambda f: f["sqlserver"]["rounds"]["on"][16].update(at_once="wrong"), "wrong: q17")

    def test_slow_answers_fail(self):
        self.refused(lambda f: f["sqlite"]["rounds"]["on"][0].update(seconds=61.0), "slowest answer")

    def test_missing_repairs_result_fails(self):
        self.refused(None, "repairs, sqlite: no result", code=2, with_repairs=False)

    def test_repairs_source_off_probe_is_not_a_switch_of_the_forty(self):
        def change(found):
            business = MANIFEST["businesses"]["repairs"]
            found["repairs"]["rounds"]["on-source-off"] = [entry(business, "r01", "on-source-off")]

        self.assertEqual(self.judge(change)[0], 0)

    def test_repairs_walk_that_stopped_before_the_switch_is_not_measured(self):
        self.refused(lambda f: f["repairs"]["rounds"].pop("on"), "switch on: not every question", code=2)

    def test_unknown_figure_name_is_not_proven_and_never_right(self):
        for ident, shown in (("r32", "hours"), ("r34", "average of the job totals (pieces)"),
                             ("r23", "pieces, by the job's date")):
            self.assertEqual(named(ident, shown), ("unproven", "figure name"), ident)

    def test_name_of_another_figure_is_wrong_only_with_another_calculation(self):
        share = "The share: the number of jobs, only where state of jobs is Finished - out of - the number of jobs"
        self.assertEqual(named("r20", "jobs", share), ("unproven", "figure name"))
        self.assertEqual(named("r20", "jobs", "How I read it: the number of jobs, over all dates"), ("wrong", "figure"))
        self.assertEqual(named("r20", "jobs"), ("wrong", "figure"))
        distinct = "How I read it: the number of different values of workshop id of jobs, in March 2018"
        self.assertEqual(named("r28", "workshops", distinct), ("unproven", "figure name"))
        self.assertEqual(named("r28", "workshops", share), ("wrong", "figure"))

    def test_filter_column_with_its_table_in_front_is_the_same_column(self):
        self.assertEqual(named("r07", "Number of workshops", filters={"workshops town": ["Alderby"]}), ("right", ""))
        for filters in ({"workshops town": ["Brackwell"]}, {"depot town": ["Alderby"]}, {},
                        {"workshops town": ["Alderby"], "state": ["Waiting"]},
                        {"town": ["Alderby"], "jobs town": ["Alderby"]}):
            self.assertEqual(named("r07", "Number of workshops", filters=filters), ("wrong", "filter"), str(filters))

    def test_unknown_name_does_not_hide_a_wrong_period(self):
        self.assertEqual(named("r23", "pieces, by the job's date", period=["2019-01-01", "2020-01-01"]),
                         ("wrong", "period"))

    def test_a_figure_id_alone_counts(self):
        self.assertEqual(named("r32", "hours", figure_id="job-hours"), ("right", ""))
        self.assertEqual(named("r32", "Hours worked on jobs", figure_id="longest-job"), ("wrong", "figure"))

    def test_sections_are_shown_apart_and_unused_ones_do_not_count(self):
        def change(found):
            found["sqlite"]["steps"][5].update(sections_opened=3, sections_opened_unused=70)

        code, said = self.judge(change)
        self.assertEqual(code, 0, said["reasons"])
        result = next(r for r in said["results"] if r["source"] == "sqlite" and r["business"] == "contact")
        self.assertEqual((result["clicks_without_sections"], result["clicks"]), (14, 17))
        self.assertIn("14 admin clicks without sections, 17 with", ac.table(said))

    def test_repairs_steps_clicks_and_update_are_judged(self):
        self.refused(lambda f: f["repairs"]["steps"][8]["failed"].append("x"), "repairs, sqlite: step 8")
        self.refused(lambda f: f["repairs"]["steps"][4].update(clicks=92), "repairs, sqlite: 104 admin clicks")
        self.refused(lambda f: f["repairs"]["update"].pop(), "repairs, sqlite: update: 2 of 3", code=2)

    def test_value_right_after_a_click_is_one_more_line(self):
        def change(found):
            answer = found["repairs"]["rounds"]["on"][1]
            answer.update(at_once="asked", after="right")
            found["repairs"]["rounds"]["on"][2].update(at_once="refused")

        said = self.judge(change)[1]
        result = next(r for r in said["results"] if r["business"] == "repairs")
        with_value = sum(1 for e in REPAIRS["questions"] if REPAIRS["expected"].get(e))
        self.assertEqual(result["value_right"]["on"], with_value - 1)
        self.assertIn(f"repairs | sqlite | on | value right after a click: {with_value - 1} of 40 (information)",
                      ac.table(said))

    def test_mixed_commits_are_refused(self):
        said = self.refused(lambda f: f["sqlserver"].update(commit="b" * 40), "different commits", code=2)
        self.assertEqual(said["results"], [])


if __name__ == "__main__":
    unittest.main()
