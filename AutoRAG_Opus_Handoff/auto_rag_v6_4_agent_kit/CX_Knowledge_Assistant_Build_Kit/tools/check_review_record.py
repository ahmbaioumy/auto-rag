"""Offline structural validation for staged review packets; never grants owner approval."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

PREWORK_STEPS = ["need_value", "reuse_search", "security_review", "committee"]
HANDOFF_STEPS = PREWORK_STEPS + ["authorization"]
FINAL_STEPS = HANDOFF_STEPS + ["worker", "validator", "auditor", "challenger", "client_proxy", "end_user_advocate", "area_manager", "pm_last"]
# OWN-09 Tier-S: 2-reviewer panel -> PM handoff -> worker -> validator -> combined auditor+challenger -> PM-last.
FINAL_STEPS_S = HANDOFF_STEPS + ["worker", "validator", "auditor_challenger", "pm_last"]
TIERS = {"S", "F"}  # missing "tier" means Tier-F (full Q28 chain)
# Tier-S may not touch these areas (OWN-09): such work must use Tier-F.
REQUIRED_DIMENSIONS = {"technical_reuse", "value"}
VALID_DIMENSIONS = REQUIRED_DIMENSIONS | {"security_offline"}
# Risk strings are normalized (lowercase; any run of non-alphanumerics -> "_") before matching, so
# "ACL/security", "gate exits", "Gate-Exit" and "DATA" all match; each word of a phrase is matched too.
NEED_SECURITY = {"data", "dependency", "dependencies", "offline", "permission", "permissions", "packaging", "acl", "security", "acl_security"}
TIER_F_TRIGGERS = NEED_SECURITY | {"ui", "gate", "gate_exit", "gate_exits"}
PLACEHOLDERS = {"tbd", "tba", "todo", "n/a", "na", "n_a", "none", "null", "nil", "placeholder", "unknown", "tbc", "x", "xx", "xxx", "-", "--", "?", "??", "...", "test", "string", "foo", "bar"}
FORBIDDEN = {"production_access", "source_write", "runtime_network", "credentials_in_prompt", "publish", "system_setting_change"}


def _nonempty(value: Any) -> bool:
    """A real string: not blank/whitespace and not a placeholder such as TBD, N/A or none."""
    return isinstance(value, str) and bool(value.strip()) and value.strip().lower() not in PLACEHOLDERS


def _norm_risk(value: Any) -> set[str]:
    """Normalized forms of one risk string: the whole phrase plus each word."""
    if not isinstance(value, str):
        return set()
    words = [w for w in re.split(r"[^a-z0-9]+", value.lower()) if w]
    return ({"_".join(words)} | set(words)) if words else set()


def _risk_hits(risk: list, wanted: set[str]) -> bool:
    return any(_norm_risk(x) & wanted for x in risk)


def _tier(record: dict) -> str:
    tier = record.get("tier", "F") if isinstance(record, dict) else "F"
    return tier if tier in TIERS else "F"


def _final_steps(record: dict) -> list[str]:
    return FINAL_STEPS_S if _tier(record) == "S" else FINAL_STEPS


def _pathlike(value: Any) -> bool:
    """Kit-style file path: every segment real, last segment has a file extension (so 'N/A' fails)."""
    if not _nonempty(value):
        return False
    text = re.sub(r"(?::\d+(?:[-,]\d+)*|#\S*)$", "", value.strip().replace("\\", "/"))
    segments = text.split("/")
    if any(not seg.strip() or seg.strip().lower() in PLACEHOLDERS for seg in segments):
        return False
    return re.search(r"\.[A-Za-z0-9]+$", segments[-1]) is not None and not text.startswith("/")


KIT_ROOT = Path(__file__).resolve().parents[1]


def _kit_maps(kit_root: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Return (inner_map, outer_map) of path -> status (ALLOWED/RESTRICTED/HISTORICAL) from docs/KIT_FILE_MAP.md."""
    try:
        text = (kit_root / "docs" / "KIT_FILE_MAP.md").read_text(encoding="utf-8-sig")
    except OSError:
        return {}, {}
    inner: dict[str, str] = {}
    outer: dict[str, str] = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        status = next((c for c in cells if c in ("ALLOWED", "RESTRICTED", "HISTORICAL")), None)
        if status and line.lstrip().startswith("|"):
            for path in re.findall(r"`([^`]+)`", cells[0]):
                if path.startswith("CX_Knowledge_Assistant_Build_Kit/"):
                    inner[path.removeprefix("CX_Knowledge_Assistant_Build_Kit/")] = status
                else:
                    outer[path] = status
    return inner, outer


