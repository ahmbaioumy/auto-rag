#!/usr/bin/env python3
"""LLM tool-loop test. TEST CODE, not product code: stdlib + httpx, no import from the engine.
Invented SQLite DB (made here), 8 read-only tools, the model never writes SQL. Marking is done by code."""
import argparse, datetime as dt, json, os, random, re, sqlite3, statistics, subprocess, sys, time
from pathlib import Path

DAYS = [(dt.date(2026, 12, 1) + dt.timedelta(d)).isoformat() for d in range(7)]
SITES = ["Cairo-East", "Cairo-West", "Giza-East", "Alex-North", "Delta-Central"]
NOTE = ("Incident log 2026-12-07: power outage in the Cairo-East telephony room from 14:00 to 18:00. "
        "6 agents were offline, the queue stayed open, calls waited longer and many were abandoned. "
        "Other sites worked normally. Customer complaints came in about waiting times.")
# measure -> (table, numerator, denominator or None for plain totals, unit)
MEAS = {"calls_offered": ("calls", "sum(offered)", None), "calls_answered": ("calls", "sum(answered)", None),
        "answer_rate": ("calls", "100.0*sum(answered)", "sum(offered)"), "sla_20s": ("calls", "100.0*sum(in20)", "sum(offered)"),
        "nps": ("surveys", "100.0*(sum(score>=9)-sum(score<=6))", "count(*)"), "survey_count": ("surveys", "count(*)", None),
        "avg_score": ("surveys", "sum(score)*1.0", "count(*)")}
MDESC = {"calls_offered": "calls offered (count)", "calls_answered": "calls answered (count)", "answer_rate": "answered / offered, %",
         "sla_20s": "answered within 20 s / offered, %", "nps": "NPS: % promoters (9-10) minus % detractors (0-6)",
         "survey_count": "number of survey answers", "avg_score": "average survey score 0-10"}
SYSTEM = ("You are a data assistant for a call centre. Today is 2026-12-08, yesterday is 2026-12-07. Data covers 2026-12-01 to 2026-12-07 "
          "and 5 sites. Use the tools; never guess or invent a figure; quote figures exactly as the tools return them. "
          "If the question is unclear (which site, which measure) call ask_user. If the data cannot answer it, call finish and say so. "
          "For 'why' questions look at the numbers AND search the documents; say 'contributed' or 'at the same time', never 'caused'. "
          "End every answer with the finish tool.")

def build_db(path):
    Path(path).unlink(missing_ok=True); c = sqlite3.connect(path); r = random.Random(42)
    c.executescript("create table sites(site text primary key,region text);create table calls(site text,day text,slot text,offered int,answered int,in20 int);"
                    "create table surveys(site text,day text,score int,comment text);create table notes(day text,text text);")
    for i, s in enumerate(SITES):
        c.execute("insert into sites values(?,?)", (s, s.split("-")[0]))
        for d in DAYS:
            bad_day = s == "Cairo-East" and d == DAYS[-1]
            for k in range(24):
                slot = f"{8 + k // 2:02d}:{30 * (k % 2):02d}"
                off = int(r.gauss(40 + 8 * i, 4) * (1.3 if 4 <= k <= 17 else 0.8))
                bad = bad_day and "14:00" <= slot < "18:00"
                ans = int(off * (r.uniform(.5, .6) if bad else r.uniform(.92, .97)))
                c.execute("insert into calls values(?,?,?,?,?,?)", (s, d, slot, off, ans, int(ans * (r.uniform(.3, .4) if bad else r.uniform(.86, .92)))))
            for _ in range(40):
                u = r.random()
                sc = (r.randint(0, 6) if u < .5 else r.randint(7, 8) if u < .65 else r.randint(9, 10)) if bad_day else \
                     (r.randint(0, 6) if u < .12 else r.randint(7, 8) if u < .40 else r.randint(9, 10))
                c.execute("insert into surveys values(?,?,?,?)", (s, d, sc, ""))
    c.execute("insert into notes values(?,?)", ("2026-12-07", NOTE)); c.commit(); return c

def agg(c, m, a, b, site=None, by=None):
    tbl, n, d = MEAS[m]; key = {"site": "site", "day": "day", None: "'all'"}[by]
    q = f"select {key},{n},{d or '1'} from {tbl} where day between ? and ?" + (" and site=?" if site else "") + f" group by {key} order by {key}"
    return {k: (num / den if den else None, num, den) for k, num, den in c.execute(q, [a, b] + ([site] if site else []))}

def val(c, m, a, b, site=None):
    v = agg(c, m, a, b, site).get("all"); return None if v is None else round(v[0], 1)

