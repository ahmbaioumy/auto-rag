"""Write one Markdown and one static HTML transcript of a "why did the figure change" answer for a non-technical reader.

Input is a result as plain data (a dict, see `sample_result()` for every key); nothing is calculated here except the display rounding:
shown parts are rounded with largest remainders so that they add up to the shown total. Output: no script, no external file, no link;
the HTML opens locally. The wording never links two facts with a cause word: "contributed" and "fell at the same time" only.

Run `python -m autorag.tools.slice_transcript OUT_DIR` to write the SAMPLE pair (invented numbers) as `slice_transcript_SAMPLE.md/.html`.
"""

from __future__ import annotations

import html
import json
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

_MINUS = "\u2212"
_STYLE = (
    "body{font-family:Segoe UI,Arial,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem;color:#1b1b1b;line-height:1.5}"
    "h1{font-size:1.4rem}h2{font-size:1.1rem;margin-top:1.8rem;border-bottom:1px solid #ccc;padding-bottom:.2rem}"
    "table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:.3rem .6rem;border-bottom:1px solid #ddd}"
    "td.n,th.n{text-align:right}.sample{background:#fff3cd;border:2px solid #b58900;padding:.5rem 1rem;font-weight:bold}"
    ".ok{color:#1a6b2a;font-weight:bold}.bad{color:#9b1c1c;font-weight:bold}blockquote{margin:.5rem 0;padding:.3rem 1rem;background:#f3f3f3}"
    "ul{padding-left:1.2rem}small{color:#555}"
)


# ------------------------------------------------------------------------------------------------ number words

def _fmt(value: Fraction | float | int, decimals: int, signed: bool = False) -> str:
    text = f"{abs(float(value)):.{decimals}f}"
    if float(value) < 0 and float(text) != 0:
        return _MINUS + text
    return ("+" + text) if signed and float(text) != 0 else text


def round_to_sum(values: list[Fraction], total: Fraction, decimals: int) -> list[Fraction]:
    """Round each value to `decimals` places so that the rounded values add up to the rounded `total` (largest remainders)."""
    scale = 10 ** decimals
    target = round(total * scale)
    floors = [(v * scale).__floor__() for v in values]
    left = target - sum(floors)
    order = sorted(range(len(values)), key=lambda i: (-(values[i] * scale - floors[i]), i))
    for i in order:
        if left <= 0:
            break
        floors[i] += 1
        left -= 1
    for i in reversed(order):
        if left >= 0:
            break
        floors[i] -= 1
        left += 1
    return [Fraction(f, scale) for f in floors]


def _frac(value: Any) -> Fraction:
    if isinstance(value, dict):
        return Fraction(value["exact"])
    return Fraction(str(value))


def _top_parts(figure: dict[str, Any], limit: int) -> tuple[list[dict[str, Any]], Fraction, bool]:
    """The largest parts (by size of the total, ties by name) with the rest grouped as 'other'; shown values add up to the change."""
    decimals = int(figure.get("decimals", 1))
    change = _frac(figure["change"])
    parts = [
        {"member": p["member"], "rate": _frac(p["rate"]), "mix": _frac(p["mix"])} for p in figure["parts"]
    ]
    for p in parts:
        p["total"] = p["rate"] + p["mix"]
    parts.sort(key=lambda p: (-abs(p["total"]), p["member"]))
    shown, rest = parts[:limit], parts[limit:]
    if rest:
        shown.append({
            "member": "other", "rate": sum((p["rate"] for p in rest), Fraction(0)), "mix": sum((p["mix"] for p in rest), Fraction(0)),
            "total": sum((p["total"] for p in rest), Fraction(0)),
        })
    # round the totals so they add up to the shown change; show rate and mix rounded so that rate + mix equals the shown total
    totals = round_to_sum([p["total"] for p in shown], change, decimals)
    for p, t in zip(shown, totals):
        (rate,) = round_to_sum([p["rate"]], p["rate"], decimals)
        p["shown_total"], p["shown_rate"] = t, rate
        p["shown_mix"] = t - rate
    return shown, change, bool(rest)


def _part_sentence(figure: dict[str, Any], part: dict[str, Any]) -> str:
    decimals = int(figure.get("decimals", 1))
    unit = figure.get("unit_word", "points")
    rate_word = "lower rate" if part["shown_rate"] < 0 else "higher rate"
    return (
        f"{part['member']}: {rate_word} {_fmt(part['shown_rate'], decimals, True)} {unit}; "
        f"its share of {figure.get('rows_word', 'rows')} changed {_fmt(part['shown_mix'], decimals, True)} {unit}; "
        f"together {_fmt(part['shown_total'], decimals, True)} {unit}"
    )


