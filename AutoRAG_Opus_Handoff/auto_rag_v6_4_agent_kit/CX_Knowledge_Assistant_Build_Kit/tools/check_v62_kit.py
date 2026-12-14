"""Offline packaging checks for the v6.2 governance kit; no network or installs."""
from __future__ import annotations
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = [
    "CLAUDE.md", "README.md", "HANDOFF_PROMPT.md",
    "docs/V6_2_TEAM_PLAYBOOK.md", "docs/V6_2_GATES_G0_G10.md",
    "docs/V6_2_ROLE_CATALOG.md", "docs/V6_2_MODULE_STAFFING.md",
    "docs/V6_2_SKILL_GAP_AUDIT.md", "docs/V6_2_REVIEW_PROTOCOL.md",
    "docs/V6_2_REVIEW_RECORD_SCHEMA.json", "docs/V6_2_WORK_ORDER_TEMPLATE.json",
    "docs/V6_2_SAMPLE_REVIEW_ROUND.md", "docs/OWNER_DECISIONS.md",
    "tools/check_review_record.py", "examples/review-record-example.json",
    "tests/test_review_record.py", "examples/preflight-record-example.json", ".claude/skills/autorag-team/SKILL.md",
]
AGENTS = ["client-proxy", "end-user-advocate", "business-domain-analyst", "reuse-researcher", "architecture-lead", "security-supply-chain-reviewer", "implementation-worker", "test-validator", "independent-auditor", "independent-challenger", "area-manager", "pm-gate-verifier", "senior-rag-auditor"]
READ_ONLY = ["client-proxy", "end-user-advocate", "business-domain-analyst", "reuse-researcher", "architecture-lead", "security-supply-chain-reviewer", "independent-auditor", "independent-challenger", "area-manager", "pm-gate-verifier", "senior-rag-auditor"]

def main() -> int:
    missing = [p for p in REQUIRED if not (ROOT / p).is_file()]
    agents_missing = [a for a in AGENTS if not (ROOT / ".claude" / "agents" / f"{a}.md").is_file()]
    skills = sorted(p.parent.name for p in (ROOT / ".claude" / "skills").glob("*/SKILL.md"))
    matrix = (ROOT / "docs/V6_1_REUSE_AND_BENCHMARK_MATRIX.md").read_text(encoding="utf-8")
    row_count = len(re.findall(r"^\|\s*(?:\d+[a-z]?\.)", matrix, re.M))
    errors = []
    if missing: errors.append(f"missing required files: {missing}")
    if agents_missing: errors.append(f"missing role profiles: {agents_missing}")
    if len(skills) != 23: errors.append(f"expected 23 skills (22 inherited + autorag-team), found {len(skills)}")
    if row_count != 18: errors.append(f"expected 18 engine matrix rows, found {row_count}")
    auditor = (ROOT / ".claude/agents/senior-rag-auditor.md").read_text(encoding="utf-8")
    if not re.search(r"tools:\s*Read,\s*Grep,\s*Glob\s*$", auditor, re.M): errors.append("senior auditor is not constrained to Read/Grep/Glob")
    if "APPROVED / APPROVED WITH CONDITIONS / REJECTED" in auditor or "then APPROVE or REJECT" in auditor: errors.append("senior auditor retains an approval authority conflict")
    for name in READ_ONLY:
        profile = (ROOT / ".claude/agents" / f"{name}.md").read_text(encoding="utf-8") if (ROOT / ".claude/agents" / f"{name}.md").exists() else ""
        tool_line = re.search(r"^tools:\s*(.+)$", profile, re.M)
        if not tool_line or re.search(r"\b(Edit|Write|Bash|Agent)\b", tool_line.group(1)): errors.append(f"{name} must be read-only/no nested agent tool")
    worker = (ROOT / ".claude/agents/implementation-worker.md").read_text(encoding="utf-8")
    if not re.search(r"tools:.*\b(Edit|Write|Bash)\b", worker): errors.append("implementation worker lacks actionable file/command tools")
    skill = (ROOT / ".claude/skills/autorag-team/SKILL.md").read_text(encoding="utf-8")
    if "disable-model-invocation: true" not in skill: errors.append("autorag-team skill must be manual-only")
    config = json.loads((ROOT / "docs/V6_2_REVIEW_RECORD_SCHEMA.json").read_text(encoding="utf-8"))
    del config
    if errors:
        print("V62_KIT_CHECK_FAIL")
        for e in errors: print(f"- {e}")
        return 1
    print(f"V62_KIT_CHECK_PASS files={len(REQUIRED)} roles={len(AGENTS)} skills={len(skills)} matrix_rows={row_count}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
