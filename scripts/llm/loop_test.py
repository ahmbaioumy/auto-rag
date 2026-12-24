#!/usr/bin/env python3
"""LLM tool-loop test. TEST CODE, not product code: stdlib + httpx, no import from the engine.
Variant 1: model writes the answer, scorer checks measure/site/period of every figure. Variant 2 (LOOP-SPEC): model writes {r3.2} references only."""
import argparse, json, re, statistics, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import cells as C, scorer as S

BASE = ("You are a data assistant for a call centre. Today is 2026-12-08, yesterday is 2026-12-07. Data covers 2026-12-01 to 2026-12-07 and 5 sites. "
        "Use the tools; never guess or invent a figure. If the data cannot answer the question, call finish and say plainly that it is not in the data. "
        "For 'why' questions look at the numbers AND search the documents; say 'contributed' or 'at the same time', never 'caused'. End every answer with the finish tool. Keep the answer short: two or three sentences, no tables, no list of every site.")
RULES = {"A": " If the question names no site, use all sites, say so in the answer ('I assumed all sites') and start. Ask the user (ask_user) only if two readings give different answers and no sensible default exists, e.g. a name that fits two sites, or no measure or no period is named at all.",
         "B": " No site named = all sites; state this assumption in the answer. Use ask_user only when the request can mean two different things with different answers and no default is sensible (a site name that matches two sites; the measure or the comparison missing).",
         "C": " If the question names no site, use all sites, say so in the answer and start. Ask the user only if two readings give different answers and no sensible default exists. Examples: 'What was the NPS on 2 December?' -> all sites, answer. 'How are we doing?' -> ask (no measure, no period)."}
DEFAULT_RULE = "A"
V1 = " Quote figures exactly as the tools return them and give each figure its measure, site and period."
V2 = (" Tools return result lines with ids like r3.2. In finish write NO digits and no number words: refer to figures as {r3.2}; the system inserts measure, site, period and value. "
      "Say 'overall' only for figures of all sites and name a site only for figures of that site. Write periods in words (yesterday, the day before). "
      "Differences and shares must come from a tool (compare_periods, contribution), never from your own calculation.")
NOT_RE = re.compile(r"not (?:in|part of) the data|not available|no data|no information|cannot be (?:answered|determined)|can't|cannot|unable|not possible|don't have|do not have|"
                    r"(?:does|do|did) not (?:include|track|contain|have|provide|record|store|hold|cover|show)|doesn't|not (?:tracked|included|recorded|stored|contained|covered|provided)|isn't (?:in|available|tracked|recorded)", re.I)
WHY_RE = re.compile(r"\b(why|reason|cause|explain|explains|explanation)\b", re.I)
DOWN = re.compile(r"\b(fell|fall|dropped|drop|decreased|declined|lower|down|worse|decline|dip)\b", re.I); UP = re.compile(r"\b(rose|rise|increased|higher|up|improved|grew|increase|better)\b", re.I)
WORDNUM = re.compile(r"\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|hundred|thousand|million|dozen|half)\b", re.I)
REF = re.compile(r"\{(r\d+\.\d+)\}")

def is_ask(text):
    """A plain-text reply is an ask-back only if it ends with a question and holds no figure and no 'not in the data' statement."""
    t = (text or "").strip(); return t.endswith("?") and not S.nums(S.strip_dates(t)[0]) and not NOT_RE.search(t)

def mem_mb():
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq llama-server.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=20).stdout
        return max([int(re.sub(r"\D", "", l.split('","')[-1])) / 1024 for l in out.splitlines() if "llama-server" in l] or [0])
    except Exception: return 0.0

