#!/usr/bin/env python3
"""Validate v6 bundle metadata, skill links and local Markdown file links (stdlib only)."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STAGE = ROOT.parent
FORMULAS = STAGE / "business_formula_library"


def ok(cond, msg):
    print(("PASS" if cond else "FAIL") + ": " + msg)
    if not cond:
        raise AssertionError(msg)


def local_links(md: Path):
    links = []
    body = md.read_text(encoding="utf-8-sig")
    for raw in re.findall(r"\]\(([^)]+)\)", body):
        dest = raw.strip().split()[0].strip("<>")
        if not dest or dest.startswith(("https://", "http://", "mailto:", "#")):
            continue
        dest = dest.split("#", 1)[0]
        if not dest:
            continue
        links.append(dest)
    return links


def main():
    # Check links in all new docs and changed governing/entry files only;
    # inherited historical files contain known old references outside this review.
    files = [STAGE / "README.md", ROOT / "README.md", ROOT / "CLAUDE.md"]
    files += sorted((ROOT / "docs").glob("V6_*.md"))
    files += [ROOT / "docs" / n for n in [
        "PRD.md", "AUTO_RAG_ARCHITECTURE_v5.md", "KNOWLEDGE_LAYER_SPEC.md",
        "SPIKE_v5_AUTO_BUILD.md", "OPEN_ITEMS.md", "ADR-004-v6-connector-boundary-and-deployment.md",
        "CHANGELOG.md",
    ]]
    files += sorted((ROOT / ".claude" / "skills").glob("*/SKILL.md"))
    files += [ROOT / "domain/packs/contact_center_wfm/CX_WFM_RESEARCH_NOTES.md"]
    seen = set()
    broken = []
    for md in files:
        if not md.is_file() or md in seen:
            continue
        seen.add(md)
        for dest in local_links(md):
            target = (md.parent / dest).resolve()
            if not target.exists():
                broken.append(f"{md.relative_to(STAGE)} -> {dest}")
    ok(not broken, f"local Markdown link integrity ({len(seen)} docs checked)" + ("; " + "; ".join(broken[:8]) if broken else ""))

    cfg = json.loads((ROOT / "config/v6-defaults.json").read_text(encoding="utf-8"))
    required = {"Q09", "Q13", "Q18", "Q19", "Q22", "Q23", "Q24", "Q25", "Q26a", "Q26b"}
    ok(required <= cfg["product_decisions"].keys(), "machine-readable configuration contains required owner IDs")
    q_required = {f"Q{i:02d}" for i in range(1, 27)}
    ok(q_required <= cfg["owner_questions"].keys(), "machine-readable configuration maps authoritative Q01-Q26")
    trace = (ROOT / "docs/V6_REQUIREMENTS_TRACEABILITY.md").read_text(encoding="utf-8")
    ok(all(f"| Q{i:02d} |" in trace for i in range(1, 27)) and "| Q26a |" in trace and "| Q26b |" in trace,
       "traceability table contains Q01-Q26b")
    ok(cfg["owner_questions"]["Q05"]["choices"] == ["automatic_per_source", "manual", "scheduled"] and
       cfg["owner_questions"]["Q21"]["default"] == "clarify_only_material_ambiguity",
       "Q05 refresh options and Q21 material-ambiguity default")
    ok(set(cfg["owner_requirements"].keys()) == {f"R{i:02d}" for i in range(1, 27)},
       "machine-readable configuration maps all 26 owner R requirements")
    ok(cfg["owner_requirements"]["R06"]["website_import"] == "disabled_admin_explicit_one_shot_allowlist" and
       cfg["configuration_center"]["defaults"]["website_import"] == "disabled_admin_explicit_one_shot",
       "public website import remains disabled by default and requires explicit admin action")
    ok(cfg["product_decisions"]["Q26a"]["model_source_credentials"] is False and
       cfg["product_decisions"]["Q26b"]["default"] == "live_authorized_read_only_query_for_latest",
       "Q26a/Q26b connector boundary defaults")

    library = json.loads((FORMULAS / "formula-library.json").read_text(encoding="utf-8"))
    formulas = library.get("formulas", library.get("metrics", []))
    if isinstance(formulas, dict):
        formulas = list(formulas.values())
    ids = [x.get("id") for x in formulas if isinstance(x, dict)]
    ok(len(formulas) == 120 and len(ids) == len(set(ids)), "formula library included with 120 unique stable IDs")
    for filename in ("sources.json", "cc-wfm-reference-annex.json", "cc-wfm-crosswalk.json"):
        json.loads((FORMULAS / filename).read_text(encoding="utf-8"))
    ok(True, "formula library source, CC annex and crosswalk JSON parse")

    manifest = (ROOT / "domain/packs/contact_center_wfm/manifest.yaml").read_text(encoding="utf-8")
    defs = (ROOT / "domain/packs/contact_center_wfm/definitions.yaml").read_text(encoding="utf-8")
    ok("version: 2.0.1" in manifest and "version: '2.0.1'" in defs,
       "CC/WFM manifest and definitions version aligned at 2.0.1")
    skill_files = list((ROOT / ".claude/skills").glob("*/SKILL.md"))
    ok(len(skill_files) == 23 and (ROOT / "docs/V6_SKILL_INVOCATION_MATRIX.md").is_file()
       and (ROOT / ".claude/skills/autorag-team/SKILL.md").is_file(),
       "22 inherited skills plus manual v6.2 autorag-team skill preserved with invocation matrix")
    ok(not (ROOT / ".git").exists() and not (ROOT / "engine").exists(),
       "deliverable omits .git and preserves truthful no-runtime status")
    print("SUMMARY " + json.dumps({"docs_link_checked": len(seen), "skills": len(skill_files),
                                    "formulas": len(ids), "result": "PASS"}, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("SUMMARY " + json.dumps({"result": "FAIL", "error": str(exc)}, sort_keys=True))
        raise