# ---- the 8 tools (read only); a wrong argument returns an ERROR text, never raises ----
T = {  # name: (description, {arg: (type, enum/None)}, required)
 "list_known": ("List measures, sites, breakdown options and the date range.", {}, []),
 "calculate_measure": ("Calculate one measure for a period, optional site.", {"measure": ("string", list(MEAS)), "start": ("string", None), "end": ("string", None), "site": ("string", SITES)}, ["measure", "start", "end"]),
 "compare_periods": ("Compare one measure between period A and period B (optional site).", {"measure": ("string", list(MEAS)), "a_start": ("string", None), "a_end": ("string", None), "b_start": ("string", None), "b_end": ("string", None), "site": ("string", SITES)}, ["measure", "a_start", "a_end", "b_start", "b_end"]),
 "break_down": ("Break one measure down by site or by day.", {"measure": ("string", list(MEAS)), "by": ("string", ["site", "day"]), "start": ("string", None), "end": ("string", None), "site": ("string", SITES)}, ["measure", "by", "start", "end"]),
 "contribution": ("How much each site contributed to the change of a measure between a base period and a period.", {"measure": ("string", list(MEAS)), "start": ("string", None), "end": ("string", None), "base_start": ("string", None), "base_end": ("string", None)}, ["measure", "start", "end", "base_start", "base_end"]),
 "search_documents": ("Search the text notes and incident logs.", {"query": ("string", None)}, ["query"]),
 "ask_user": ("Ask the user a short question back when the request is unclear.", {"question": ("string", None)}, ["question"]),
 "finish": ("Give the final answer with sources.", {"answer": ("string", None), "sources": ("string", None)}, ["answer"]),
}
FAMILY_TOOLS = {n for n in T if n not in ("list_known", "ask_user", "finish")}

def tool_specs():
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": {"type": "object", "properties": {
        a: ({"type": t, "enum": e} if e else {"type": t}) for a, (t, e) in p.items()}, "required": req}}} for n, (d, p, req) in T.items()]

def chk_date(x):
    try: dt.date.fromisoformat(x)
    except Exception: return f"'{x}' is not a date, use YYYY-MM-DD"
    return None if DAYS[0] <= x <= DAYS[-1] else f"'{x}' is outside the data {DAYS[0]}..{DAYS[-1]}"

def run_tool(c, name, a):
    if name not in T: return "ERROR: unknown tool " + str(name)
    if not isinstance(a, dict): return "ERROR: arguments must be an object"
    _, props, req = T[name]
    for k in req:
        if k not in a: return f"ERROR: missing argument '{k}'"
    for k, v in a.items():
        if k not in props: return f"ERROR: unknown argument '{k}'; allowed: {', '.join(props)}"
        if props[k][1] and v not in props[k][1]: return f"ERROR: '{v}' is not valid for '{k}'; use one of {props[k][1]}"
        if k.endswith(("start", "end")) and (e := chk_date(str(v))): return "ERROR: " + e
        if k.endswith("start") and str(v) > str(a.get(k.replace("start", "end"), "9")): return f"ERROR: {k} is after its end"
    if name == "list_known":
        return json.dumps({"measures": MDESC, "sites": SITES, "break_down_by": ["site", "day"], "dates": [DAYS[0], DAYS[-1]], "documents": "incident log / notes"})
    if name == "calculate_measure":
        return json.dumps({"measure": a["measure"], "site": a.get("site", "all"), "period": [a["start"], a["end"]], "value": val(c, a["measure"], a["start"], a["end"], a.get("site"))})
    if name == "compare_periods":
        x, y = val(c, a["measure"], a["a_start"], a["a_end"], a.get("site")), val(c, a["measure"], a["b_start"], a["b_end"], a.get("site"))
        return json.dumps({"measure": a["measure"], "site": a.get("site", "all"), "A": x, "B": y, "change_B_minus_A": None if None in (x, y) else round(y - x, 1)})
    if name == "break_down":
        rows = agg(c, a["measure"], a["start"], a["end"], a.get("site"), a["by"])
        return json.dumps({"measure": a["measure"], "by": a["by"], "rows": {k: round(v[0], 1) for k, v in rows.items() if v[0] is not None}})
    if name == "contribution":
        m = a["measure"]; cur, base = agg(c, m, a["start"], a["end"], None, "site"), agg(c, m, a["base_start"], a["base_end"], None, "site")
        ratio = MEAS[m][2] is not None; tc, tb = sum(v[2] for v in cur.values()), sum(v[2] for v in base.values())
        out = {s: round((cur[s][1] / tc if ratio else cur[s][1]) - (base[s][1] / tb if ratio else base[s][1]), 1) for s in cur if s in base}
        return json.dumps({"measure": m, "overall_change": round(val(c, m, a["start"], a["end"]) - val(c, m, a["base_start"], a["base_end"]), 1), "contribution_by_site": out})
    if name == "search_documents":
        w = set(re.findall(r"[a-z]{4,}", a["query"].lower())); hits = [t for d, t in c.execute("select day,text from notes") if w & set(re.findall(r"[a-z]{4,}", t.lower()))]
        return json.dumps({"results": hits[:3]}) if hits else "No document matches."
    return "OK"