# ---------------- chat back ends: return (message, timings) ----------------
def real_chat(cfg):
    import httpx  # only needed for the real model (the dry run needs no network library)
    cl = httpx.Client(timeout=380); T = C.T1 if cfg.variant == 1 else C.T2
    def chat(msgs, q, step, think=None):
        think = cfg.think if think is None else think
        kw = {"enable_thinking": think != "off"}
        if cfg.model.startswith("gpt-oss"): kw = {"reasoning_effort": "high" if think == "high" else "low"}
        body = {"model": cfg.model, "messages": msgs, "tools": C.tool_specs(T), "temperature": 0, "cache_prompt": True, "chat_template_kwargs": kw,
                "max_tokens": cfg.max_tokens + (cfg.think_budget if think != "off" else 0)}
        r = cl.post(cfg.base + "/v1/chat/completions", json=body).json()
        if "choices" not in r: raise RuntimeError(str(r)[:300])
        ch = r["choices"][0]; m = ch["message"]; raw = m.get("content") or ""
        th = (m.get("reasoning_content") or "") + "".join(re.findall(r"<think>(.*?)</think>", raw, flags=re.S))
        m["content"] = re.sub(r"<think>.*?(</think>|$)", "", raw, flags=re.S).strip(); tm = dict(r.get("timings") or {}); tm["thinking_chars"] = len(th); tm["thinking"] = th
        tm["finish"] = ch.get("finish_reason"); tm.setdefault("predicted_n", r.get("usage", {}).get("completion_tokens", 0))
        if think != "off" and not m["content"] and not m.get("tool_calls") and ch.get("finish_reason") == "length":   # budget used up inside the thinking: answer without more thinking
            m2, tm2 = chat(msgs, q, step, "off"); tm2["think_cut"] = 1; tm2["thinking"] = th; tm2["thinking_chars"] = len(th)
            for k in ("prompt_n", "prompt_ms", "predicted_n", "predicted_ms"): tm2[k] = (tm2.get(k) or 0) + (tm.get(k) or 0)
            return m2, tm2
        return m, tm
    return chat

def fake_chat(bad):
    def chat(msgs, q, step, think=None):
        tool, args = q["fake"][min(step, len(q["fake"]) - 1)]
        if tool == "finish" and bad: args = dict(args, answer=args["answer"] + " Also 987.6 happened.")
        return {"role": "assistant", "content": None, "tool_calls": [{"id": f"c{step}", "type": "function", "function": {"name": tool, "arguments": json.dumps(args)}}]}, \
               {"prompt_n": 50, "prompt_ms": 50.0, "cache_n": 0, "predicted_n": 10, "predicted_ms": 100.0}
    return chat

# ---------------- variant 2: references, claims, one correction ----------------
def sentence_checks(text, refcells, ctx_m, free):
    """Returns a list of violations for an answer written with {rN.M} references."""
    bad = []; plain = REF.sub(" ", text); clean, _ = S.strip_dates(plain)
    for _, v in S.nums(clean):
        if not any(S.near(abs(v), abs(f)) for f in free): bad.append(f"digit/figure '{v:g}' written outside a reference")
    if WORDNUM.search(clean): bad.append(f"number word '{WORDNUM.search(clean)[0]}' outside a reference")
    for sent in re.split(r"(?<=[.!?])\s+|\n+", text):
        ids = REF.findall(sent)
        for rid in ids:
            if rid not in refcells: bad.append(f"unknown reference {{{rid}}}")
        cs = [refcells[i] for i in ids if i in refcells]
        if not cs: continue
        s2 = REF.sub("#", sent); s2, dates = S.strip_dates(s2); sd = set().union(*[dates[int(i)] for i in re.findall(r"DATE(\d+)", s2)] or [set()])
        pos = [m.start() for m in re.finditer("#", s2)]
        for p, rid in zip(pos, ids):
            if rid in refcells and (d := S.fit(refcells[rid], p, s2, sd, ctx_m)): bad.append(f"{{{rid}}} does not fit the sentence: wrong {d}")
        dn, up = DOWN.search(s2), UP.search(s2)
        if dn or up:
            ch = [c for c in cs if c["kind"] in ("change", "overall_change", "contrib")]; vs = sorted([c for c in cs if c["kind"] == "value"], key=lambda c: c["a"])
            sign = [(c["value"] or 0) for c in ch] or ([vs[-1]["value"] - vs[0]["value"]] if len(vs) > 1 and len({(c["measure"], c["site"]) for c in vs}) == 1 else None)
            if sign is None: bad.append("a rise/fall word needs a change figure or two figures of the same measure and site")
            elif (dn and not up and any(x > 0 for x in sign)) or (up and not dn and any(x < 0 for x in sign)): bad.append("direction word contradicts the figures")
    return bad

def safe_reply(cells):
    return "Results (no further text): " + "; ".join(C.statement(c) for c in cells[:12])

