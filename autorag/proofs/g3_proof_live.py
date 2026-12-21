"""WO-G3-KNOW S6 `--part live`: the committed live G2 snapshot (no new SQL access) imported, published, resolved and reported.

Amendment 4: every input edge is compared with its stored counterpart through an independently written D10 mapping BEFORE any
aggregate count is written; the hidden set is enumerated independently and reconciled with the importer's; every resolver winner is
checked against an independent eligibility set; positive controls make sure a resolver that refuses everything cannot pass.
Phases are timed separately (import, publish, reconcile, resolve, render, scan); a part over its cap is FAIL, never omitted.
"""

from __future__ import annotations

import datetime as dt
import json
import tempfile
from pathlib import Path
from typing import Any

from autorag.engine import discovery
from autorag.engine import knowledge_import as ki
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_report as kp
from autorag.engine import knowledge_resolve as kr
from autorag.engine import knowledge_store as ks
from autorag.engine.config import ConfigService
from autorag.engine.join_evidence import JoinEvidence
from autorag.proofs import g3_leakscan as leak
from autorag.proofs import g3_proof_common as common
from autorag.proofs import g3_proof_lifecycle as life

# D10 as written in the plan (v4 section 3): the join-evidence label -> the stored trust level. Written here a second time on purpose.
_D10 = {"verified-proof": "verified", "inferred": "inferred", "corroboration_needed": "low", "ambiguous": "conflicting", "rejected": "not_usable"}
_NOT_USABLE = "not_usable"
_RELATION = "relationship"  # the stored kind of a join edge (knowledge_import._KIND_RELATION), written here independently
_GRAIN = "grain_candidate"


def live_config(svc: ConfigService, key: dict[str, Any]) -> Any:
    cfg = svc.load()
    return cfg.model_copy(update={
        "auto_build": cfg.auto_build.model_copy(update={"excluded_tables": list(key["excluded_tables"])}),
        "auth": cfg.auth.model_copy(update={"users_table": key["users_table"]}),
    })


def build(clock: common.Clock, tmp: Path) -> dict[str, Any]:
    """Load, import and publish the live snapshot; shared by the `live` and the `repeat` parts."""
    live = common.settings()["live"]
    svc = ConfigService()
    doc = json.loads((common.REPO_ROOT / live["snapshot_file"]).read_text(encoding="utf-8"))
    key = json.loads((common.REPO_ROOT / live["independent_key"]).read_text(encoding="utf-8"))
    with clock.phase("load"):
        snapshot = discovery.read_snapshot(doc["structure"])
        evidence = JoinEvidence.model_validate(doc["relationships"])
    with clock.phase("import"):
        result = ki.import_knowledge(config=live_config(svc, key), config_service=svc, snapshot=snapshot, snapshot_label=live["label"], relationships=evidence)
    store = ks.KnowledgeStore(common.store_settings(tmp / "live_store"))
    with clock.phase("publish"):
        published = store.publish_items(result.items, hidden_names=result.hidden_names)
    return {"doc": doc, "key": key, "result": result, "store": store, "published": published, "svc": svc}


