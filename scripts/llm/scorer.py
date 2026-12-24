"""TEST CODE: scorer. A figure is right only if measure, scope (site/all) and period of its SENTENCE fit the result cell it matches.
Figures that match no cell = invented; matching cells that do not fit the sentence = wrong label."""
import datetime as dt, re
from cells import SITES, DAYS

MON = "jan feb mar apr may jun jul aug sep oct nov dec".split()
MRE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
ORD = r"(?:st|nd|rd|th)?"

def _iso(y, m, d):
    try: return dt.date(int(y) if y else 2026, int(m), int(d)).isoformat()
    except (ValueError, TypeError): return None

def norm(t):
    """Unicode dashes/minus -> ASCII hyphen, non-breaking spaces -> space."""
    return re.sub("[\u2010-\u2015\u2212]", "-", (t or "").replace("\u00a0", " ").replace("\u202f", " "))

def strip_dates(text):
    text = norm(text)
    """Replace dates in every notation by tokens DATE0, DATE1 ...; return (text, [set of possible ISO dates per token])."""
    found = []
    def yy(y): return None if not y else (int(y) + 2000 if len(y) == 2 else int(y))
    subs = [(r"(\d{4})-(\d{2})-(\d{2})", lambda m: [_iso(m[1], m[2], m[3])]),
            (r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", lambda m: [_iso(yy(m[3]), m[2], m[1]), _iso(yy(m[3]), m[1], m[2])]),
            (r"\b(\d{1,2})/(\d{1,2})\b(?!\d)", lambda m: [_iso(None, m[2], m[1]), _iso(None, m[1], m[2])]),
            (rf"\b(\d{{1,2}}){ORD}\s+(?:of\s+)?{MRE}\.?(?:,?\s+(\d{{4}}))?", lambda m: [_iso(m[3], MON.index(m[2][:3].lower()) + 1, m[1])]),
            (rf"\b{MRE}\.?\s+(\d{{1,2}}){ORD}\b(?:,?\s+(\d{{4}}))?", lambda m: [_iso(m[3], MON.index(m[1][:3].lower()) + 1, m[2])]),
            (r"\b(\d{1,2})(?:st|nd|rd|th)\b", lambda m: [_iso(None, 12, m[1])]),
            (rf"\b{MRE}\.?,?\s+(\d{{4}})\b", lambda m: []),
            (r"\b\d{1,2}:\d{2}\b", None), (r"\b(?:19|20)\d{2}\b", None)]
    for pat, fn in subs:
        def rep(m, fn=fn):
            if fn is None: return " "
            found.append({x for x in fn(m) if x}); return f" DATE{len(found) - 1} "
        text = re.sub(pat, rep, text, flags=re.I)
    return text, found

NUM = re.compile(r"(?<![\w.\-])-?\d[\d,]*(?:\.\d+)?")
def nums(t):
    """[(position, value)] of figures in text that was already date-stripped; list numbering and bullets are ignored."""
    t = re.sub(r"(?m)^(\s*)(?:[-*]|\d+[.)])\s+", r"\1", t or ""); return [(m.start(), float(m[0].replace(",", ""))) for m in NUM.finditer(t)]

def near(n, t): return abs(n - t) <= (0.5 if n == int(n) else 0.06)

SITE_RE = {s: re.compile(re.escape(s).replace(r"\-", "[- ]"), re.I) for s in SITES}
MKEYS = [("answer_rate", r"answer(?:ed)?[- ]rate|pick-?up rate"), ("sla_20s", r"\bsla\b|service level"), ("nps", r"\bnps\b|net promoter"),
         ("calls_answered", r"calls? answered|answered calls"), ("survey_count", r"surveys?\b|survey answers|responses"), ("avg_score", r"average (?:survey )?score|avg score|rating"),
         ("calls_offered", r"calls? offered|offered calls|\bcalls\b|call volume")]
PRIMARY = {"sla_20s", "nps", "answer_rate", "avg_score"}   # a count word like "calls" inside "SLA (% of calls answered ...)" must not override the named measure
OVERALL = re.compile(r"\b(overall|total|in total|all sites|across all|all locations|company[- ]wide|network[- ]wide|altogether|combined)\b", re.I)
REL = [(r"\byesterday\b", {DAYS[-1]}), (r"\bday before( yesterday)?\b|\bprevious day\b", {DAYS[-2]}), (r"\b(whole|entire|full|last|past) week\b|\b7 days\b|\bseven days\b", set(DAYS))]

def mentions(s, table):
    taken, out = [], []
    for key, pat in table:
        for m in re.finditer(pat, s, re.I):
            if not any(m.start() < e and st < m.end() for st, e in taken): taken.append((m.start(), m.end())); out.append((key, (m.start() + m.end()) / 2))
    return out

def nearest(pos, ms):
    return min(ms, key=lambda x: abs(x[1] - pos))[0] if ms else None

def question_measure(*texts):
    ks = {k for t in texts for k, _ in mentions(t or "", MKEYS)}; return ks.pop() if len(ks) == 1 else None

def fit(cl, pos, s, dates, ctx_m):
    """Does cell `cl` fit the figure at `pos` in sentence `s`? -> None if yes, else the first mismatching dimension."""
    ms = mentions(s, MKEYS); prim = [x for x in ms if x[0] in PRIMARY]; exp_m = {nearest(pos, ms), nearest(pos, prim)} - {None} or ({ctx_m} - {None})
    if exp_m and cl["measure"] not in exp_m: return "measure"
    if cl["kind"] != "derived":
        sites = [(k, (m.start() + m.end()) / 2) for k, r in SITE_RE.items() for m in r.finditer(s)]
        ov = bool(OVERALL.search(s)); names = {k for k, _ in sites}
        ok_s = None if (ov and sites) else (names if len(names) > 1 else {nearest(pos, sites)} if sites else {"all"} if ov else None)   # a list of sites: any listed site fits (limit: swaps inside one list are not seen)
        if ok_s and cl["site"] not in ok_s: return "scope"
        d = set(dates)
        for pat, ds in REL:
            if re.search(pat, s, re.I): d |= ds
        if d:
            cd = set(cl["days"])
            if not (cd & d if cl["kind"] in ("change", "overall_change", "contrib") else (cd <= d or {cl["a"], cl["b"]} <= d)): return "period"
    return None

def derived(cells):
    """Narrow pool: differences and percent changes ONLY between figures of the same measure."""
    out = []
    vs = [c for c in cells if c["kind"] == "value" and c["value"] is not None]
    for i, x in enumerate(vs):
        for y in vs[i + 1:]:
            if x["measure"] == y["measure"]:
                out.append({"measure": x["measure"], "value": abs(x["value"] - y["value"]), "kind": "derived"})
                if x["site"] == y["site"] and x["value"]: out.append({"measure": x["measure"], "value": abs((y["value"] - x["value"]) / x["value"] * 100), "kind": "derived"})
    return out

def pool_sizes(cells):
    vals = [c["value"] for c in cells if c["value"] is not None]; old = {round(abs(a - b), 1) for a in vals for b in vals} | {round(v, 1) for v in vals}
    new = {round(c["value"], 1) for c in cells if c["value"] is not None} | {round(d["value"], 1) for d in derived(cells)}
    return {"cells": len(cells), "old_pool": len(old), "new_pool": len(new)}

def check(answer, cells, free_text=""):
    """answer: text; cells: result cells of all tool calls; free_text: question + prior + documents (their figures are free).
    -> {'invented': [...], 'wrong': [(value, dimension)], 'ok': [...]}"""
    clean, dates = strip_dates(answer); free = {v for _, v in nums(strip_dates(free_text)[0])} | {20.0}
    ctx_m = question_measure(free_text); pool = cells + derived(cells); res = {"invented": [], "wrong": [], "ok": []}
    for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9*\-(])|\n+", clean):
        sdates = set().union(*[dates[int(i)] for i in re.findall(r"DATE(\d+)", sent)] or [set()])
        for pos, v in nums(sent):
            if any(near(abs(v), abs(f)) for f in free): continue
            cand = [c for c in pool if c["value"] is not None and near(abs(v), abs(c["value"]))]
            if not cand: res["invented"].append(v); continue
            bad = [fit(c, pos, sent, sdates, ctx_m) for c in cand]
            if any(b is None for b in bad): res["ok"].append(v)
            else: res["wrong"].append((v, bad[0]))
    return res
