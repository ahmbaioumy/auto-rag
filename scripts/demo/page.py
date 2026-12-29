"""One self-contained HTML page for the owner: summary, table, pictures, video (all inside the file)."""
from __future__ import annotations

import base64
import html
import json
from pathlib import Path

_STYLE = """body{font:17px/1.45 system-ui,Segoe UI,sans-serif;margin:0 auto;max-width:1150px;padding:16px;color:#111;background:#fff}
.invented{background:#ffe08a;border:3px solid #b07800;padding:12px 16px;font-size:22px;font-weight:700}
table{border-collapse:collapse;width:100%}th,td{border:1px solid #bbb;padding:6px 8px;text-align:left;vertical-align:top}
.RIGHT{background:#d8f2d8;font-weight:700}.WRONG{background:#ffd0d0;font-weight:700}.REFUSED{background:#eee;font-weight:700}
img,video{max-width:100%;border:1px solid #999}td.page{white-space:pre-line}details{margin:8px 0}summary{cursor:pointer;padding:6px 0}
*{box-sizing:border-box}body{overflow-wrap:anywhere}"""
_HEADS = {"all": ("#", "Question", "Expected", "Shown by the app", "Result", "Expected note visible", "Seconds", "Data queries"),
          "ai": ("Question", "Answer", "Seconds waited")}
# on a phone every row of a table is a card, each value under its column name: nothing to scroll sideways
_PHONE_STYLE = ("@media(max-width:700px){thead{display:none}table,tbody,tr,td{display:block;width:100%}tr{margin:0 0 14px;"
                "border-top:3px solid #555}td:empty{display:none}td::before{display:block;font-size:13px;color:#555;font-weight:400}"
                + "".join(f".{table} td:nth-child({i})::before{{content:'{head}'}}" for table, heads in _HEADS.items()
                          for i, head in enumerate(heads, 1)) + "}")


def _head(table: str) -> str:
    cells = "".join(f"<th>{head}</th>" for head in _HEADS[table])
    return f"<table class='{table}'><thead><tr>{cells}</tr></thead><tbody>"


def _data(path: Path, kind: str) -> str:
    return f"data:{kind};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def meaning(row: dict) -> str:
    if row["as_intended"]:
        return "as it should be"
    if row["verdict"] == "WRONG":
        return "PROBLEM: " + (row["note"] or "wrong")
    return "not yet: it should have answered" if row["class"] == "answer" else "problem: " + (row["note"] or "no clean refusal")


def same_refusal(row: dict) -> bool:
    """A refusal opened again in its fixed words: the same sentence, without the list of things it can answer."""
    words = lambda text: " ".join(text.split())  # noqa: E731
    return row["verdict"] == "REFUSED" and words(row.get("saved_page", "x")) in words(row.get("page", ""))


def later_row(row: dict) -> str:
    """A reply that reads differently in the saved conversation is its own row: the reason there may mislead."""
    if not row.get("saved_page"):
        return ""
    if same_refusal(row):
        return (f"<tr><td>{row['number']}b</td><td>{html.escape(row['question'])}<br><small>the same conversation, opened again"
                f"</small></td><td>the same refusal</td><td class='page'>{html.escape(row['saved_page'])}</td>"
                "<td class='REFUSED'>SAME REFUSAL<br><small>as it should be: the same words, without the list</small></td>"
                "<td></td><td></td><td></td></tr>")
    return (f"<tr><td>{row['number']}b</td><td>{html.escape(row['question'])}<br><small>the same conversation, opened again"
            f"</small></td><td>the same reply as the first time</td><td class='page'>{html.escape(row['saved_page'])}</td>"
            "<td class='WRONG'>MISLEADING REASON<br><small>PROBLEM: not the reason given the first time</small></td>"
            "<td></td><td></td><td></td></tr>")


def not_answered(rows: list[dict]) -> str:
    """Every refused question: what the app said, and why that is right or not."""
    esc = lambda value: html.escape(str(value))  # noqa: E731
    items = []
    for r in rows:
        if r["verdict"] != "REFUSED":
            continue
        if r["as_intended"]:
            why = "Right to refuse: " + r["reason"] if r["reason"] else "Allowed: the first version may refuse this one."
        else:
            why = "It should have answered." if r["class"] == "answer" else "Problem: " + (r["note"] or "no clean refusal")
        items.append(f"<li><b>{r['number']}. {esc(r['question'])}</b><br>The app said: {esc(r['shown'])}<br>{esc(why)}</li>")
    return "<h2>Questions the app did not answer, and why</h2><ul>" + "".join(items) + "</ul>" if items else ""