def _headline(figure: dict[str, Any], top: dict[str, Any]) -> str:
    direction = "drop" if _frac(figure["change"]) < 0 else "rise"
    share = abs(top["total"] / _frac(figure["change"])) if _frac(figure["change"]) else Fraction(0)
    word = "most" if share > Fraction(1, 2) else "the largest part"
    return f"{top['member']} contributed {word} of the {figure['name']} {direction}"


# ------------------------------------------------------------------------------------------------ shared content

def _sections(result: dict[str, Any]) -> dict[str, Any]:
    figures = []
    for fig in result["figures"]:
        decimals = int(fig.get("decimals", 1))
        parts, change, has_other = _top_parts(fig, int(result.get("max_parts", 3)))
        figures.append({
            "name": fig["name"], "before": _fmt(_frac(fig["before"]), decimals), "after": _fmt(_frac(fig["after"]), decimals),
            "change": _fmt(change, decimals, True), "unit": fig.get("unit_word", "points"),
            "rows": (f"{fig.get('rows_word', 'rows')}: {fig['rows_before']} \u2192 {fig['rows_after']}") if "rows_before" in fig else "",
            "headline": _headline(fig, parts[0]) if parts else "", "sentences": [_part_sentence(fig, p) for p in parts],
        })
    names = [f["name"] for f in figures]
    tops = [f["sentences"][0].split(":")[0] for f in figures if f["sentences"]]
    together = ""
    if len(figures) > 1 and all(_frac(f["change"]) < 0 for f in result["figures"]):
        together = f"{' and '.join(names)} fell at the same time."
        if len(set(tops)) == 1:
            together += f" Both changes were largest in {tops[0]}."
    check = result.get("check", {})
    check_line = check.get("text") or ("Checked against a separate calculation: equal." if check.get("equal") else "Not checked against a separate calculation.")
    return {
        "sample": bool(result.get("sample")), "question": result["question"], "understood": result["understood"],
        "figures": figures, "together": together, "notes": result.get("notes", []), "how": result.get("how_i_got_this", []),
        "check_equal": bool(check.get("equal")), "check_line": check_line,
    }


# ------------------------------------------------------------------------------------------------ Markdown

def build_markdown(result: dict[str, Any]) -> str:
    s = _sections(result)
    out: list[str] = []
    if s["sample"]:
        out += ["> **SAMPLE: invented numbers, not a real answer.**", ""]
    out += ["# Answer", "", "## Your question", "", s["question"], "", "## I understood", "", s["understood"], "",
            "## The figures", "", "| Figure | Before | After | Change |", "|---|---:|---:|---:|"]
    for f in s["figures"]:
        out.append(f"| {f['name']} | {f['before']} | {f['after']} | {f['change']} {f['unit']} |")
    for f in s["figures"]:
        if f["rows"]:
            out += ["", f"{f['name']}: {f['rows']}"]
    out += ["", "## Largest parts", ""]
    for f in s["figures"]:
        if f["headline"]:
            out += [f"**{f['headline']}.**", ""]
        out += [f"- {line}" for line in f["sentences"]] + [""]
    if s["together"]:
        out += [s["together"], ""]
    if s["notes"]:
        out += ["## A note that mentions this", ""]
        for n in s["notes"]:
            out += [f"> {n['text']}", f"> \u2014 source: {n['source']}", ""]
    out += ["## How I got this", ""] + [f"- {line}" for line in s["how"]] + ["", "## Check", "", s["check_line"], ""]
    return "\n".join(out)


# ------------------------------------------------------------------------------------------------ HTML