def reconcile_edges(doc: dict[str, Any], key: dict[str, Any], items: list[km.KnowledgeItem], rejected_relations: int) -> dict[str, Any]:
    hidden_tables = {n.lower() for n in key["excluded_tables"]} | {key["users_table"].lower()}
    sensitive = {(t["name"].lower(), c["name"].lower()) for t in doc["structure"]["tables"] for c in t["columns"] if c.get("sensitive")}
    sensitive |= {(r["table"].lower(), r["column"].lower()) for r in key["sensitive_set"]}
    relations = [i for i in items if i.kind == _RELATION]
    by_id = {i.item_id: i for i in relations}
    skipped = matched_plain = 0
    wrong: list[str] = []
    expected_hidden: list[tuple[Any, ...]] = []
    expected_usable: dict[str, bool] = {}
    for edge in doc["relationships"]["edges"]:
        from_t, to_t = edge["from_table"].lower(), edge["to_table"].lower()
        if from_t in hidden_tables or to_t in hidden_tables:
            skipped += 1
            continue
        refs = any((from_t, c.lower()) in sensitive for c in edge["from_cols"]) or any((to_t, c.lower()) in sensitive for c in edge["to_cols"])
        trust = _D10.get(edge["trust_level"], _NOT_USABLE)
        usable = bool(edge["accepted"]) and trust != _NOT_USABLE and not refs
        subject = f"{edge['from_schema']}.{edge['from_table']}->{edge['to_schema']}.{edge['to_table']}"
        shape = (subject, edge["cardinality"], bool(edge["accepted"]), trust, usable)
        if refs:
            expected_hidden.append((subject, f"{edge['from_schema']}.{edge['from_table']}", f"{edge['to_schema']}.{edge['to_table']}", edge["cardinality"], bool(edge["accepted"]), trust, usable))
            continue
        stored = by_id.get(f"{_RELATION}:{edge['rel_id']}")
        if stored is None:
            wrong.append("missing")
            continue
        matched_plain += 1
        expected_usable[stored.item_id] = usable
        got = (stored.subject, stored.content.get("cardinality"), stored.content.get("accepted"), stored.trust_level, stored.usable)
        ends = (stored.content.get("from"), stored.content.get("to")) == (f"{edge['from_schema']}.{edge['from_table']}", f"{edge['to_schema']}.{edge['to_table']}")
        cols = (stored.content.get("from_cols"), stored.content.get("to_cols")) == (list(edge["from_cols"]), list(edge["to_cols"]))
        rel_id_ok = stored.content.get("rel_id") == edge["rel_id"]
        if got != shape or not ends or not cols or not rel_id_ok:
            wrong.append("different")
    hidden_rels = [i for i in relations if i.source and i.source.hidden_refs]
    stored_hidden = sorted((i.subject, i.content.get("from"), i.content.get("to"), i.content.get("cardinality"), i.content.get("accepted"), i.trust_level, i.usable) for i in hidden_rels)
    hidden_clean = all(i.content.get("hidden_refs") and "from_cols" not in i.content and "to_cols" not in i.content and "rel_id" not in i.content for i in hidden_rels)
    hidden_equal = sorted(expected_hidden) == stored_hidden and hidden_clean
    total_input = len(doc["relationships"]["edges"])
    labels: dict[str, int] = {}
    for i in relations:
        labels[str(i.trust_level)] = labels.get(str(i.trust_level), 0) + 1
    return {
        "per_edge": {"input_edges": total_input, "skipped_hidden_endpoint": skipped, "matched_visible": matched_plain, "expected_hidden_reference": len(expected_hidden),
                     "stored_hidden_reference": len(stored_hidden), "hidden_reference_equal": hidden_equal, "wrong_or_missing": len(wrong)},
        "totals": {"input": total_input, "accounted": skipped + matched_plain + len(expected_hidden) + rejected_relations, "stored_relation_items": len(relations),
                   "stored_expected": matched_plain + len(expected_hidden), "importer_rejected_relations": rejected_relations},
        "stored_trust_labels": dict(sorted(labels.items())),
        "usable_relations": sum(1 for v in expected_usable.values() if v), "expected_usable": expected_usable,
    }


def eligibility(items: list[km.KnowledgeItem], expected_usable: dict[str, bool], as_of: dt.date, rs: kr.ResolveSettings, min_positive: int) -> dict[str, Any]:
    """Resolve every subject; each winner must be in the independent eligibility set; positive controls must resolve."""
    reader = life._Fixed(items)
    subjects: dict[str, list[km.KnowledgeItem]] = {}
    for item in items:
        subjects.setdefault(item.subject, []).append(item)

    def eligible(item: km.KnowledgeItem) -> bool:
        if item.kind == _RELATION:
            return expected_usable.get(item.item_id, False)
        return item.traceable and item.usable and item.trust_level != _NOT_USABLE

    bad_winner = positives = positive_ok = negatives = negative_ok = resolved = 0
    for subject, group in subjects.items():
        out = kr.resolve(subject, {}, as_of, reader, rs)
        good = [i for i in group if eligible(i)]
        if out.status == "resolved":
            resolved += 1
            bad_winner += sum(1 for w in out.winner_ids if w not in {i.item_id for i in good})
        if len(good) == 1 and len(group) == 1:
            positives += 1
            positive_ok += 1 if out.status == "resolved" and out.winner_ids == (good[0].item_id,) else 0
        if not good:
            negatives += 1
            negative_ok += 1 if out.status != "resolved" else 0
    return {"subjects": len(subjects), "resolved": resolved, "winners_outside_eligibility": bad_winner, "positive_controls": positives, "positive_controls_resolved": positive_ok,
            "negative_controls": negatives, "negative_controls_refused": negative_ok, "min_positive_controls": min_positive}