def _kit_map(kit_root: Path) -> dict[str, str]:
    """Kit path -> status (ALLOWED/RESTRICTED/HISTORICAL) from docs/KIT_FILE_MAP.md; empty if unreadable."""
    inner, outer = _kit_maps(kit_root)
    return {**outer, **inner}


def _clean_source(value: str) -> str:
    return re.sub(r"(?::\d+(?:[-,]\d+)*|#\S*)$", "", value.strip().replace("\\", "/"))


def _validate_sources_in_map(sources: list, kit_root: Path) -> list[str]:
    errors: list[str] = []
    inner_map, outer_map = _kit_maps(kit_root)
    if not inner_map and not outer_map:
        return ["docs/KIT_FILE_MAP.md is missing or unreadable; sources_used cannot be verified"]
    for src in sources:
        rel = _clean_source(src)
        outer_rel = rel.removeprefix("../") if rel.startswith("../") else rel
        if rel in inner_map:
            if not (kit_root / rel).is_file():
                errors.append(f"sources_used path does not exist in the kit: {rel}")
            elif inner_map[rel] == "HISTORICAL":
                errors.append(f"sources_used cites a HISTORICAL file (never build from it): {rel}")
        elif outer_rel in outer_map:
            if not (kit_root.parent / outer_rel).is_file():
                errors.append(f"sources_used path does not exist in the kit: {rel}")
            elif outer_map[outer_rel] == "HISTORICAL":
                errors.append(f"sources_used cites a HISTORICAL file (never build from it): {rel}")
        else:
            if not (kit_root / rel).is_file() and not (kit_root.parent / outer_rel).is_file():
                errors.append(f"sources_used path does not exist in the kit: {rel}")
            else:
                errors.append(f"sources_used path is not listed in KIT_FILE_MAP.md: {rel}")
    return errors


def _validate_traceability(record: dict, final: bool, kit_root: Path = KIT_ROOT) -> list[str]:
    """skills_required + sources_used on every phase; skills_applied + own10_check only in final records
    (rejected as pre-claims in preflight/handoff/no-build packets)."""
    errors: list[str] = []
    for key in ("skills_required", "sources_used") + (("skills_applied",) if final else ()):
        value = record.get(key)
        if not isinstance(value, list) or not value or not all(_nonempty(x) for x in value):
            errors.append(f"{key} must be a non-empty list of non-empty strings")
    sources = record.get("sources_used")
    if isinstance(sources, list) and sources:
        if not all(_pathlike(x) for x in sources):
            errors.append("sources_used entries must be kit file paths")
        else:
            errors.extend(_validate_sources_in_map(sources, kit_root))
    if not final:
        if record.get("skills_applied") not in (None, []):
            errors.append("skills_applied cannot be pre-claimed before the worker has run (final record only)")
        if "own10_check" in record:
            errors.append("own10_check cannot be pre-claimed before the worker has run (final record only)")
        return errors
    required, applied = record.get("skills_required"), record.get("skills_applied")
    if isinstance(required, list) and isinstance(applied, list):
        missing = sorted(x for x in required if _nonempty(x) and x not in applied)
        if missing:
            errors.append("skills_required not in skills_applied: " + ", ".join(missing))
    own10 = record.get("own10_check")
    if not isinstance(own10, dict):
        errors.append("own10_check must be an object with no_hardcoded_values, all_settings_admin_editable and evidence")
    else:
        for key in ("no_hardcoded_values", "all_settings_admin_editable"):
            if not isinstance(own10.get(key), bool):
                errors.append(f"own10_check.{key} must be true or false")
        if "manual_and_glossary_verified" in own10 and not isinstance(own10.get("manual_and_glossary_verified"), bool):
            errors.append("own10_check.manual_and_glossary_verified must be true or false")
        ev = own10.get("evidence")
        if not isinstance(ev, list) or not ev or not all(_nonempty(x) for x in ev):
            errors.append("own10_check.evidence must be a non-empty list of strings")
    return errors