# ---- marking by code ----
NUM = re.compile(r"(?<![\w.\-])-?\d[\d,]*(?:\.\d+)?")
def nums(t):
    t = re.sub(r"(?m)^\s*(?:[-*]|\d+[.)])\s+", "", t or ""); t = re.sub(r"\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2}", " ", t)
    return [float(x.replace(",", "")) for x in NUM.findall(t)]

def near(n, t): return abs(n - t) <= (0.5 if n == int(n) else 0.06)

def mark(q, tr, final, asked, tool_nums, finished):
    known = set(tool_nums) | {20.0} | set(nums(q["q"])) | set(nums(" ".join(m["content"] for m in q.get("prior", []))))
    pool = list(known) + [abs(a - b) for a in tool_nums for b in tool_nums]
    invented = [n for n in nums(final) if not any(near(n, t) or near(abs(n), t) for t in pool)]
    used = {s["tool"] for s in tr if s.get("tool")}
    fam_ok = all(used & set(g) for g in q["fam"])
    low = (final or "").lower()
    facts_ok = all(any(near(abs(n), abs(e)) for n in nums(final)) for e in q["facts"].get("n", [])) and \
        all(any(w.lower() in low for w in grp) for grp in q["facts"].get("w", []))
    kind = q["expect"]
    if kind == "ask": ok, why = asked, "asked back" if asked else "did not ask back"
    elif kind == "refuse":
        ok = (finished or bool(final)) and not invented and any(w in low for w in q["facts"]["w"][0]); why = "said not answerable" if ok else "did not clearly say so"
    else: ok = bool(final) and facts_ok and fam_ok and not asked; why = "facts+tools ok" if ok else f"facts_ok={facts_ok} fam_ok={fam_ok} asked={asked}"
    return {"right": bool(ok and (kind == "ask" or not invented)), "invented": invented, "reason": why, "tools_used": sorted(used)}

def mem_mb():
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq llama-server.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=20).stdout
        return max([int(re.sub(r"\D", "", l.split('","')[-1])) / 1024 for l in out.splitlines() if "llama-server" in l] or [0])
    except Exception: return 0.0

# ---- chat back ends ----
def real_chat(base, model):
    import httpx  # only needed for the real model (the dry run needs no network library)
    cl = httpx.Client(timeout=380)
    def chat(msgs, q, step):
        r = cl.post(base + "/v1/chat/completions", json={"model": model, "messages": msgs, "tools": tool_specs(), "temperature": 0, "max_tokens": 900,
                    "chat_template_kwargs": {"enable_thinking": False}}).json()
        if "choices" not in r: raise RuntimeError(str(r)[:300])
        m = r["choices"][0]["message"]; m["content"] = re.sub(r"<think>.*?</think>", "", m.get("content") or "", flags=re.S).strip()
        tm = r.get("timings") or {}
        return m, tm.get("predicted_n") or r.get("usage", {}).get("completion_tokens", 0), tm.get("predicted_ms")
    return chat

def fake_chat(bad):
    def chat(msgs, q, step):
        tool, args = q["fake"][min(step, len(q["fake"]) - 1)]
        if tool == "finish" and bad: args = dict(args, answer=args["answer"] + " Also 987.6 happened.")
        return {"role": "assistant", "content": None, "tool_calls": [{"id": f"c{step}", "type": "function", "function": {"name": tool, "arguments": json.dumps(args)}}]}, 10, 100.0
    return chat

def run_question(chat, c, q, max_steps=10, limit=360):
    msgs = [{"role": "system", "content": SYSTEM}] + q.get("prior", []) + [{"role": "user", "content": q["q"]}]
    tr, tool_nums, final, asked, finished, t0, ntok, tms, err = [], [], None, False, False, time.time(), 0, 0.0, None
    steps = peak = 0
    try:
        for step in range(max_steps):
            if time.time() - t0 > limit: err = "time limit"; break
            m, n, ms = chat(msgs, q, step); steps += 1; ntok += n or 0; tms += ms or 0; peak = max(peak, mem_mb())
            calls = m.get("tool_calls") or []
            msgs.append({"role": "assistant", "content": m.get("content") or "", **({"tool_calls": calls} if calls else {})})
            if not calls:
                final = m.get("content") or ""; asked = final.strip().endswith("?"); tr.append({"tool": None, "text": final}); break
            for tc in calls:
                f = tc["function"]; name = f["name"]
                try: args = json.loads(f["arguments"]) if isinstance(f["arguments"], str) else f["arguments"]
                except Exception: args = "bad"
                if name == "finish" and isinstance(args, dict) and args.get("answer"): final, finished = str(args["answer"]), True; res = "OK"
                elif name == "ask_user" and isinstance(args, dict) and args.get("question"): final, asked = str(args["question"]), True; res = "OK"
                else: res = run_tool(c, name, args)
                if not res.startswith("ERROR"): tool_nums += nums(res)
                tr.append({"tool": name, "args": args, "result": res}); msgs.append({"role": "tool", "tool_call_id": tc.get("id", "x"), "name": name, "content": res})
            if finished or asked: break
        else: err = "step limit"
    except Exception as e: err = f"error: {e}"
    res = mark(q, tr, final, asked, tool_nums, finished) if err is None or final else {"right": False, "invented": [], "reason": err, "tools_used": []}
    if err: res["right"] = False; res["reason"] += f" ({err})"
    return dict(res, id=q["id"], type=q["type"], steps=steps, seconds=round(time.time() - t0, 1), tokens=ntok, tok_ms=tms, mem_mb=round(peak), final=final, transcript=tr)

