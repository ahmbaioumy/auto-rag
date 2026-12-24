"""TEST CODE (not product code): invented SQLite database, named periods, and 8 read-only tools that return RESULT CELLS.
A cell = one figure with measure, scope (site or all), period and kind. The model never writes SQL."""
import datetime as dt, json, random, re, sqlite3
from pathlib import Path

DAYS = [(dt.date(2026, 12, 1) + dt.timedelta(d)).isoformat() for d in range(7)]
SITES = ["Cairo-East", "Cairo-West", "Giza-East", "Alex-North", "Delta-Central"]
TODAY = "2026-12-08"
NOTES = {"main": "Incident log 2026-12-07: power outage in the Cairo-East telephony room from 14:00 to 18:00. 6 agents were offline, the queue stayed open, "
                 "calls waited longer and many were abandoned. Other sites worked normally. Customer complaints came in about waiting times.",
         "tune": "Incident log 2026-12-04: planned software update of the Alex-North telephony system ran from 10:00 to 13:00 and went wrong. 9 agents could not log in, "
                 "calls queued and many were abandoned. Other sites worked normally. SLA and NPS dropped that day."}
PLANT = {"main": ("Cairo-East", DAYS[-1], "14:00", "18:00", 42), "tune": ("Alex-North", "2026-12-04", "10:00", "13:00", 7)}
MEAS = {"calls_offered": ("calls", "sum(offered)", None), "calls_answered": ("calls", "sum(answered)", None),
        "answer_rate": ("calls", "100.0*sum(answered)", "sum(offered)"), "sla_20s": ("calls", "100.0*sum(in20)", "sum(offered)"),
        "nps": ("surveys", "100.0*(sum(score>=9)-sum(score<=6))", "count(*)"), "survey_count": ("surveys", "count(*)", None),
        "avg_score": ("surveys", "sum(score)*1.0", "count(*)")}
MDESC = {"calls_offered": "calls offered (count)", "calls_answered": "calls answered (count)", "answer_rate": "answered / offered, %",
         "sla_20s": "answered within 20 s / offered, %", "nps": "NPS: % promoters (9-10) minus % detractors (0-6)",
         "survey_count": "number of survey answers", "avg_score": "average survey score 0-10"}
LABEL = {"calls_offered": "calls offered", "calls_answered": "calls answered", "answer_rate": "answer rate", "sla_20s": "SLA (answered within 20 s)",
         "nps": "NPS", "survey_count": "survey answers", "avg_score": "average survey score"}
UNIT = {"calls_offered": "calls", "calls_answered": "calls", "answer_rate": "%", "sla_20s": "%", "nps": "points", "survey_count": "answers", "avg_score": "points"}

def build_db(path, kind="main"):
    site_p, day_p, t0, t1, seed = PLANT[kind]
    Path(path).unlink(missing_ok=True); c = sqlite3.connect(path); r = random.Random(seed)
    c.executescript("create table sites(site text primary key,region text);create table calls(site text,day text,slot text,offered int,answered int,in20 int);"
                    "create table surveys(site text,day text,score int,comment text);create table notes(day text,text text);")
    for i, s in enumerate(SITES):
        c.execute("insert into sites values(?,?)", (s, s.split("-")[0]))
        for d in DAYS:
            bad_day = s == site_p and d == day_p
            for k in range(24):
                slot = f"{8 + k // 2:02d}:{30 * (k % 2):02d}"
                off = int(r.gauss(40 + 8 * i, 4) * (1.3 if 4 <= k <= 17 else 0.8))
                bad = bad_day and t0 <= slot < t1
                ans = int(off * (r.uniform(.5, .6) if bad else r.uniform(.92, .97)))
                c.execute("insert into calls values(?,?,?,?,?,?)", (s, d, slot, off, ans, int(ans * (r.uniform(.3, .4) if bad else r.uniform(.86, .92)))))
            for _ in range(40):
                u = r.random()
                sc = (r.randint(0, 6) if u < .5 else r.randint(7, 8) if u < .65 else r.randint(9, 10)) if bad_day else \
                     (r.randint(0, 6) if u < .12 else r.randint(7, 8) if u < .40 else r.randint(9, 10))
                c.execute("insert into surveys values(?,?,?,?)", (s, d, sc, ""))
    c.execute("insert into notes values(?,?)", (day_p, NOTES[kind])); c.commit(); return c