def scope_body(record: dict) -> dict:
    """What scope_hash covers: the work order plus tier, skills_required and sources_used (no post-vote tampering)."""
    wo = record.get("work_order") if isinstance(record.get("work_order"), dict) else {}
    return {
        "work_order": {k: v for k, v in wo.items() if k != "scope_hash"},
        "tier": record.get("tier", "F"),
        "skills_required": record.get("skills_required"),
        "sources_used": record.get("sources_used"),
    }


def scope_hash_of(record: dict) -> str:
    return hashlib.sha256(json.dumps(scope_body(record), sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _hash(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _validate_common(record: dict, expected_steps: list[str], phase: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(record, dict):
        return ["record must be a JSON object"]
    if record.get("tier", "F") not in TIERS:
        errors.append("tier must be S or F when present")
    tier = _tier(record)
    errors.extend(_validate_traceability(record, expected_steps in (FINAL_STEPS, FINAL_STEPS_S)))
    wo = record.get("work_order")
    if not isinstance(wo, dict):
        return ["work_order must be a JSON object"]
    for key in ("id", "need", "value_target", "no_value_condition", "reuse_search", "security_review", "artifact_hashes"):
        if key not in wo or wo[key] in (None, "", [], {}) or (isinstance(wo[key], str) and not _nonempty(wo[key])):
            errors.append(f"missing work_order.{key}")
    artifact_hashes = wo.get("artifact_hashes")
    if not isinstance(artifact_hashes, dict) or not artifact_hashes or any(not _hash(v) for v in artifact_hashes.values()):
        errors.append("artifact_hashes must map at least one path to lowercase SHA-256")
    scope_hash = wo.get("scope_hash", "")
    if not _hash(scope_hash):
        errors.append("scope_hash must be lowercase SHA-256")
    else:
        if scope_hash_of(record) != scope_hash:
            errors.append("work-order content changed after scope hash (the hash covers work_order, tier, skills_required and sources_used); re-freeze and re-review")
    reuse = wo.get("reuse_search")
    if not isinstance(reuse, dict) or reuse.get("status") != "complete":
        errors.append("reuse search is not complete")
    sec = wo.get("security_review")
    if not isinstance(sec, dict):
        sec = {}
        errors.append("security_review must be an object")
    if sec.get("status") != "complete":
        errors.append("security/offline review is not complete")
    unsafe = sec.get("unsafe_flags", [])
    if not isinstance(unsafe, list) or unsafe:
        errors.append("unsafe review flags are present or malformed")
    if isinstance(unsafe, list) and set(x for x in unsafe if isinstance(x, str)) & FORBIDDEN:
        errors.append("forbidden security flags are present")
    risk = wo.get("risk_dimensions")
    if not isinstance(risk, list) or not risk or not all(_nonempty(x) for x in risk):
        errors.append("risk_dimensions must be a non-empty list of nonempty strings (use [\"docs\"] for Tier-S docs-only work)")
        risk = []

    reviews = record.get("reviews")
    low, high = (2, 2) if tier == "S" else (2, 4)
    if not isinstance(reviews, list) or not low <= len(reviews) <= high:
        errors.append(f"{phase} requires 2 distinct reviewers (Tier-S)" if tier == "S" else f"{phase} requires 2–4 distinct reviewers")
        reviews = []
    actors: list[str] = []
    contexts: list[str] = []
    dims: set[str] = set()
    for idx, review in enumerate(reviews):
        if not isinstance(review, dict):
            errors.append(f"review {idx} must be an object")
            continue
        actor, context = review.get("actor"), review.get("context_id")
        if not _nonempty(actor):
            errors.append(f"review {idx} actor is missing")
        else:
            actors.append(actor)
        if not _nonempty(context):
            errors.append(f"review {idx} context_id is missing")
        else:
            contexts.append(context)
        review_dims = review.get("dimensions")
        if not isinstance(review_dims, list) or not review_dims or not all(x in VALID_DIMENSIONS for x in review_dims):
            errors.append(f"review {idx} dimensions are malformed")
        else:
            dims.update(review_dims)
        evidence = review.get("evidence")
        if not isinstance(evidence, list) or not evidence or not all(_nonempty(x) for x in evidence):
            errors.append(f"review {idx} missing direct evidence")
        if review.get("vote") != "yes":
            errors.append("committee is not unanimous yes")
        if review.get("scope_hash") != scope_hash:
            errors.append("stale or mismatched reviewer scope hash")
    if len(actors) != len(set(actors)):
        errors.append("reviewer actor identities are reused")
    if len(contexts) != len(set(contexts)):
        errors.append("reviewer contexts are reused; role labels in one context are not independent")
    if not REQUIRED_DIMENSIONS <= dims:
        errors.append("committee lacks technical/reuse or value coverage")
    if tier == "S" and _risk_hits(risk, TIER_F_TRIGGERS):
        errors.append("Tier-S cannot cover data/ACL/security/dependency/offline/permissions/packaging/UI/gate-exit work; use Tier-F")
    if tier == "S" and "security_offline" in dims:
        errors.append("Tier-S panel is technical_reuse + value only")
    if _risk_hits(risk, NEED_SECURITY) and "security_offline" not in dims:
        errors.append("committee lacks required security/offline coverage")
    if record.get("no_value_condition_met") not in (None, False, True):
        errors.append("no_value_condition_met must be boolean when present")

    events = record.get("events")
    if not isinstance(events, list):
        errors.append("events must be a list")
        events = []
    steps = [e.get("step") if isinstance(e, dict) else None for e in events]
    if steps != expected_steps:
        errors.append(f"{phase} events must be exactly: " + ", ".join(expected_steps))
    event_actors: list[str] = []
    for idx, event in enumerate(events):
        if not isinstance(event, dict):
            errors.append(f"event {idx} must be an object")
            continue
        if not _nonempty(event.get("actor")):
            errors.append(f"event {idx} actor is missing")
        else:
            event_actors.append(event["actor"])
        if event.get("scope_hash") != scope_hash:
            errors.append("event scope hash mismatch")
    if set(event_actors) & set(actors):
        errors.append("reviewer context is reused for a workflow action")
    if expected_steps not in (FINAL_STEPS, FINAL_STEPS_S) and len(event_actors) != len(set(event_actors)):
        errors.append("pre-worker workflow actors must be distinct")

    evidence = record.get("evidence")
    if not isinstance(evidence, list) or not evidence or not all(_nonempty(x) for x in evidence):
        errors.append("no direct evidence paths/outputs recorded")
    return errors


def _validate_authorization(record: dict) -> list[str]:
    errors: list[str] = []
    wo = record["work_order"]
    auth = record.get("worker_authorization")
    if not isinstance(auth, dict):
        return ["worker_authorization object is required"]
    if auth.get("authorized") is not True:
        errors.append("PM has not explicitly authorized one worker")
    if auth.get("actor_role") != "pm_orchestrator" or not _nonempty(auth.get("actor")):
        errors.append("worker authorization must be an explicit PM/orchestrator action")
    if not _nonempty(auth.get("at_utc")):
        errors.append("worker authorization timestamp is missing")
    if auth.get("status") != "pm_authorized_prework_complete":
        errors.append("authorization status must record completed prework review")
    if auth.get("work_order_id") != wo.get("id"):
        errors.append("worker authorization work-order id mismatch")
    if auth.get("scope_hash") != wo.get("scope_hash"):
        errors.append("worker authorization scope hash mismatch")
    if not _nonempty(auth.get("worker_actor")):
        errors.append("authorized worker identity is missing")
    events = record.get("events", [])
    auth_event = next((e for e in events if isinstance(e, dict) and e.get("step") == "authorization"), None)
    worker_event = next((e for e in events if isinstance(e, dict) and e.get("step") == "worker"), None)
    if auth_event and auth_event.get("actor") != auth.get("actor"):
        errors.append("authorization event actor does not match PM authorization record")
    if worker_event and worker_event.get("actor") != auth.get("worker_actor"):
        errors.append("worker event actor does not match named worker authorization")
    if auth.get("actor") == auth.get("worker_actor") and _nonempty(auth.get("actor")):
        errors.append("PM cannot authorize themselves as the worker")
    reviewers = {r.get("actor") for r in record.get("reviews", []) if isinstance(r, dict)}
    if auth.get("actor") in reviewers or auth.get("worker_actor") in reviewers:
        errors.append("reviewer cannot authorize or implement the reviewed change")
    pm_events = [e for e in events if isinstance(e, dict) and e.get("step") in {"authorization", "pm_last"}]
    if len(pm_events) >= 2 and pm_events[0].get("actor") != pm_events[-1].get("actor"):
        errors.append("PM-last recommendation must use the same orchestrator identity as authorization")
    return errors


def _validate_unauthed(record: dict) -> list[str]:
    wo = record["work_order"]
    auth = record.get("worker_authorization")
    if not isinstance(auth, dict):
        return ["worker_authorization object is required"]
    errors = []
    if auth.get("authorized") is not False:
        errors.append("pre-worker packet must have worker_authorization.authorized=false")
    if auth.get("work_order_id") != wo.get("id") or auth.get("scope_hash") != wo.get("scope_hash"):
        errors.append("unapproved authorization record must bind to this work order and scope hash")
    if auth.get("actor") not in ("", None) or auth.get("worker_actor") not in ("", None):
        errors.append("pre-worker packet cannot contain an authorizer or named worker")
    if auth.get("status") != "not_authorized_preflight_only":
        errors.append("pre-worker authorization status must be not_authorized_preflight_only")
    return errors


def check_preflight(record: dict) -> list[str]:
    """Check pre-worker need/reuse/security/unanimous-review packet only."""
    errors = _validate_common(record, PREWORK_STEPS, "preflight")
    if errors:
        return errors
    errors.extend(_validate_unauthed(record))
    if record.get("no_value_condition_met") is True:
        errors.append("no-value condition is met; do not authorize implementation")
    if record.get("decision") not in (None, "not_authorized_preflight_only"):
        errors.append("preflight cannot include an implementation decision")
    return errors


def check_handoff(record: dict) -> list[str]:
    """Verify the PM-recorded handoff stage before a worker runs; this tool authorizes nothing."""
    errors = _validate_common(record, HANDOFF_STEPS, "handoff")
    if not errors:
        errors.extend(_validate_authorization(record))
        if record.get("no_value_condition_met") is True:
            errors.append("no-value condition is met; do not authorize implementation")
    return errors


FAMILY_STEPS = ("worker", "auditor", "challenger", "auditor_challenger")


def _validate_families(record: dict) -> list[str]:
    """Worker and auditor/challenger events carry model_family; they must differ unless an explicit exception is recorded."""
    errors: list[str] = []
    fam = {}
    for event in record.get("events", []):
        if isinstance(event, dict) and event.get("step") in FAMILY_STEPS:
            if not _nonempty(event.get("model_family")):
                errors.append(f"{event.get('step')} event is missing model_family")
            else:
                fam[event["step"]] = event["model_family"].strip().lower()
    if errors or "worker" not in fam:
        return errors
    exc = record.get("owner_exception")
    emergency = record.get("emergency_same_family")
    if emergency is not None and not isinstance(emergency, bool):
        errors.append("emergency_same_family must be true or false when present")
    if exc is not None and not _nonempty(exc):
        errors.append("owner_exception must be a meaningful string (owner order or evidence) when present")
    allowed = emergency is True or _nonempty(exc)
    for step in ("auditor", "challenger", "auditor_challenger"):
        if step in fam and fam[step] == fam["worker"] and not allowed:
            errors.append(f"{step} has the same model_family as the worker (no model reviews its own work); record owner_exception or emergency_same_family")
    return errors


def check(record: dict) -> list[str]:
    """Validate the complete post-work record; structural validity is never approval."""
    no_build = record.get("decision") == "no_build"
    errors = _validate_common(record, PREWORK_STEPS if no_build else _final_steps(record), "no-build record" if no_build else "final record")
    if errors:
        return errors
    if no_build:
        if record.get("no_value_condition_met") is not True:
            errors.append("no_build requires a documented met no-value condition")
        errors.extend(_validate_unauthed(record))
        if errors:
            return errors
        return []
    if record.get("no_value_condition_met") is True:
        errors.append("no-value condition cannot authorize build; decision must be no_build")
    errors.extend(_validate_authorization(record))
    own10 = record.get("own10_check", {})
    if own10.get("no_hardcoded_values") is not True or own10.get("all_settings_admin_editable") is not True:
        errors.append("OWN-10 check failed: hard-coded values or settings not admin-editable")
    risk = record.get("work_order", {}).get("risk_dimensions", [])
    if isinstance(risk, list) and _risk_hits(risk, {"ui", "gate", "gate_exit", "gate_exits"}):
        if own10.get("manual_and_glossary_verified") is not True:
            errors.append("OWN-10 check failed: manual_and_glossary_verified must be true when risk_dimensions includes ui or gate_exit")
    errors.extend(_validate_families(record))
    downstream = [e for e in record["events"] if e["step"] in set(_final_steps(record)[len(HANDOFF_STEPS):])]
    change_hashes = [e.get("change_hash") for e in downstream]
    if any(not _hash(h) for h in change_hashes):
        errors.append("worker and downstream events require SHA-256 change hash")
    elif len(set(change_hashes)) != 1:
        errors.append("implementation artifact changed after worker; downstream reviews are stale")
    # The same orchestrator may authorize the handoff and make the last recommendation.
    actors = [e.get("actor") for e in record["events"]]
    allowed_repeat = record.get("worker_authorization", {}).get("actor")
    repeats = {a for a in actors if actors.count(a) > 1}
    if repeats - {allowed_repeat} or any(actors.count(a) != 2 for a in repeats):
        errors.append("workflow actors are reused outside the PM authorization/pm_last pair")
    rue = record.get("real_user_evidence")
    if rue is not None and (not isinstance(rue, list) or not all(_nonempty(x) for x in rue)):
        errors.append("real_user_evidence must be a list of meaningful strings")
    if record.get("client_acceptance") == "real" and not (isinstance(rue, list) and rue and all(_nonempty(x) for x in rue)):
        errors.append("real client acceptance lacks real user evidence")
    if record.get("client_acceptance") not in {"simulated", "real", "not_run"}:
        errors.append("client acceptance must be explicitly simulated/real/not_run")
    if record.get("decision") not in {"structurally_valid_not_approved", "rework", "no_build", "reject"}:
        errors.append("invalid decision state")
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("record", type=Path)
    phase = ap.add_mutually_exclusive_group()
    phase.add_argument("--preflight", action="store_true", help="validate reviews only; worker authorization is false and absent")
    phase.add_argument("--handoff", action="store_true", help="verify explicit PM authorization before worker; this checker does not authorize")
    args = ap.parse_args()
    data = json.loads(args.record.read_text(encoding="utf-8"))
    if args.preflight:
        errors, passed = check_preflight(data), "PREFLIGHT_COMPLETE_NOT_AUTHORIZED"
    elif args.handoff:
        errors, passed = check_handoff(data), "WORKER_HANDOFF_READY_PM_AUTHORIZATION_RECORDED_NOT_TOOL_APPROVAL"
    else:
        errors, passed = check(data), "NO_BUILD_RECORDED" if data.get("decision") == "no_build" else "STRUCTURALLY_VALID_NOT_APPROVED"
    if errors:
        print("STRUCTURALLY_INVALID")
        for error in errors:
            print(f"- {error}")
        return 1
    print(passed)
    print("Structural validation does not prove reviewer independence, evidence truth, safety, correctness, user value or owner acceptance. This checker never authorizes work.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