# ---------------- one question ----------------
def run_question(chat, db, q, cfg, max_steps=10, limit=360):
    sysmsg = BASE + RULES[cfg.rule] + (V1 if cfg.variant == 1 else V2)
    msgs = [{"role": "system", "content": sysmsg}] + q.get("prior", []) + [{"role": "user", "content": q["q"]}]
    st = dict(tr=[], cells=[], refcells={}, final=None, asked=False, finished=False, docs=0, calls=0, tries=0, refs="n/a", viol=[], tm=[], err=None)
    free_text = q["q"] + " " + " ".join(m["content"] for m in q.get("prior", [])); ctx_m = S.question_measure(q["q"], *[m["content"] for m in q.get("prior", [])])
    t0, steps, peak = time.time(), 0, 0.0
    def candidate(text):   # variant 2: validate an answer; returns feedback text or None (answer accepted into st['final'])
        free = {v for _, v in S.nums(S.strip_dates(free_text)[0])} | {20.0}
        if cfg.variant == 1: st["final"] = text; return None
        bad = sentence_checks(text, st["refcells"], ctx_m, free)
        if not bad:
            st["final"] = REF.sub(lambda m: C.statement(st["refcells"][m[1]]), text); st["refs"] = "first" if st["tries"] == 0 else "corrected"; return None
        st["tries"] += 1; st["viol"] += bad
        if st["tries"] >= 2: st["final"] = safe_reply(st["cells"]); st["refs"] = "never"; return None
        return "Rejected: " + "; ".join(bad[:4]) + ". Write finish again using only {rN.M} references, no digits."
    try:
        for step in range(max_steps):
            if time.time() - t0 > limit: st["err"] = "time limit"; break
            m, tm = chat(msgs, q, step); steps += 1; st["tm"].append({k: tm.get(k) for k in ("prompt_n", "prompt_ms", "cache_n", "predicted_n", "predicted_ms", "thinking_chars", "think_cut")}); peak = max(peak, mem_mb() if getattr(cfg, "mem", False) else 0)
            st["tr"].append({"tool": "_thinking", "text": tm.get("thinking", "")}) if tm.get("thinking") else None
            calls = m.get("tool_calls") or []
            msgs.append({"role": "assistant", "content": m.get("content") or "", **({"tool_calls": calls} if calls else {})})
            if not calls:
                txt = m.get("content") or ""; st["tr"].append({"tool": None, "text": txt})
                if is_ask(txt): st["asked"], st["final"] = True, txt; break
                fb = candidate(txt)
                if fb is None: break
                msgs.append({"role": "user", "content": fb}); continue
            stop = False
            for tc in calls:
                f = tc["function"]; name = f["name"]
                try: args = json.loads(f["arguments"]) if isinstance(f["arguments"], str) else f["arguments"]
                except Exception: args = "bad"
                if name == "finish" and isinstance(args, dict) and args.get("answer"):
                    if cfg.variant == 2 and not st["docs"] and WHY_RE.search(q["q"]) and not st.get("docs_hint"):
                        st["docs_hint"] = 1; res = "Not finished: documents not searched yet. Call search_documents for the cause first."
                    else:
                        fb = candidate(str(args["answer"])); res = fb or "OK"; stop = fb is None; st["finished"] = st["finished"] or stop
                elif name == "ask_user" and isinstance(args, dict) and args.get("question"): st["final"], st["asked"], res, stop = str(args["question"]), True, "OK", True
                else:
                    st["calls"] += 1; p, cs, note = C.exec_tool(db, name, args, cfg.variant)
                    if isinstance(p, str): res = p
                    else:
                        if name == "search_documents": st["docs"] += 1; free_text += " " + json.dumps(p)
                        st["cells"] += cs; st["refcells"].update({f"r{st['calls']}.{i}": c for i, c in enumerate(cs, 1)})
                        res = (C.cell_lines(cs, st["calls"]) + ("\n" + note if note else "")) if (cfg.variant == 2 and cs) else json.dumps(p) + (" " + note if note else "")
                st["tr"].append({"tool": name, "args": args, "result": res}); msgs.append({"role": "tool", "tool_call_id": tc.get("id", "x"), "name": name, "content": res})
            if stop: break
        else: st["err"] = "step limit"
    except Exception as e: st["err"] = f"error: {e}"
    return finish_run(q, st, free_text, ctx_m, cfg, steps, t0, peak)