def agg(c, m, a, b, site=None, by=None):
    tbl, n, d = MEAS[m]; key = {"site": "site", "day": "day", None: "'all'"}[by]
    q = f"select {key},{n},{d or '1'} from {tbl} where day between ? and ?" + (" and site=?" if site else "") + f" group by {key} order by {key}"
    return {k: (num / den if den else None, num, den) for k, num, den in c.execute(q, [a, b] + ([site] if site else []))}

def val(c, m, a, b, site=None):
    v = agg(c, m, a, b, site).get("all"); return None if v is None else round(v[0], 1)

def days(a, b):
    x, y = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
    return [(x + dt.timedelta(i)).isoformat() for i in range((y - x).days + 1)]

def pp(a, b): return a if a == b else f"{a}..{b}"

def cell(m, site, a, b, v, kind="value", period=None, ds=None):
    return {"measure": m, "site": site or "all", "a": a, "b": b, "value": v, "kind": kind, "days": ds or days(a, b),
            "period": period or (a if a == b else f"{a}..{b}")}

# ---- named periods (variant 2): resolved by code against TODAY ----
NAMED = {"yesterday": (DAYS[-1], DAYS[-1]), "day_before_yesterday": (DAYS[-2], DAYS[-2]), "last_7_days": (DAYS[0], DAYS[-1]), "today": (TODAY, TODAY)}
def resolve_period(p, other=None):
    """-> (a, b) or 'ERROR: ...'. 'same_period_before' = the period of equal length right before `other`."""
    p = re.sub(r"[\s-]+", "_", str(p).strip().lower()); p = re.sub(r"^the_", "", p)
    p = {"day_before": "day_before_yesterday", "previous_day": "day_before_yesterday", "last_week": "last_7_days", "past_week": "last_7_days", "this_week": "last_7_days", "week": "last_7_days", "past_7_days": "last_7_days"}.get(p, p)
    if p == "same_period_before":
        if not other: return "ERROR: 'same_period_before' needs another period"
        n = len(days(*other)); a = (dt.date.fromisoformat(other[0]) - dt.timedelta(n)).isoformat(); r = (a, (dt.date.fromisoformat(other[0]) - dt.timedelta(1)).isoformat())
    elif p in NAMED: r = NAMED[p]
    else:
        m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:\.\.(\d{4}-\d{2}-\d{2}))?", p)
        if not m: return f"ERROR: unknown period '{p}'; use {list(NAMED)}, 'same_period_before', YYYY-MM-DD or YYYY-MM-DD..YYYY-MM-DD"
        r = (m[1], m[2] or m[1])
        try: dt.date.fromisoformat(r[0]); dt.date.fromisoformat(r[1])
        except ValueError: return f"ERROR: '{p}' is not a valid date"
    if r[0] > r[1]: return "ERROR: period start is after its end"
    if r[0] < DAYS[0] or r[1] > DAYS[-1]: return f"ERROR: no data for {r[0]}..{r[1]} (data covers {DAYS[0]}..{DAYS[-1]}, today is {TODAY})"
    return r

# ---- tool specs: variant 1 takes start/end dates, variant 2 takes (named) periods ----
def _t(desc, props, req): return (desc, props, req)
M, S, B = ("string", list(MEAS)), ("string", SITES), ("string", ["site", "day"])
P = ("string", None)
T1 = {"list_known": _t("List measures, sites, breakdown options and the date range.", {}, []),
 "calculate_measure": _t("Calculate one measure for a period, optional site.", {"measure": M, "start": P, "end": P, "site": S}, ["measure", "start", "end"]),
 "compare_periods": _t("Compare one measure between period A and period B (optional site).", {"measure": M, "a_start": P, "a_end": P, "b_start": P, "b_end": P, "site": S}, ["measure", "a_start", "a_end", "b_start", "b_end"]),
 "break_down": _t("Break one measure down by site or by day.", {"measure": M, "by": B, "start": P, "end": P, "site": S}, ["measure", "by", "start", "end"]),
 "contribution": _t("How much each site contributed to the change of a measure between a base period and a period.", {"measure": M, "start": P, "end": P, "base_start": P, "base_end": P}, ["measure", "start", "end", "base_start", "base_end"]),
 "search_documents": _t("Search the text notes and incident logs.", {"query": P}, ["query"]),
 "ask_user": _t("Ask the user a short question back when the request is unclear.", {"question": P}, ["question"]),
 "finish": _t("Give the final answer with sources.", {"answer": P, "sources": P}, ["answer"])}
