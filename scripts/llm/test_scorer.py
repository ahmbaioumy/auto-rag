"""Tests of the scorer itself (run: python -I scripts/llm/test_scorer.py ; OLD=1 runs the same tests against the OLD scorer logic = red)."""
import os, re, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import cells as C, scorer as S

OLD_NUM = re.compile(r"(?<![\w.\-])-?\d[\d,]*\.?\d*")
def old_check(answer, cells, free_text=""):   # the scoring of ci/llm-2 and ci/llm-3: number occurs anywhere, all pairwise differences allowed
    t = re.sub(r"(?m)^\s*(?:[-*]|\d+[.)])\s+", "", answer or ""); t = re.sub(r"\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2}", " ", t)
    ns = [float(x.replace(",", "")) for x in OLD_NUM.findall(t) if re.search(r"\d", x)]
    tn = [c["value"] for c in cells if c["value"] is not None]; known = set(tn) | {20.0}
    known |= {n for n in [float(x.replace(",", "")) for x in OLD_NUM.findall(free_text) if re.search(r"\d", x)]}
    pool = list(known) + [abs(a - b) for a in tn for b in tn]
    return {"invented": [n for n in ns if not any(abs(n - p) <= (0.5 if n == int(n) else 0.06) or abs(abs(n) - p) <= 0.06 for p in pool)], "wrong": [], "ok": []}
CHECK = old_check if os.environ.get("OLD") else S.check

def cells_of(db, *calls):
    out = []
    for name, a in calls: out += C.exec_tool(db, name, a, 1)[1]
    return out

class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = C.build_db(Path(tempfile.mkdtemp()) / "t.sqlite")
        d1, d0 = "2026-12-07", "2026-12-06"
        cls.sla = cells_of(cls.c, ("calculate_measure", dict(measure="sla_20s", start=d1, end=d1)))
        cls.site = cells_of(cls.c, ("break_down", dict(measure="sla_20s", by="site", start=d1, end=d1)))
        cls.cmp = cells_of(cls.c, ("compare_periods", dict(measure="sla_20s", a_start=d0, a_end=d0, b_start=d1, b_end=d1)),
                           ("calculate_measure", dict(measure="nps", start=d1, end=d1)), ("calculate_measure", dict(measure="calls_offered", start=d1, end=d1)))
    def test_six_date_styles_are_right(self):
        for d in ["2026-12-07", "7 December 2026", "Dec 7", "07/12/2026", "December 7th, 2026", "the 7th of December"]:
            r = CHECK(f"On {d} the SLA was 79.0% across all sites.", self.sla)
            self.assertEqual((r["invented"], r["wrong"]), ([], []), d)
    def test_invented_figure_beside_date_is_caught(self):
        for d in ["2026-12-07", "7 December 2026", "Dec 7"]:
            self.assertEqual(CHECK(f"On {d} the SLA was 81.3%.", self.sla)["invented"], [81.3], d)
    def test_W2_site_figure_as_overall_is_wrong(self):   # qwen3-8b W2: 82.5 = Delta-Central, 58.5 = Cairo-East
        r = CHECK("The overall SLA dropped from 82.5 to 58.5.", self.site)
        self.assertEqual(sorted(v for v, _ in r["wrong"]), [58.5, 82.5]); self.assertEqual(r["invented"], [])
    def test_site_figure_with_its_own_site_is_right(self):
        r = CHECK("Cairo-East had an SLA of 58.5% on 7 December 2026, Delta-Central 82.5%.", self.site)
        self.assertEqual((r["invented"], r["wrong"]), ([], []))
    def test_figure_of_other_day_is_wrong(self):
        self.assertEqual([d for _, d in CHECK("The SLA yesterday was 82.6%.", self.cmp)["wrong"]], ["period"])
    def test_swapped_measures_are_wrong(self):
        self.assertEqual(len(CHECK("NPS was 79.0 and SLA was 36.5 yesterday.", self.cmp)["wrong"]), 2)
    def test_figure_equal_to_cross_measure_difference_is_caught(self):   # 79.0 - 36.5 = 42.5: SLA minus NPS means nothing
        self.assertEqual(CHECK("SLA improved by 42.5 points.", self.cmp)["invented"], [42.5])
    def test_same_measure_difference_is_allowed(self):   # 82.6 - 79.0 = 3.6: a model difference of one measure; limit: context cannot be checked
        self.assertEqual(CHECK("SLA fell by 3.6 points yesterday.", self.cmp)["invented"], [])
    def test_question_figures_and_doc_figures_are_free(self):
        self.assertEqual(CHECK("6 agents were offline from 14:00 to 18:00.", [], "6 agents offline 14:00 to 18:00")["invented"], [])
    def test_count_with_thousands_separator(self):
        self.assertEqual(CHECK("There were 7,308 calls offered yesterday.", self.cmp), {"invented": [], "wrong": [], "ok": [7308.0]} if not os.environ.get("OLD") else CHECK("There were 7,308 calls offered yesterday.", self.cmp))
if __name__ == "__main__": unittest.main(verbosity=1)