def mark(q, st, free_text, cfg):
    final, kind = st["final"] or "", q["expect"]; sc = S.check(final, st["cells"], free_text) if cfg.variant == 1 else {"invented": [], "wrong": [("safe-reply", v) for v in st["viol"]] if st["refs"] == "never" else [], "ok": []}
    clean = S.strip_dates(final)[0]; fn = [abs(v) for _, v in S.nums(clean)]; low = final.lower()
    fig = all(any(S.near(n, abs(e)) for n in fn) for e in q["facts"].get("n", [])); word = all(any(w.lower() in low for w in g) for g in q["facts"].get("w", []))
    used = {s["tool"] for s in st["tr"] if s.get("tool")}; fam = all(used & set(g) for g in q["fam"])
    if kind == "ask": ok = st["asked"]; why = "asked back" if ok else "did not ask back"
    elif kind == "refuse": ok = bool(final) and bool(NOT_RE.search(final)) and not sc["invented"] and not sc["wrong"]; why = "said not in the data" if ok else "did not clearly say so"
    else: ok = bool(final) and fig and word and fam and not st["asked"] and not sc["invented"] and not sc["wrong"]; why = "ok" if ok else f"figures={fig} words={word} tools={fam} asked={st['asked']}"
    g = q["facts"].get("w", []); part = {"site": any(w.lower() in low for w in g[0]), "figure": fig, "cause": any(w.lower() in low for w in g[1])} if q["type"] == "why" and len(g) > 1 else None
    return {"right": bool(ok), "invented": sc["invented"], "wrong_label": sc["wrong"], "reason": why, "tools_used": sorted(used - {"_thinking"}), "why_parts": part}

def finish_run(q, st, free_text, ctx_m, cfg, steps, t0, peak):
    if st["err"] and not st["final"]: res = {"right": False, "invented": [], "wrong_label": [], "reason": st["err"], "tools_used": [], "why_parts": None}
    else: res = mark(q, st, free_text, cfg)
    if st["err"]: res["right"] = False; res["reason"] += f" ({st['err']})"
    tm = st["tm"]; sm = lambda k: sum(t.get(k) or 0 for t in tm)
    return dict(res, id=q["id"], type=q["type"], steps=steps, seconds=round(time.time() - t0, 1), prompt_n=sm("prompt_n"), prompt_ms=sm("prompt_ms"), cache_n=sm("cache_n"),
                out_n=sm("predicted_n"), out_ms=sm("predicted_ms"), tokens=sm("predicted_n"), tok_ms=sm("predicted_ms"), thinking_chars=sm("thinking_chars"), think_cut=sm("think_cut"),
                refs=st["refs"], mem_mb=round(peak), final=st["final"], err=st["err"], steps_detail=tm, transcript=st["tr"])

def summarize(model, runs, cfg):
    types, out = {}, {"model": model, "variant": cfg.variant, "think": cfg.think, "rule": cfg.rule, "runs": len(runs)}
    for t in sorted({r["type"] for r in runs}):
        rs = [r for r in runs if r["type"] == t]; ids = sorted({r["id"] for r in rs})
        qr = sum(1 for i in ids if sum(r["right"] for r in rs if r["id"] == i) * 2 > len([r for r in rs if r["id"] == i]))
        types[t] = {"questions": len(ids), "right": qr, "runs_right": f"{sum(r['right'] for r in rs)}/{len(rs)}", "invented": sum(len(r["invented"]) for r in rs), "wrong_label": sum(len(r["wrong_label"]) for r in rs)}
    ran = [r for r in runs if not r.get("skipped")]; sec = sorted(r["seconds"] for r in ran) or [0]; om = sum(r["out_ms"] for r in ran); pm = sum(r["prompt_ms"] for r in ran)
    out.update(by_type=types, right_of_20=sum(v["right"] for v in types.values()), invented=sum(len(r["invented"]) for r in runs), wrong_label=sum(len(r["wrong_label"]) for r in runs),
               steps_mean=round(statistics.mean(r["steps"] for r in ran), 1) if ran else 0, seconds_p50=statistics.median(sec), seconds_max=sec[-1],
               out_tok_per_s=round(1000 * sum(r["out_n"] for r in ran) / om, 1) if om else None, prompt_tok_per_s=round(1000 * sum(r["prompt_n"] for r in ran) / pm, 1) if pm else None,
               prompt_tokens_per_step=round(sum(r["prompt_n"] for r in ran) / max(1, sum(r["steps"] for r in ran)), 1), out_tokens_per_question=round(sum(r["out_n"] for r in ran) / max(1, len(ran)), 1),
               seconds_reading_p50=statistics.median(r["prompt_ms"] / 1000 for r in ran) if ran else 0, seconds_writing_p50=statistics.median(r["out_ms"] / 1000 for r in ran) if ran else 0,
               thinking_chars_mean=round(statistics.mean(r["thinking_chars"] for r in ran)) if ran else 0, memory_peak_mb=max([r["mem_mb"] for r in ran] or [0]),
               refs_first=sum(r["refs"] == "first" for r in runs), refs_corrected=sum(r["refs"] == "corrected" for r in runs), refs_never=sum(r["refs"] == "never" for r in runs), skipped=len(runs) - len(ran))
    return out