def run(checks: common.Checks, clock: common.Clock, out_dir: Path) -> dict[str, Any]:
    cfg = common.settings()
    as_of = dt.date.fromisoformat(cfg["as_of"])
    live = cfg["live"]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_name:
        built = build(clock, Path(tmp_name))
        doc, key, result, store, published, svc = (built[k] for k in ("doc", "key", "result", "store", "published", "svc"))
        with store.reader_for(published.gen_id) as pinned:
            items = pinned.read_items()  # published-generation items only
        kinds: dict[str, int] = {}
        for item in items:
            kinds[item.kind] = kinds.get(item.kind, 0) + 1
        checks.add("live_imported", len(items) > 0 and kinds.get(_RELATION, 0) > 0 and kinds.get(_GRAIN, 0) > 0 and store.verify_generation(published.gen_id).ok,
                   items=len(items), kinds=dict(sorted(kinds.items())), rejected=len(result.rejected))

        independent = leak.live_names(doc["structure"], key)
        rec = leak.reconcile(independent, result.hidden_names, leak.live_hidden_table_columns(key))
        checks.add("hidden_set_reconciled", rec["importer_only"] == 0 and rec["independent_only_unexplained"] == 0 and rec["importer_subset_of_independent"], **rec)

        with clock.phase("reconcile"):
            rejected_relations = sum(1 for r in result.rejected if str(r.item_id).startswith("relation"))
            edges = reconcile_edges(doc, key, items, rejected_relations)
        per = edges["per_edge"]
        checks.add("edge_reconciliation", per["wrong_or_missing"] == 0 and per["hidden_reference_equal"] and per["matched_visible"] > 0, **per, stored_trust_labels=edges["stored_trust_labels"], usable_relations=edges["usable_relations"])
        checks.add("edge_totals", edges["totals"]["input"] == edges["totals"]["accounted"] and edges["totals"]["stored_relation_items"] == edges["totals"]["stored_expected"], **edges["totals"])

        rs = kr.ResolveSettings.from_config(svc)
        with clock.phase("resolve"):
            elig = eligibility(items, edges["expected_usable"], as_of, rs, int(live["min_positive_controls"]))
        checks.add("resolution_eligibility", elig["winners_outside_eligibility"] == 0 and elig["negative_controls_refused"] == elig["negative_controls"], **elig)
        checks.add("positive_controls", elig["positive_controls"] >= elig["min_positive_controls"] and elig["positive_controls_resolved"] == elig["positive_controls"], **elig)

        with clock.phase("render"):
            report = kp.write_report(items, out_dir, hidden_names=result.hidden_names, file_name="knowledge_report_live_g2.html", as_of=as_of, config_service=svc, generation=published.gen_id)
        coverage = life.report_coverage(report.read_text(encoding="utf-8"), items, as_of, svc, rs, result.hidden_names)
        checks.add("report_coverage", coverage["complete"], **coverage)

        with clock.phase("scan"):
            gen_files = [(p.relative_to(store.root).as_posix(), p.read_bytes()) for p in sorted(store.root.rglob("*")) if p.is_file() and p.suffix == ".json"]
            scan = leak.scan_files([(report.name, report.read_bytes()), *gen_files], independent)
        checks.add("hidden_scan_report", scan["clean"] and scan["files_scanned"] >= cfg["thresholds"]["min_live_files_scanned"], **scan)

        manifest = (store.gen_dir(published.gen_id) / ks.MANIFEST_NAME).read_bytes()
        common.write_bytes(out_dir / "live_gen_manifest.json", manifest)
        summary = {
            "snapshot_file_sha256": common.sha256_file(common.REPO_ROOT / live["snapshot_file"]), "generation": published.gen_id, "items": len(items), "kinds": dict(sorted(kinds.items())),
            "edges": {k: v for k, v in edges.items() if k != "expected_usable"}, "eligibility": elig, "rejected_by_importer": len(result.rejected),
            "hidden_names_importer": len(result.hidden_names), "hidden_ids_assigned": result.hidden_count,
        }
        common.write_json(out_dir / "live_import_summary.json", summary)
        data = {"summary_file": "live_import_summary.json", "scan": scan, "determinism": {
            "items_sha256": common.sha256_file(store.gen_dir(published.gen_id) / ks.ITEMS_FILE_NAME), "manifest_sha256": common.sha256_bytes(manifest), "report_sha256": common.sha256_file(report)}}
    return data