PER = "Period: yesterday, day_before_yesterday, last_7_days, YYYY-MM-DD or YYYY-MM-DD..YYYY-MM-DD"
T2 = {"list_known": T1["list_known"],
 "calculate_measure": _t("Calculate one measure for a period, optional site. " + PER, {"measure": M, "period": P, "site": S}, ["measure", "period"]),
 "compare_periods": _t("Compare a measure between period_a and period_b (must not overlap; period_b may be same_period_before). " + PER, {"measure": M, "period_a": P, "period_b": P, "site": S}, ["measure", "period_a", "period_b"]),
 "break_down": _t("Break a measure down by site or by day. " + PER, {"measure": M, "by": B, "period": P, "site": S}, ["measure", "by", "period"]),
 "contribution": _t("Contribution of each site to the change of a measure between base_period and period (must not overlap; base_period may be same_period_before). " + PER, {"measure": M, "period": P, "base_period": P}, ["measure", "period", "base_period"]),
 "search_documents": T1["search_documents"], "ask_user": T1["ask_user"],
 "finish": _t("Give the final answer. Write NO digits: refer to figures as {r3.2} (call 3, cell 2); code inserts measure, scope, period and value.", {"answer": P, "sources": P}, ["answer"])}

def tool_specs(T):
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": {"type": "object", "properties": {
        a: ({"type": t, "enum": e} if e else {"type": t}) for a, (t, e) in p.items()}, "required": req}}} for n, (d, p, req) in T.items()]

def _chk(T, name, a):
    if name not in T: return "ERROR: unknown tool " + str(name)
    if not isinstance(a, dict): return "ERROR: arguments must be an object"
    _, props, req = T[name]
    for k in req:
        if k not in a: return f"ERROR: missing argument '{k}'"
    for k, v in a.items():
        if k not in props: return f"ERROR: unknown argument '{k}'; allowed: {', '.join(props)}"
        if props[k][1] and v not in props[k][1]: return f"ERROR: '{v}' is not valid for '{k}'; use one of {props[k][1]}"
    return None

