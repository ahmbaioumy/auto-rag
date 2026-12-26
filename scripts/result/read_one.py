"""Read a finished measurement: counts, the three causes of refusal, words not understood.

    gh run download <run id> -D <empty folder>
    python -I scripts/result/read_one.py <that folder>

Causes: 1 a word not understood; 2a words understood, date/value link/Yes missing; 2b stopped by a missing Yes before the
words were looked at; 3 other. Button sentences of answered rows are still judged by hand."""
import ast
import collections
import glob
import json
import os
import re
import sys


def load(root):
    rows, info, diag = [], {}, {}
    for d in sorted(glob.glob(os.path.join(root, "one-*"))):
        data = json.load(open(os.path.join(d, "rows.json"), encoding="utf-8"))
        rows += data["rows"]; info[os.path.basename(d)] = data["info"]
        for line in open(os.path.join(d, "server.log"), encoding="utf-8", errors="replace"):
            m = re.search(r"DIAG-(PLAN|OFFER) (\{.*\})\s*$", line)
            if m:
                try: v = ast.literal_eval(m[2])
                except Exception: continue
                diag.setdefault((os.path.basename(d), m[1], v["q"].rstrip()), []).append(v)
    for r in rows:
        key = "one-%s-%s" % (r["database"], "none" if r["mode"] == "c" else "learned")
        r["plan"] = diag.get((key, "PLAN", r["question"].rstrip()), [])
        r["offer"] = diag.get((key, "OFFER", r["question"].rstrip()), [])
    return rows, info
def kind(r):
    c, asked = r["verdict"], bool(r.get("offered")) and r["picked"] > 0
    if c.startswith("RIGHT"): return ("button1" if r["picked"] == 1 else "button+") if asked else "direct"
    if c == "WRONG": return "wrong"
    return "refused" if c.startswith("REFUSED") else c


rows, info = load(sys.argv[1])
VALUES = {"brazil", "germany", "london", "canada"}
def split(r):
    k = kind(r)
    if k != "refused":
        if k == "wrong" and r["database"] == "chinook": return "1", ["style"]
        return k, []
    mid = r["message_id"]
    o = r["offer"][-1] if r["offer"] else {}
    nothing = [w for w in o.get("nothing", []) if w.lower() not in VALUES]
    said = str(r["shown_card"])
    m = re.search(r"(?:what you mean by|no definition for): (.*?)\. ", said)
    if "(hidden field)" in said: return "3", []
    if mid == "MSG-KNW-04": return "2b", []
    if mid == "CAT-REFUSE-OPERATION": return "2a", []
    if m: return "1", sorted({w.strip() for w in m[1].split(",")} | set(nothing))
    if nothing: return "1", nothing
    if o.get("nothing"): return "2a", []
    if mid == "MSG-SEM-31" and r["question"] in ("orders per month 2018", "invoice lines sold per year"): return "2a", []
    return "3", []
t = collections.defaultdict(collections.Counter); words = collections.defaultdict(set); perdb = collections.defaultdict(collections.Counter)
for r in rows:
    if r["answerable"] != "yes": continue
    c, w = split(r); k = kind(r)
    t[(r["mode"], r["wording"])][c] += 1
    perdb[(r["mode"], r["wording"], r["database"])][c] += 1
    for x in w: words[(r["mode"], r["database"])].add(x.lower())
for key in sorted(t):
    c = t[key]; right = c["button1"] + c["button+"]; ok = right + c["wrong"] + c["2a"] + c["3"]
    print(key, dict(sorted(c.items())), "understood", ok, "not", c["1"], "unchecked", c["2b"], "right", right)
for key in sorted(perdb): print(key, dict(sorted(perdb[key].items())))
for key in sorted(words): print(key, len(words[key]), sorted(words[key]))
for name, i in sorted(info.items()):
    print(name, json.dumps(i, ensure_ascii=False)[:400])
