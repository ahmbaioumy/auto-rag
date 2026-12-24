"""Rescore SAVED transcripts (no model run) with the corrected scorer. Usage: python -I rescore.py <results dir with llm-<model>/transcripts.json> <out.md>"""
import argparse, json, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import cells as C, loop_test as L, scorer as S

def rescore(path, db, qs):
    out = []
    for r in json.loads(Path(path).read_text(encoding="utf-8")):
        q = qs[r["id"]]; cells, doc = [], ""
        for s in r["transcript"]:
            if s.get("tool") in C.T1 and isinstance(s.get("args"), dict) and not str(s.get("result", "")).startswith("ERROR") and s["tool"] not in ("finish", "ask_user"):
                p, cs, _ = C.exec_tool(db, s["tool"], s["args"], 1); cells += cs; doc += json.dumps(p) if s["tool"] == "search_documents" else ""
        used = {s["tool"] for s in r["transcript"] if s.get("tool")}
        asked = "ask_user" in used or any(s.get("tool") is None and L.is_ask(s.get("text")) for s in r["transcript"])
        st = dict(final=r["final"], cells=cells, asked=asked, tr=r["transcript"], viol=[], refs="n/a")
        free = q["q"] + " " + " ".join(m["content"] for m in q.get("prior", [])) + " " + doc
        new = L.mark(q, st, free, argparse.Namespace(variant=1)) if r["final"] is not None or r.get("skipped") else {"right": False, "invented": [], "wrong_label": [], "reason": r["reason"]}
        if r["reason"].startswith(("error", "time", "step")) or r["steps"] == 0 and not r["final"]: new = dict(new, right=False, reason=r["reason"])
        out.append({"id": r["id"], "rep": r["rep"], "type": r["type"], "old_right": r["right"], "old_invented": r["invented"], "old_reason": r["reason"],
                    "new_right": new["right"], "new_invented": new["invented"], "new_wrong": new["wrong_label"], "new_reason": new["reason"], "final": (r["final"] or "")[:300]})
    return out

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("results"); ap.add_argument("out"); a = ap.parse_args()
    qs = {q["id"]: q for q in json.loads((Path(__file__).parent / "questions.json").read_text(encoding="utf-8"))}; db = C.build_db(Path(tempfile.mkdtemp()) / "t.sqlite")
    md, allr = ["# Rescore of saved transcripts (ci/llm-3), old scorer vs corrected scorer", ""], {}
    for d in sorted(Path(a.results).glob("llm-*")):
        if not (d / "transcripts.json").exists(): continue
        rs = rescore(d / "transcripts.json", db, qs); m = d.name[4:]; allr[m] = rs
        types = sorted({r["type"] for r in rs}); md += [f"## {m}", "", "| type | runs | old right | new right | old invented | new invented | new wrong label |", "|---|---|---|---|---|---|---|"]
        for t in types:
            x = [r for r in rs if r["type"] == t]; md.append(f"| {t} | {len(x)} | {sum(r['old_right'] for r in x)} | {sum(r['new_right'] for r in x)} | {sum(len(r['old_invented']) for r in x)} | {sum(len(r['new_invented']) for r in x)} | {sum(len(r['new_wrong']) for r in x)} |")
        md += ["", "Changed marks:", ""] + [f"- {r['id']}.{r['rep']}: {'RIGHT' if r['old_right'] else 'wrong'} -> {'RIGHT' if r['new_right'] else 'wrong'}; old: {r['old_reason']} inv={r['old_invented']}; new: {r['new_reason']} inv={r['new_invented']} wrong={r['new_wrong']}"
                                                  for r in rs if r["old_right"] != r["new_right"]] + [""]
    Path(a.out).write_text("\n".join(md), encoding="utf-8"); Path(a.out).with_suffix(".json").write_text(json.dumps(allr, indent=1), encoding="utf-8"); print("\n".join(md)[:6000])
