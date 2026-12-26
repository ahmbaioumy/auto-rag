"""Validate frozen checklist, findings, and exact gate/module coverage using stdlib only."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUTER = ROOT.parent
AUDIT = ROOT / "audit"
EXPECTED_AREAS = {
    "0": "0 Existing requirements/proof",
    "0a": "0a Configuration and decision traceability",
    "1": "1 Source discovery/SQL Server",
    "2": "2 Semantic/metric layer",
    "3": "3 File extraction/OCR/chunking",
    "4": "4 Lexical/exact lookup",
    "5": "5 Vector/hybrid/fusion",
    "6": "6 Embedding/multilingual",
    "7": "7 Rerank",
    "8": "8 Local model adapter",
    "9": "9 Authorization/cache/egress",
    "10": "10 Freshness and authority priority",
    "11": "11 Mixed-source planning",
    "12": "12 UI/setup",
    "13": "13 Independent verification/output",
    "14": "14 GPT/local comparison",
    "15": "15 Scale/latency",
    "16": "16 Reporting/skills/industry packs",
}
EXPECTED_GATES = {f"G{i}" for i in range(11)}
ALLOWED_ARTIFACT = {"pass", "partial", "fail", "unverified"}


def check_data(checklist: dict[str, Any], ledger: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    checks = checklist.get("checks")
    findings = ledger.get("checks")
    if not isinstance(checks, list):
        return ["external checklist checks must be an array"]
    if not isinstance(findings, list):
        return ["readiness ledger checks must be an array"]
    check_ids = [r.get("id") for r in checks if isinstance(r, dict)]
    finding_ids = [r.get("id") for r in findings if isinstance(r, dict)]
    if len(check_ids) != 20 or set(check_ids) != {f"EXT-{i:02}" for i in range(1, 21)}:
        errors.append("expected each frozen external check EXT-01 through EXT-20 exactly once")
    if len(finding_ids) != 20 or set(finding_ids) != set(check_ids):
        errors.append("ledger must have exactly one finding for each checklist ID")
    areas_found: set[str] = set()
    gates_found: set[str] = set()
    for row in checks:
        if not isinstance(row, dict):
            errors.append("external checklist row must be an object")
            continue
        if not isinstance(row.get("source"), str) or not row["source"].startswith("https://"):
            errors.append(f"{row.get('id')} has no direct HTTPS source")
        areas = row.get("areas", [])
        gates = row.get("gates", [])
        if not isinstance(areas, list) or not all(isinstance(x, str) for x in areas):
            errors.append(f"{row.get('id')} has malformed area mapping")
        else:
            areas_found.update(areas)
        if not isinstance(gates, list) or not set(gates) <= EXPECTED_GATES:
            errors.append(f"{row.get('id')} has malformed gate mapping")
        else:
            gates_found.update(gates)
    for aid, title in EXPECTED_AREAS.items():
        if title not in areas_found:
            errors.append(f"matrix area {aid} is not mapped by any external check")
    if gates_found != EXPECTED_GATES:
        errors.append(f"checklist does not cover all G0–G10: missing {sorted(EXPECTED_GATES - gates_found)}")
    source_ids = set(check_ids)
    for row in findings:
        if not isinstance(row, dict):
            errors.append("readiness finding must be an object")
            continue
        if row.get("runtime_verdict") != "unverified":
            errors.append(f"{row.get('id')} asserts runtime evidence absent from the v6.2 app package")
        if row.get("artifact_verdict") not in ALLOWED_ARTIFACT:
            errors.append(f"{row.get('id')} has invalid artifact verdict")
        if not all(row.get(k) for k in ("severity", "finding", "remediation", "retest", "owner", "areas", "gates", "v62_evidence")):
            errors.append(f"{row.get('id')} is missing required audit fields")
        for ev in row.get("v62_evidence", []):
            rel = ev.split("#", 1)[0].split("::", 1)[0]
            if not (OUTER / rel).is_file():
                errors.append(f"{row.get('id')} evidence file is missing: {rel}")
        if row.get("id") not in source_ids:
            errors.append(f"{row.get('id')} is not a frozen checklist item")
    owners = ledger.get("owner_adaptations")
    if not isinstance(owners, list):
        errors.append("owner_adaptations must be a separate array")
        owners = []
    owner_ids = [row.get("id") for row in owners if isinstance(row, dict)]
    if len(owner_ids) != 8 or set(owner_ids) != {f"OWN-{i:02}" for i in range(1, 9)}:
        errors.append("owner adaptation assessment must contain OWN-01 through OWN-08 exactly once")
    for row in owners:
        if not isinstance(row, dict):
            errors.append("owner adaptation finding must be an object")
            continue
        if row.get("runtime_verdict") != "unverified":
            errors.append(f"{row.get('id')} claims unobserved product runtime")
        if row.get("baseline_artifact_verdict") not in ALLOWED_ARTIFACT:
            errors.append(f"{row.get('id')} has invalid baseline artifact verdict")
        if not all(row.get(k) for k in ("severity", "finding", "retest", "owner", "evidence")):
            errors.append(f"{row.get('id')} is missing required owner-audit fields")
        for ev in row.get("evidence", []):
            rel = ev.split("#", 1)[0].split("::", 1)[0]
            if not (OUTER / rel).is_file():
                errors.append(f"{row.get('id')} evidence file is missing: {rel}")
    owner_doc = (AUDIT / "V6_3_OWNER_ADAPTATIONS.md").read_text(encoding="utf-8")
    if not all(f"OWN-{i:02}" in owner_doc for i in range(1, 9)):
        errors.append("owner-specific overlay OWN-01 through OWN-08 is incomplete")
    crosswalk = (AUDIT / "V6_3_GATE_MODULE_CROSSWALK.md").read_text(encoding="utf-8")
    if len(re.findall(r"^\|\s*(?:\d+[a-z]?)(?:\s+|\|)", crosswalk, re.M)) < 18:
        errors.append("crosswalk does not list all 18 matrix module rows")
    if not all(f"G{i}" in crosswalk for i in range(11)):
        errors.append("crosswalk is missing one or more G0–G10 gate rows")
    return errors


def main() -> int:
    checklist_path = AUDIT / "V6_3_EXTERNAL_CHECKLIST.json"
    ledger_path = AUDIT / "V6_3_READINESS_LEDGER.json"
    sum_path = AUDIT / "V6_3_EXTERNAL_CHECKLIST.sha256"
    expected = sum_path.read_text(encoding="ascii").split()[0].lower()
    actual = hashlib.sha256(checklist_path.read_bytes()).hexdigest()
    errors = [] if actual == expected else ["frozen external checklist hash mismatch"]
    checklist = json.loads(checklist_path.read_text(encoding="utf-8"))
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    errors.extend(check_data(checklist, ledger))
    if errors:
        print("V63_READINESS_CHECK_FAIL")
        for error in errors:
            print(f"- {error}")
        return 1
    print(f"V63_READINESS_CHECK_PASS external_checks=20 ledger_findings=20 mapped_matrix_rows=18 gates=11 checklist_sha256={actual}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