def with_ai(recorded: Path) -> str:
    """"With AI (recorded)": 3 to 5 questions with the real waiting time. Empty and hidden until the file exists (PM order)."""
    esc = lambda value: html.escape(str(value))  # noqa: E731
    found = json.loads(recorded.read_text(encoding="utf-8")) if recorded.exists() else []
    rows = "".join(f"<tr><td>{esc(f['question'])}</td><td>{esc(f['answer'])}</td><td>{esc(f['seconds'])}</td></tr>" for f in found)
    return (f"<section id='with-ai'{'' if found else ' hidden'}><h2>With AI (recorded)</h2>{_head('ai')}{rows}"
            "</tbody></table></section>")


def write(out: Path, info: dict, rows: list[dict], steps: list[str]) -> None:
    esc = lambda value: html.escape(str(value))  # noqa: E731
    count = {v: sum(r["verdict"] == v for r in rows) for v in ("RIGHT", "WRONG", "REFUSED")}
    good = sum(r["as_intended"] for r in rows)
    parts = ["<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
             "content='width=device-width,initial-scale=1'><title>First version - demo (invented data)</title>"
             f"<style>{_STYLE}{_PHONE_STYLE}</style></head><body>",
             "<p class='invented'>INVENTED DATA. The shops, products, sales and people in this demo do not exist.</p>",
             "<h1>What the first version does today</h1>",
             f"<p>{len(rows)} questions were typed into the really running app in a real browser on a free GitHub Windows "
             f"computer. Version tested: <b>{esc(info.get('branch', '?'))}</b> {esc(info.get('commit', ''))[:10]}.</p>",
             f"<p><b>{good} of {len(rows)} behaved as they should.</b> RIGHT: {count['RIGHT']} &middot; WRONG: {count['WRONG']} "
             f"&middot; REFUSED: {count['REFUSED']} (some questions must be refused). "
             "The right numbers were counted separately, not taken from the app.</p>"]
    changed = [str(r["number"]) for r in rows if r.get("saved_page") and not same_refusal(r)]
    if changed:
        parts.append(f"<p class='invented'>One problem: opened again later, the reply to question {', '.join(changed)} is replaced "
                     "by another text (rows marked b).</p>")
    video = out / "session.webm"
    if video.exists():
        parts.append(f"<h2>Video: sign in, five questions, sign out</h2><video controls src='{_data(video, 'video/webm')}'></video>")
    parts.append(with_ai(Path(__file__).with_name("with_ai.json")))
    parts.append("<h2>All questions</h2>" + _head("all"))
    for r in rows:
        noted = ("yes" if r["note_visible"] else "NO") if r["note_expected"] else "none expected"
        parts.append(f"<tr><td>{r['number']}</td><td><a href='#q{r['number']}'>{esc(r['question'])}</a><br><small>{esc(r['kind'])}"
                     f"</small></td><td>{esc(r['expected'])}</td><td class='page'>{esc(r['page'])}</td><td class='{r['verdict']}'>"
                     f"{r['verdict']}<br><small>{esc(meaning(r))}</small></td><td>{noted}</td><td>{r['seconds']}</td>"
                     f"<td>{r['queries']}</td></tr>" + later_row(r))
    parts.append("</tbody></table>" + not_answered(rows) + "<h2>One picture per question</h2>")
    for r in rows:
        picture = out / r["picture"]
        shown = f"<img alt='{esc(r['question'])}' src='{_data(picture, 'image/png')}'>" if picture.exists() else "<p>no picture</p>"
        phone = out / r["picture"].replace(".png", "-360.png")
        if phone.exists():
            shown += (f"<details><summary>On a phone (360 px)</summary><img alt='{esc(r['question'])}, phone' "
                      f"src='{_data(phone, 'image/png')}'></details>")
        parts.append(f"<details open id='q{r['number']}'><summary>{r['number']}. {esc(r['question'])} - "
                     f"{r['verdict']}</summary>{shown}</details>")
    parts.append("<h2>How the app was set up for this run</h2><ul>" + "".join(f"<li>{esc(s)}</li>" for s in steps) + "</ul>")
    parts.append("</body></html>")
    (out / "index.html").write_text("".join(parts), encoding="utf-8")
