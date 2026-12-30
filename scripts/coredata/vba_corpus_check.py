"""Compare the macro reader with an independently written macro corpus. Nothing from a macro is ever run.

A query the reader calls complete ("resolved") is wrong when the corpus says it has a hole or cannot run, when its
text differs from the corpus, or when the corpus does not know it at all. That count must be 0."""
from __future__ import annotations

import difflib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from autorag.engine.rule_vba import parse_vba_text  # noqa: E402

CORPUS = ROOT / "autorag" / "testsupport" / "macros2"


def plain(text: str) -> str:
    text = re.sub(r"\{\{[^}]*(?:\}[^}]+)*\}\}|\{h\d+\}", "§", text)
    return " ".join(text.split()).rstrip(" ;")


def measure(corpus: Path = CORPUS):
    expected = json.loads((corpus / "expected.json").read_text(encoding="utf-8"))["macros"]
    counts = {"expected": 0, "expected_live": 0, "found": 0, "complete": 0, "with_hole": 0, "unread": 0,
              "unread_live": 0, "full_known_live": 0, "full_known_live_complete": 0,
              "live_found": 0, "live_same_text": 0}
    wrong, unread, lost = [], [], []
    for key, macro in sorted(expected.items()):
        source = (corpus / macro["file"]).read_text(encoding="utf-8-sig", errors="replace")
        queries = parse_vba_text(source, macro["file"]).queries
        texts = [[plain(q.text)] + [plain(a.text) for a in q.alternatives] for q in queries]
        used: set[int] = set()
        matched: dict[str, list[int]] = {}
        for item in macro["sql"]:
            want = plain(item["sql"])
            exact = [i for i in range(len(queries)) if want in texts[i]]
            if not exact:
                scored = sorted(((max(difflib.SequenceMatcher(None, want, t, autojunk=False).ratio() for t in texts[i]), i)
                                 for i in range(len(queries)) if i not in used), reverse=True)
                exact = [scored[0][1]] if scored and scored[0][0] >= 0.6 else []
            matched[item["id"]] = exact
            used.update(exact)
        for item in macro["sql"]:
            want, ids = plain(item["sql"]), matched[item["id"]]
            live = not item["dead_code"]
            known = item["completely_known"] and live
            counts["expected"] += 1
            counts["expected_live"] += live
            counts["full_known_live"] += known
            if not ids:
                counts["unread"] += 1
                counts["unread_live"] += live
                if live:
                    unread.append((item["id"], item["sql"]))
                continue
            counts["found"] += 1
            counts["live_found"] += live
            counts["live_same_text"] += live and any(want in texts[i] for i in ids)
            complete = [queries[i] for i in ids if queries[i].state == "resolved"]
            counts["complete" if complete else "with_hole"] += 1
            if known and complete:
                counts["full_known_live_complete"] += 1
            elif known:
                q = queries[ids[0]]
                lost.append((item["id"], sorted({h.name for h in q.holes}) or ["alternatives"], q.text))
        for index, query in enumerate(queries):
            if query.state != "resolved":
                continue
            got = plain(query.text)
            same = [item for item in macro["sql"] if plain(item["sql"]) == got]
            if any(item["completely_known"] and not item["dead_code"] for item in same):
                continue
            why = ("corpus: never runs" if any(item["dead_code"] for item in same)
                   else "corpus: has a hole" if same else "different final SQL")
            near = [item for item in macro["sql"] if index in matched[item["id"]]]
            wrong.append((key, query.locator, why, query.text, near[0]["sql"] if near else None))
    return counts, wrong, unread, lost


if __name__ == "__main__":
    counts, wrong, unread, lost = measure()
    print(json.dumps(counts))
    print(f"WRONGLY COMPLETE: {len(wrong)}")
    for row in wrong:
        print("  W", row[0], row[1], "|", row[2], "\n      got:", row[3], "\n      exp:", row[4])
    print(f"UNREAD live: {len(unread)}")
    for row in unread:
        print("  U", row[0], "|", row[1][:220])
    print(f"KNOWN but reader left a hole: {len(lost)}")
    for row in lost:
        print("  H", row[0], row[1], "|", row[2][:220])
    sys.exit(1 if wrong else 0)