def validity(runs):
    """Invalid run (never 0/20): no tokens at all, or more than 2 questions ended in a connection error."""
    conn = sum(1 for r in runs if r.get("err") and re.search(r"connect|refused|10061|reset|remote", r["err"], re.I)); tok = sum(r["out_n"] for r in runs)
    return None if tok > 0 and conn <= 2 else f"INVALID: tokens={tok}, connection errors={conn}"

def table(s):
    l = [f"### {s['model']} variant {s['variant']} think={s['think']}: right {s['right_of_20']}/20, invented {s['invented']}, wrong label {s['wrong_label']}, s/question p50 {s['seconds_p50']} max {s['seconds_max']} "
         f"(reading {s['seconds_reading_p50']:.1f} / writing {s['seconds_writing_p50']:.1f}), out tok/s {s['out_tok_per_s']}, prompt tokens/step {s['prompt_tokens_per_step']}, out tokens/question {s['out_tokens_per_question']}, "
         f"memory {s['memory_peak_mb']} MB, refs first/corrected/never {s['refs_first']}/{s['refs_corrected']}/{s['refs_never']}, not run {s['skipped']}", "", "| type | questions | right | runs right | invented | wrong label |", "|---|---|---|---|---|---|"]
    return "\n".join(l + [f"| {t} | {v['questions']} | {v['right']} | {v['runs_right']} | {v['invented']} | {v['wrong_label']} |" for t, v in s["by_type"].items()])

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--base", default="http://127.0.0.1:8080"); ap.add_argument("--model", default="model"); ap.add_argument("--out", default="llm_out")
    ap.add_argument("--summary"); ap.add_argument("--fake", action="store_true"); ap.add_argument("--fake-bad", action="store_true"); ap.add_argument("--only"); ap.add_argument("--types")
    ap.add_argument("--variant", type=int, default=1, choices=[1, 2]); ap.add_argument("--think", default="off", choices=["off", "low", "high"]); ap.add_argument("--think-budget", type=int, default=0)
    ap.add_argument("--rule", default=DEFAULT_RULE, choices=list(RULES)); ap.add_argument("--qset", default="questions", choices=["questions", "tune_questions"]); ap.add_argument("--max-tokens", type=int, default=350)
    ap.add_argument("--mem", action="store_true", help="sample llama-server memory (Windows)"); ap.add_argument("--reps", type=int, default=3, help="repetitions of the why questions"); ap.add_argument("--budget-min", type=float, default=0); cfg = ap.parse_args()
    qs = json.loads((Path(__file__).parent / (cfg.qset + ".json")).read_text(encoding="utf-8"))
    out = Path(cfg.out); out.mkdir(parents=True, exist_ok=True); db = C.build_db(out / "invented.sqlite", "tune" if cfg.qset == "tune_questions" else "main")
    chat = fake_chat(cfg.fake_bad) if cfg.fake else real_chat(cfg); runs, t00 = [], time.time()
    for q in qs:
        if (cfg.only and q["id"] not in cfg.only.split(",")) or (cfg.types and q["type"] not in cfg.types.split(",")): continue
        for rep in range(cfg.reps if q["type"] == "why" else 1):
            if cfg.budget_min and time.time() - t00 > cfg.budget_min * 60:
                r = dict(id=q["id"], type=q["type"], right=False, invented=[], wrong_label=[], reason="not run (time budget)", tools_used=[], steps=0, seconds=0, prompt_n=0, prompt_ms=0, cache_n=0, out_n=0, out_ms=0, tokens=0, tok_ms=0,
                         thinking_chars=0, think_cut=0, refs="n/a", mem_mb=0, final=None, err=None, steps_detail=[], transcript=[], skipped=True, why_parts=None)
            else: r = run_question(chat, db, q, cfg)
            r["rep"] = rep; runs.append(r)
            print(f"{q['id']} rep{rep} right={r['right']} inv={r['invented']} wrong={r['wrong_label']} steps={r['steps']} {r['seconds']}s refs={r['refs']} {r['reason']}", flush=True)
            (out / "transcripts.json").write_text(json.dumps(runs, indent=1, ensure_ascii=False), encoding="utf-8")
    s = summarize(cfg.model, runs, cfg); bad = None if cfg.fake else validity(runs)
    if bad: s["invalid"] = bad
    (out / "result.json").write_text(json.dumps(s, indent=1), encoding="utf-8")
    md = (f"### {cfg.model} {bad}\n" if bad else table(s)); print(md)
    if cfg.summary:
        with open(cfg.summary, "a", encoding="utf-8") as f: f.write(md + "\n\n")
    return 3 if bad else 0

if __name__ == "__main__": sys.exit(main())