def summarize(model, runs):
    types, out = {}, {"model": model, "runs": len(runs)}
    for t in sorted({r["type"] for r in runs}):
        rs = [r for r in runs if r["type"] == t]; ids = sorted({r["id"] for r in rs})
        qr = sum(1 for i in ids if sum(r["right"] for r in rs if r["id"] == i) * 2 > len([r for r in rs if r["id"] == i]))
        types[t] = {"questions": len(ids), "right": qr, "runs_right": f"{sum(r['right'] for r in rs)}/{len(rs)}", "invented_figures": sum(len(r["invented"]) for r in rs)}
    sec = sorted(r["seconds"] for r in runs); tms = sum(r["tok_ms"] for r in runs)
    out.update(by_type=types, right_of_20=sum(v["right"] for v in types.values()), invented_figures=sum(len(r["invented"]) for r in runs),
               steps_mean=round(statistics.mean(r["steps"] for r in runs), 1), seconds_p50=statistics.median(sec), seconds_max=sec[-1],
               tokens_per_second=round(1000 * sum(r["tokens"] for r in runs) / tms, 1) if tms else None, memory_peak_mb=max(r["mem_mb"] for r in runs))
    return out

def table(s):
    l = [f"### {s['model']}: right {s['right_of_20']}/20, invented figures {s['invented_figures']}, s/question p50 {s['seconds_p50']} max {s['seconds_max']}, "
         f"steps {s['steps_mean']}, tok/s {s['tokens_per_second']}, peak memory {s['memory_peak_mb']} MB", "", "| type | questions | right | runs right | invented |", "|---|---|---|---|---|"]
    return "\n".join(l + [f"| {t} | {v['questions']} | {v['right']} | {v['runs_right']} | {v['invented_figures']} |" for t, v in s["by_type"].items()])

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--base", default="http://127.0.0.1:8080"); ap.add_argument("--model", default="model")
    ap.add_argument("--out", default="llm_out"); ap.add_argument("--summary"); ap.add_argument("--fake", action="store_true"); ap.add_argument("--fake-bad", action="store_true")
    ap.add_argument("--only", help="comma list of question ids"); ap.add_argument("--budget-min", type=float, default=0, help="stop starting new questions after this many minutes"); a = ap.parse_args()
    qs = json.loads((Path(__file__).parent / "questions.json").read_text(encoding="utf-8"))
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True); c = build_db(out / "invented.sqlite")
    chat = fake_chat(a.fake_bad) if a.fake else real_chat(a.base, a.model)
    runs, t00 = [], time.time()
    for q in qs:
        if a.only and q["id"] not in a.only.split(","): continue
        for rep in range(3 if q["type"] == "why" else 1):
            if a.budget_min and time.time() - t00 > a.budget_min * 60:
                r = dict(id=q["id"], type=q["type"], right=False, invented=[], reason="not run (time budget)", tools_used=[], steps=0, seconds=0, tokens=0, tok_ms=0, mem_mb=0, final=None, transcript=[], skipped=True)
            else: r = run_question(chat, c, q)
            r["rep"] = rep; runs.append(r)
            print(f"{q['id']} rep{rep} right={r['right']} inv={r['invented']} steps={r['steps']} {r['seconds']}s {r['reason']}", flush=True)
            (out / "transcripts.json").write_text(json.dumps(runs, indent=1, ensure_ascii=False), encoding="utf-8")
    s = summarize(a.model, runs); (out / "result.json").write_text(json.dumps(s, indent=1), encoding="utf-8")
    md = table(s); print(md)
    if a.summary:
        with open(a.summary, "a", encoding="utf-8") as f: f.write(md + "\n\n")
    return 0

if __name__ == "__main__": sys.exit(main())