def exec_tool(c, name, a, variant=1):
    """-> (payload dict | 'ERROR..' str, cells, note). Variant 2 resolves named periods and rejects overlapping periods."""
    T = T1 if variant == 1 else T2
    if (e := _chk(T, name, a)): return e, [], ""
    note = ""
    if variant == 2 and name != "search_documents" and name not in ("list_known", "ask_user", "finish"):
        a = dict(a); pa = {"calculate_measure": ["period"], "break_down": ["period"], "compare_periods": ["period_a", "period_b"], "contribution": ["period", "base_period"]}[name]
        r1 = resolve_period(a[pa[0]]);
        if isinstance(r1, str): return r1, [], ""
        if len(pa) == 2:
            r2 = resolve_period(a[pa[1]], r1 if pa[1] != "period" else None)
            if isinstance(r2, str): return r2, [], ""
            if r1[0] <= r2[1] and r2[0] <= r1[1]: return "ERROR: the two periods overlap; compare periods that do not overlap", [], ""
            if len(days(*r1)) != len(days(*r2)): note = f"note: the periods have different lengths ({len(days(*r1))} vs {len(days(*r2))} days)"
        else: r2 = None
        if name == "compare_periods": a.update(a_start=r1[0], a_end=r1[1], b_start=r2[0], b_end=r2[1])
        elif name == "contribution": a.update(start=r1[0], end=r1[1], base_start=r2[0], base_end=r2[1])
        else: a.update(start=r1[0], end=r1[1])
    else:
        for k, v in a.items():
            if k.endswith(("start", "end")):
                try: dt.date.fromisoformat(str(v))
                except Exception: return f"ERROR: '{v}' is not a date, use YYYY-MM-DD", [], ""
                if not DAYS[0] <= str(v) <= DAYS[-1]: return f"ERROR: '{v}' is outside the data {DAYS[0]}..{DAYS[-1]}", [], ""
        for k in a:
            if k.endswith("start") and str(a[k]) > str(a.get(k.replace("start", "end"), "9")): return f"ERROR: {k} is after its end", [], ""
    if name == "list_known": return {"measures": MDESC, "sites": SITES, "break_down_by": ["site", "day"], "dates": [DAYS[0], DAYS[-1]], "documents": "incident log / notes"}, [], ""
    if name == "calculate_measure":
        v = val(c, a["measure"], a["start"], a["end"], a.get("site"))
        return {"measure": a["measure"], "site": a.get("site", "all"), "period": [a["start"], a["end"]], "value": v}, [cell(a["measure"], a.get("site"), a["start"], a["end"], v)], note
    if name == "compare_periods":
        m, s = a["measure"], a.get("site"); x, y = val(c, m, a["a_start"], a["a_end"], s), val(c, m, a["b_start"], a["b_end"], s)
        ds = days(a["a_start"], a["a_end"]) + days(a["b_start"], a["b_end"]); ch = None if None in (x, y) else round(y - x, 1)
        return {"measure": m, "site": s or "all", "A": x, "B": y, "change_B_minus_A": ch}, [cell(m, s, a["a_start"], a["a_end"], x), cell(m, s, a["b_start"], a["b_end"], y),
               cell(m, s, a["a_start"], a["b_end"], ch, "change", f"{pp(a['a_start'], a['a_end'])} vs {pp(a['b_start'], a['b_end'])} (B minus A)", ds)], note
    if name == "break_down":
        rows = agg(c, a["measure"], a["start"], a["end"], a.get("site"), a["by"]); rows = {k: round(v[0], 1) for k, v in rows.items() if v[0] is not None}
        cs = [cell(a["measure"], k if a["by"] == "site" else a.get("site"), *( (a["start"], a["end"]) if a["by"] == "site" else (k, k)), v) for k, v in rows.items()]
        return {"measure": a["measure"], "by": a["by"], "rows": rows}, cs, note
    if name == "contribution":
        m = a["measure"]; cur, base = agg(c, m, a["start"], a["end"], None, "site"), agg(c, m, a["base_start"], a["base_end"], None, "site")
        ratio = MEAS[m][2] is not None; tc, tb = sum(v[2] for v in cur.values()), sum(v[2] for v in base.values())
        out = {s: round((cur[s][1] / tc if ratio else cur[s][1]) - (base[s][1] / tb if ratio else base[s][1]), 1) for s in cur if s in base}
        oc = round(val(c, m, a["start"], a["end"]) - val(c, m, a["base_start"], a["base_end"]), 1); ds = days(a["base_start"], a["base_end"]) + days(a["start"], a["end"])
        pr = f"{pp(a['base_start'], a['base_end'])} to {pp(a['start'], a['end'])}"
        return {"measure": m, "overall_change": oc, "contribution_by_site": out}, [cell(m, None, a["base_start"], a["end"], oc, "overall_change", pr, ds)] + \
               [cell(m, s, a["base_start"], a["end"], v, "contrib", pr, ds) for s, v in out.items()], note
    if name == "search_documents":   # words match on their first 4 letters (drop = dropped); a date or 'yesterday' in the query matches the note of that day
        q = a["query"].lower(); stem = lambda t: {x[:4] for x in re.findall(r"[a-z]{4,}", t.lower())}; qd = set(re.findall(r"\d{4}-\d{2}-\d{2}", q)) | ({DAYS[-1]} if "yesterday" in q else set())
        hits = [t for d, t in c.execute("select day,text from notes") if stem(q) & stem(t) or d in qd]
        return ({"results": hits[:3]} if hits else "No document matches."), [], ""
    return "OK", [], ""

def fmt(v, m):
    return "no data" if v is None else (str(int(round(v))) if UNIT[m] in ("calls", "answers") else f"{v:.1f}")

def statement(cl):
    lab = LABEL[cl["measure"]]; lab = {"change": f"change of {lab}", "overall_change": f"overall change of {lab}", "contrib": f"contribution to the change of {lab}"}.get(cl["kind"], lab)
    return f"{lab}, {'all sites' if cl['site'] == 'all' else cl['site']}, {cl['period']}: {fmt(cl['value'], cl['measure'])} {UNIT[cl['measure']]}".replace(": no data points", ": no data")

def cell_lines(cells, call):
    return "\n".join(f"r{call}.{i} | {statement(cl).replace(', ', ' | ', 2).replace(': ', ' | ', 1)}" for i, cl in enumerate(cells, 1))