def build_html(result: dict[str, Any]) -> str:
    s = _sections(result)
    e = html.escape
    body: list[str] = []
    if s["sample"]:
        body.append('<p class="sample">SAMPLE: invented numbers, not a real answer.</p>')
    body += ["<h1>Answer</h1>", f"<h2>Your question</h2><p>{e(s['question'])}</p>", f"<h2>I understood</h2><p>{e(s['understood'])}</p>",
             "<h2>The figures</h2>", '<table><tr><th>Figure</th><th class="n">Before</th><th class="n">After</th><th class="n">Change</th></tr>']
    for f in s["figures"]:
        body.append(f'<tr><td>{e(f["name"])}</td><td class="n">{e(f["before"])}</td><td class="n">{e(f["after"])}</td>'
                    f'<td class="n">{e(f["change"])} {e(f["unit"])}</td></tr>')
    body.append("</table>")
    body += [f"<p><small>{e(f['name'])}: {e(f['rows'])}</small></p>" for f in s["figures"] if f["rows"]]
    body.append("<h2>Largest parts</h2>")
    for f in s["figures"]:
        if f["headline"]:
            body.append(f"<p><b>{e(f['headline'])}.</b></p>")
        body.append("<ul>" + "".join(f"<li>{e(line)}</li>" for line in f["sentences"]) + "</ul>")
    if s["together"]:
        body.append(f"<p>{e(s['together'])}</p>")
    if s["notes"]:
        body.append("<h2>A note that mentions this</h2>")
        body += [f"<blockquote>{e(n['text'])}<br><small>source: {e(n['source'])}</small></blockquote>" for n in s["notes"]]
    body.append("<h2>How I got this</h2><ul>" + "".join(f"<li>{e(line)}</li>" for line in s["how"]) + "</ul>")
    klass = "ok" if s["check_equal"] else "bad"
    body.append(f'<h2>Check</h2><p class="{klass}">{e(s["check_line"])}</p>')
    title = "SAMPLE - Answer" if s["sample"] else "Answer"
    return (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>{e(title)}</title>'
            f"<style>{_STYLE}</style></head><body>\n" + "\n".join(body) + "\n</body></html>\n")


def write_transcript(result: dict[str, Any], out_dir: Path | str, stem: str = "slice_transcript") -> tuple[Path, Path]:
    """Write `<stem>.md` and `<stem>.html` (UTF-8) from the same result; returns both paths."""
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    md, page = target / f"{stem}.md", target / f"{stem}.html"
    md.write_text(build_markdown(result), encoding="utf-8")
    page.write_text(build_html(result), encoding="utf-8")
    return md, page


# ------------------------------------------------------------------------------------------------ sample

def sample_result() -> dict[str, Any]:
    """Invented numbers in the shape of a real result. Fractions are given as "a/b" strings or {"exact": "a/b"} objects."""
    return {
        "sample": True,
        "question": "Why did NPS and service level drop yesterday at Dubai site?",
        "understood": "NPS and service level, Dubai Site (surveys call it \"Dubai-Site\"), Tuesday 22 December, compared with Tuesday 15 December.",
        "max_parts": 3,
        "figures": [
            {
                "name": "Service level", "unit_word": "points", "rows_word": "contacts", "decimals": 1,
                "before": "83.01", "after": "76.90", "change": "-6.11", "rows_before": 1118, "rows_after": 1160,
                "parts": [
                    {"member": "Billing", "rate": "-6.44", "mix": "3.16"},
                    {"member": "Technical", "rate": "-0.39", "mix": "-1.33"},
                    {"member": "Support", "rate": "0.35", "mix": "-1.27"},
                    {"member": "Sales", "rate": "0.60", "mix": "-0.79"},
                ],
            },
            {
                "name": "NPS", "unit_word": "points", "rows_word": "surveys", "decimals": 1,
                "before": "30.63", "after": "13.69", "change": "-16.93", "rows_before": 160, "rows_after": 168,
                "parts": [
                    {"member": "Billing", "rate": "-18.08", "mix": "-0.13"},
                    {"member": "Technical", "rate": "-1.22", "mix": "-0.36"},
                    {"member": "Sales", "rate": "1.83", "mix": "-0.40"},
                    {"member": "Support", "rate": "1.83", "mix": "-0.40"},
                ],
            },
        ],
        "notes": [{"text": "Dubai-Site Billing: system slow 14:00-16:00", "source": "dubai_billing_note.pdf (SAMPLE file name)"}],
        "how_i_got_this": [
            "Service level = contacts answered in time \u00f7 contacts offered, in percent (definition from the pack).",
            "NPS = (promoters \u2212 detractors) \u00f7 surveys, in percent; promoters score 9 or 10, detractors 0 to 6.",
            "Baseline: the same weekday last week (an admin setting).",
            "\"Dubai Site\" and \"Dubai-Site\" were treated as the same site after an admin confirmed it.",
            "The parts add up to the change; they show what contributed, not a final reason.",
        ],
        "check": {"equal": True, "text": "Checked against a separate calculation: equal."},
    }


def main(argv: list[str]) -> int:
    if len(argv) not in (1, 2):
        print("usage: python -m autorag.tools.slice_transcript OUT_DIR [RESULT.json]")
        return 2
    result = json.loads(Path(argv[1]).read_text(encoding="utf-8")) if len(argv) == 2 else sample_result()
    stem = "slice_transcript_SAMPLE" if result.get("sample") else "slice_transcript"
    md, page = write_transcript(result, argv[0], stem)
    print(md)
    print(page)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
