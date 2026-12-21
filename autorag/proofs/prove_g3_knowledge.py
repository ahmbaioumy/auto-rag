"""WO-G3-KNOW S6 proof: `python -m autorag.proofs.prove_g3_knowledge --part metrics|lifecycle|live|repeat|all|inventory|finalize|verify|final_scan`.

Each proof part runs in its own foreground process, under its own wall-time cap (settings file): a part over its cap is FAIL, never
omitted. `all` does not recompute anything: it joins the part files, requires every expected check id to be present and passed, and
binds the parts to the tested revision. Evidence goes to PROJECT_HQ/WORK_ORDERS/g3_evidence/ as LF-only UTF-8 files.

The proof reads the answer key and the oracle; the engine never does (checked here by an import-graph run and a static scan).
No network, no model, no SQL Server access: every proof process installs and measures its guards before it does anything else.
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import sqlglot
import yaml

from autorag.engine import knowledge_resolve as kr
from autorag.engine import knowledge_store as ks
from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService
from autorag.proofs import g3_leakscan as leak
from autorag.proofs import g3_proof_common as common
from autorag.testsupport import g3_fixture, g3_metric_model, g3_oracle

_KEY_PATH = common.KEY_PATH
_BENCHMARK = (
    common.REPO_ROOT / "AutoRAG_Opus_Handoff" / "auto_rag_v6_4_agent_kit" / "CX_Knowledge_Assistant_Build_Kit" / "docs" / "V6_1_BENCHMARK_RESULTS.md"
)
_SQLITE = "sqlite"
_PARTS = ("metrics", "lifecycle", "live", "repeat")
SUMS_NAME = "SHA256SUMS.txt"
_ORACLE_CASES = "oracle_numeric_cases"


class _Counting:
    def __init__(self, path: Path) -> None:
        self.conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        self.statements = 0
        self.conn.set_trace_callback(self._count)

    def _count(self, _sql: str) -> None:
        self.statements += 1

    def run(self, decision: mg.Decision) -> Any:
        return self.conn.execute(decision.sql(_SQLITE)).fetchall()


def _same(actual: Any, expected: Any, tolerance: float) -> bool:
    if expected is None or actual is None:
        return actual is expected
    if isinstance(expected, int) and not isinstance(expected, bool):
        return actual == expected
    return abs(float(actual) - float(expected)) <= tolerance


def _kit_core_metric_01() -> int:
    line = next(row for row in _BENCHMARK.read_text(encoding="utf-8").splitlines() if common.settings()["kit_benchmark_line"] in row)
    return int(re.search(r"Total ([\d,]+)", line).group(1).replace(",", ""))  # type: ignore[union-attr]


# ---------------------------------------------------------------------------------------------- metrics
def run_metric_cases(db_path: Path, items: list[Any], oracle: dict[str, Any]) -> list[dict[str, Any]]:
    """The nine CORE-METRIC-02-G3 cases. `items` are the items READ BACK from a published generation; every allowed case runs its plan
    on the fixture database and must equal the oracle's independent SQL AND the frozen key; a refusal must run no SQL."""
    key = yaml.safe_load(_KEY_PATH.read_text(encoding="utf-8"))["vectors"]
    tolerance = float(ConfigService().load().get("verifier.decimal_abs_tol"))
    model = g3_metric_model.build_model()
    settings = kr.ResolveSettings.from_config()
    formula = lambda kpi: g3_metric_model.kpi_formula(items, kpi)  # noqa: E731
    day = dt.date.fromisoformat
    db = _Counting(db_path)
    results: list[dict[str, Any]] = []

    class _Reader:
        def read_items(self) -> list[Any]:
            return list(items)

    def record(case: str, ok: bool, expected: Any, actual: Any, decision: mg.Decision | None, before: int, **extra: Any) -> None:
        results.append({
            "case": case, "passed": bool(ok), "expected": expected, "actual": actual,
            "decision": None if decision is None else {"allowed": decision.allowed, "message_id": decision.message_id, "reason": decision.reason},
            "sql": decision.sql(_SQLITE) if decision is not None and decision.plan is not None else None,
            "statements_run": db.statements - before, **extra,
        })

    def allowed(case: str, decision: mg.Decision, expected: Any, oracle_value: Any, before: int, pick: Any = None, **extra: Any) -> None:
        value = pick(db.run(decision)) if decision.allowed else None
        three = _same(value, expected, tolerance) and _same(value, oracle_value, tolerance) and _same(oracle_value, expected, tolerance)
        record(case, decision.allowed and three, expected, value, decision, before, oracle=oracle_value, key=expected, product_oracle_key_equal=three, **extra)

    def refused(case: str, decision: mg.Decision, message_id: str, before: int, **extra: Any) -> None:
        ok = (not decision.allowed) and decision.plan is None and decision.message_id == message_id and db.statements == before
        record(case, ok, {"status": "refused", "message_id": message_id}, {"status": "refused" if not decision.allowed else "allowed", "message_id": decision.message_id}, decision, before, **extra)

    first = lambda rows: rows[0][0]  # noqa: E731
    plain = lambda metric, text, **more: mg.plan_metric(model, mg.Request(metric=metric, formula=text, **more), dialect=_SQLITE)  # noqa: E731

    before = db.statements
    allowed("CORE-METRIC-02-G3-01", plain("Buyer count", formula("BUYER_COUNT")), key["CORE-METRIC-02-G3-01"]["result"], oracle["CORE-METRIC-02-G3-01"], before, first)

    before = db.statements
    d = plain("Target total", formula("TARGET_TOTAL"), time_unit="day")
    refused("CORE-METRIC-02-G3-02", d, key["CORE-METRIC-02-G3-02"]["result"]["message_id"], before)
    results[-1]["oracle"] = {"status": oracle["CORE-METRIC-02-G3-02"]["status"], "message_id": oracle["CORE-METRIC-02-G3-02"]["message_id"]}
    results[-1]["passed"] = results[-1]["passed"] and results[-1]["oracle"] == {"status": "refused", "message_id": key["CORE-METRIC-02-G3-02"]["result"]["message_id"]}

    before = db.statements
    d = plain("Shipping total", formula("SHIPPING_TOTAL"), join_tables=("order_lines",))
    allowed("CORE-METRIC-02-G3-03", d, key["CORE-METRIC-02-G3-03"]["result"]["value"], oracle["CORE-METRIC-02-G3-03"]["value"], before, first,
            trap_value=key["CORE-METRIC-02-G3-03"]["result"]["trap_value"], oracle_trap_value=oracle["CORE-METRIC-02-G3-03"]["trap_value"])
    results[-1]["passed"] = results[-1]["passed"] and results[-1]["actual"] != results[-1]["trap_value"] and results[-1]["trap_value"] == results[-1]["oracle_trap_value"]

    wanted = key["CORE-METRIC-02-G3-04"]["result"]
    windows = ((day("2026-02-28"), (day("2026-02-01"), day("2026-03-01"))), (day("2026-03-01"), (day("2026-03-01"), day("2026-04-01"))))
    before, values, winners = db.statements, [], []
    for as_of, period in windows:
        out = kr.resolve("cm02_04", {}, as_of, _Reader(), settings)
        winners.append(out.winner_ids[0] if out.winner_ids else None)
        decision = mg.plan_resolved(out, items, model, metric="Net sales", period=period, dialect=_SQLITE)
        values.append(first(db.run(decision)) if decision.allowed else None)
    oracle_values = oracle["CORE-METRIC-02-G3-04-values"]
    record("CORE-METRIC-02-G3-04", values == wanted["values"] == oracle_values and winners == [r["winner_item_id"] for r in wanted["resolution"]],
           wanted["values"], values, None, before, winners=winners, oracle=oracle_values)

    before = db.statements
    allowed("CORE-METRIC-02-G3-05", plain("Sales", formula("SALES_SUM"), period=(day("2026-02-01"), day("2026-03-01"))), key["CORE-METRIC-02-G3-05"]["result"], oracle["CORE-METRIC-02-G3-05"], before, first)

    before = db.statements
    d = plain("Total balance", formula("TOTAL_BALANCE"), additivity="semi_additive:last", period=(day("2026-02-01"), day("2026-03-01")))
    allowed("CORE-METRIC-02-G3-06", d, key["CORE-METRIC-02-G3-06"]["result"], oracle["CORE-METRIC-02-G3-06"], before, first)

    before = db.statements
    allowed("CORE-METRIC-02-G3-07", plain("Fulfilment rate", formula("FULFIL_RATE")), key["CORE-METRIC-02-G3-07"]["result"], oracle["CORE-METRIC-02-G3-07"], before, first)

    before = db.statements
    out = kr.resolve("cm02_08", {}, day("2026-06-01"), _Reader(), settings)
    d = mg.plan_resolved(out, items, model, metric="Sales", dialect=_SQLITE)
    wanted_sides = sorted(s["item_id"] for s in key["CORE-METRIC-02-G3-08"]["result"]["sides"])
    refused("CORE-METRIC-02-G3-08", d, key["CORE-METRIC-02-G3-08"]["result"]["message_id"], before, sides=sorted(d.side_ids), sides_expected=wanted_sides)
    items_doc, rebuild_doc, _ = g3_oracle.load_fixture()
    oracle_conflict = g3_oracle.resolve_items([x for x in items_doc if x["subject"] == "cm02_08"], [], {}, "2026-06-01")
    results[-1]["oracle"] = {"status": oracle_conflict["status"], "message_id": oracle_conflict["message_id"], "sides": sorted(s["item_id"] for s in oracle_conflict["sides"])}
    results[-1]["passed"] = results[-1]["passed"] and sorted(d.side_ids) == wanted_sides == results[-1]["oracle"]["sides"] and oracle_conflict["message_id"] == d.message_id

    before = db.statements
    out = kr.resolve("cm02_09", {}, day("2026-06-01"), _Reader(), settings)
    d = mg.plan_resolved(out, items, model, metric="Core amount", dialect=_SQLITE)
    stated = _kit_core_metric_01()
    allowed("CORE-METRIC-02-G3-09", d, key["CORE-METRIC-02-G3-09"]["result"], oracle["CORE-METRIC-02-G3-09"], before, first, kit_value=stated)
    results[-1]["passed"] = results[-1]["passed"] and stated == key["CORE-METRIC-02-G3-09"]["result"]
    db.conn.close()
    return results


def _say(**fields: Any) -> None:
    print(json.dumps(fields, sort_keys=True))


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=common.REPO_ROOT, capture_output=True, text=True, check=False).stdout.strip()


def lineage() -> dict[str, Any]:
    """A7/B7: which commit and which bytes the key and the oracle are, and that they were committed before any resolver code."""
    key_commit = _git("log", "--diff-filter=A", "--format=%H", "--", "autorag/tests/fixtures/g3/answer_key.yaml").splitlines()[-1]
    oracle_commit = _git("log", "--diff-filter=A", "--format=%H", "--", "autorag/testsupport/g3_oracle.py").splitlines()[-1]
    resolver_commit = _git("log", "--diff-filter=A", "--format=%H", "--", "autorag/engine/knowledge_resolve.py").splitlines()[-1]
    guard_commit = _git("log", "--diff-filter=A", "--format=%H", "--", "autorag/engine/metric_guards.py").splitlines()[-1]

    def before(first: str, later: str) -> bool:
        return subprocess.run(["git", "merge-base", "--is-ancestor", first, later], cwd=common.REPO_ROOT, check=False).returncode == 0

    return {
        "answer_key_first_commit": key_commit, "oracle_first_commit": oracle_commit, "answer_key_sha256": common.sha256_file(_KEY_PATH), "oracle_sha256": common.sha256_file(common.ORACLE_PATH),
        "key_before_resolver_code": before(key_commit, resolver_commit), "oracle_before_resolver_code": before(oracle_commit, resolver_commit),
        "key_before_guard_code": before(key_commit, guard_commit), "oracle_before_guard_code": before(oracle_commit, guard_commit),
        "authors": common.settings()["notes"]["authors"],
    }


def engine_isolation() -> dict[str, Any]:
    """The engine never reads the key or the oracle: no engine file names them (static) and importing EVERY engine module in a clean
    process loads no test-support module at all (dynamic, covers direct and transitive imports)."""
    engine = common.REPO_ROOT / "autorag" / "engine"
    naming = 0
    for path in sorted(engine.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            text = ""
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = node.value
            elif isinstance(node, ast.ImportFrom):
                text = f"{node.module} {' '.join(a.name for a in node.names)}"
            elif isinstance(node, ast.Import):
                text = " ".join(a.name for a in node.names)
            if re.search(r"answer_key|g3_oracle|testsupport", text):
                naming += 1
    done = subprocess.run([sys.executable, "-B", "-m", "autorag.proofs.g3_import_probe"], cwd=common.REPO_ROOT, capture_output=True, text=True, check=False,
                          env={**os.environ, "PYTHONPATH": str(common.REPO_ROOT)})
    probe = json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else {"loaded": ["no output"], "import_failures": 1, "modules": 0}
    return {"static_engine_files_naming_key_or_oracle": naming, "clean_process_import": probe, "ok": naming == 0 and probe["loaded"] == [] and probe["modules"] > 0}


def run_metrics(checks: common.Checks, clock: common.Clock, out_dir: Path) -> dict[str, Any]:
    cfg = common.settings()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_name, common.strings_read_once():
        tmp = Path(tmp_name)
        db = g3_fixture.build_g3_sqlite(tmp / "g3.sqlite")
        store = ks.KnowledgeStore(common.store_settings(tmp / "metrics_store"))
        with clock.phase("publish"):
            imported = g3_metric_model.load_items()
            published = store.publish_items(imported, hidden_names=frozenset(g3_fixture.G3_HIDDEN_TABLES))
            with store.reader_for(published.gen_id) as reader:
                items = reader.read_items()
        checks.add("published_items_used", published.gen_id == 1 and len(items) == len(imported) > 0 and store.verify_generation(1).ok, generation=published.gen_id, items=len(items))
        with clock.phase("oracle_sql"):
            oracle = g3_oracle.numeric_results(db)
        with clock.phase("cases"):
            cases = run_metric_cases(db, items, oracle)
    ids = [c["case"] for c in cases]
    expected = cfg["expected"]["metric_cases"]
    checks.add("case_inventory", ids == expected and len(set(ids)) == len(expected) == len(cfg["expected"]["metric_cases"]), expected=len(expected), executed=len(ids))
    checks.add("all_cases_pass", all(c["passed"] for c in cases), failed=[c["case"] for c in cases if not c["passed"]])
    oracle_cases = [c for c in cases if c["case"] in cfg["expected"][_ORACLE_CASES]]
    checks.add("oracle_numeric_matches", all(c.get("product_oracle_key_equal") for c in oracle_cases if "product_oracle_key_equal" in c) and sum(1 for c in cases if "product_oracle_key_equal" in c) >= cfg["thresholds"]["min_oracle_compared"],
               compared=sum(1 for c in cases if "product_oracle_key_equal" in c))
    checks.add("key_matches", all(c["passed"] for c in cases), cases=len(cases))
    nine = next(c for c in cases if c["case"] == "CORE-METRIC-02-G3-09")
    checks.add("core_metric_01_three_way", nine["passed"] and nine["actual"] == nine["key"] == nine["oracle"] == nine["kit_value"], product=nine["actual"], key=nine["key"], oracle=nine["oracle"], kit=nine["kit_value"])
    loaded = sorted(name for name in sys.modules if name.endswith("model_adapter"))
    checks.add("no_model_adapter", loaded == [], loaded=loaded)
    lin = lineage()
    checks.add("lineage_recorded", all(lin[k] for k in ("key_before_resolver_code", "oracle_before_resolver_code", "key_before_guard_code", "oracle_before_guard_code")), **lin)
    iso = engine_isolation()
    checks.add("engine_isolated_from_oracle", iso["ok"], **iso)
    return {"sqlglot_version": sqlglot.__version__, "dialect_for_execution": _SQLITE, "cases": cases, "passed": sum(1 for c in cases if c["passed"]), "total": len(cases),
            "note": common.settings()["notes"]["g4_remaining"]}


# ---------------------------------------------------------------------------------------------- repeat
def run_repeat(checks: common.Checks, clock: common.Clock, out_dir: Path) -> dict[str, Any]:
    from autorag.engine import knowledge_report as kp
    from autorag.proofs import g3_proof_lifecycle as life
    from autorag.proofs import g3_proof_live as live

    cfg = common.settings()
    as_of = dt.date.fromisoformat(cfg["as_of"])
    svc = ConfigService()
    before = {name: json.loads((out_dir / f"proof_part_{name}.json").read_text(encoding="utf-8"))["data"]["determinism"] for name in ("lifecycle", "live")}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_name:
        tmp = Path(tmp_name)
        with clock.phase("fixture_rebuild"):
            wfm = common.wfm_pack()
            imp1 = common.import_fixture([common.PACK, wfm])
            imp2 = common.import_fixture([life.changed_pack(tmp), wfm], ("items", "rebuild_items"))
            store = ks.KnowledgeStore(common.store_settings(tmp / "rebuild"))
            store.publish_items(imp1.items, hidden_names=imp1.hidden_names)
            store.publish_items(imp2.items, hidden_names=imp2.hidden_names)
            now = {"gen1_items_sha256": common.sha256_file(store.gen_dir(1) / ks.ITEMS_FILE_NAME), "gen2_items_sha256": common.sha256_file(store.gen_dir(2) / ks.ITEMS_FILE_NAME),
                   "gen1_manifest_sha256": common.sha256_file(store.gen_dir(1) / ks.MANIFEST_NAME), "gen2_manifest_sha256": common.sha256_file(store.gen_dir(2) / ks.MANIFEST_NAME)}
            for gen in (1, 2):
                with store.reader_for(gen) as reader:
                    page = kp.render_report(reader.read_items(), hidden_names=imp1.hidden_names, as_of=as_of, config_service=svc, generation=gen)
                now[f"gen{gen}_report_sha256"] = common.sha256_bytes(page.encode("utf-8"))
        old = before["lifecycle"]
        checks.add("fixture_payloads_equal", now["gen1_items_sha256"] == old["gen1_items_sha256"] and now["gen2_items_sha256"] == old["gen2_items_sha256"], rebuilt=now)
        checks.add("fixture_manifests_equal", now["gen1_manifest_sha256"] == old["gen1_manifest_sha256"] and now["gen2_manifest_sha256"] == old["gen2_manifest_sha256"])
        checks.add("fixture_reports_equal", now["gen1_report_sha256"] == old["gen1_report_sha256"] and now["gen2_report_sha256"] == old["gen2_report_sha256"])
        built = live.build(clock, tmp)
        with built["store"].reader_for(built["published"].gen_id) as reader:
            items = reader.read_items()
        with clock.phase("live_render"):
            page = kp.render_report(items, hidden_names=built["result"].hidden_names, as_of=as_of, config_service=svc, generation=built["published"].gen_id)
        old_live = before["live"]
        checks.add("live_payloads_equal", common.sha256_file(built["store"].gen_dir(built["published"].gen_id) / ks.ITEMS_FILE_NAME) == old_live["items_sha256"])
        checks.add("live_manifest_equal", common.sha256_file(built["store"].gen_dir(built["published"].gen_id) / ks.MANIFEST_NAME) == old_live["manifest_sha256"])
        checks.add("live_report_equal", common.sha256_bytes(page.encode("utf-8")) == old_live["report_sha256"])
    return {"compared": cfg["notes"]["repeat_compared"], "volatile_fields": [cfg["notes"]["repeat_volatile"]],
            "fixture": now, "previous": before}


# ---------------------------------------------------------------------------------------------- aggregate, inventory, evidence files
def run_part(name: str, out_dir: Path) -> int:
    runners = {"metrics": run_metrics, "repeat": run_repeat}
    from autorag.proofs import g3_proof_lifecycle as life
    from autorag.proofs import g3_proof_live as live

    runners.update({"lifecycle": life.run, "live": live.run})
    before = common.dependency_inventory()
    checks, clock = common.Checks(), common.Clock()
    data: dict[str, Any] = {}
    with common.offline_guard() as guard, common.strings_read_once():
        checks.add("offline_guards", guard["active"] and guard["standard_user"], **guard)
        try:
            data = runners[name](checks, clock, out_dir)
        except Exception as exc:  # noqa: BLE001 - recorded by class only: a message could carry a name
            checks.add(f"{name}_completed", False, error_class=type(exc).__name__)
    after = common.dependency_inventory()
    checks.add("dependency_inventory_unchanged", before == after, count=after["count"])
    checks.add("phase_timings_within_cap", clock.total() < float(common.settings()["part_cap_seconds"]), total_seconds=clock.total())
    result = common.part_result(name, checks, data, clock, guard, before)
    common.write_json(out_dir / f"proof_part_{name}.json", result)
    failed = [row["id"] for row in checks.rows if not row["passed"]]
    _say(result=result["result"], part=name, checks=len(checks.rows), failed=failed, seconds=clock.total())
    return 0 if result["result"] == "PASS" else 1


def run_all(out_dir: Path) -> int:
    revision = common.revision()
    parts: dict[str, Any] = {}
    problems: list[dict[str, str]] = []
    for name in _PARTS:
        path = out_dir / f"proof_part_{name}.json"
        if not path.exists():
            problems.append({"part": name, "problem": "part_file_missing"})
            parts[name] = {"result": "MISSING"}
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        ids = [row["id"] for row in doc["checks"]]
        missing = [c for c in common.settings()["expected"]["checks"][name] if c not in ids]
        stale = doc["run_info"]["revision"]["bound_file_sha256"] != revision["bound_file_sha256"] or doc["run_info"]["revision"]["head"] != revision["head"]
        if doc["result"] != "PASS":
            problems.append({"part": name, "problem": "not_pass"})
        if missing:
            problems.append({"part": name, "problem": "missing_checks"})
        if stale:
            problems.append({"part": name, "problem": "stale_revision"})
        if not doc["run_info"]["within_cap"]:
            problems.append({"part": name, "problem": "over_time_cap"})
        parts[name] = {"result": doc["result"], "checks": len(ids), "expected_checks": len(doc["expected_check_ids"]), "missing": missing, "stale": stale,
                       "command": doc["run_info"]["command"], "within_cap": doc["run_info"]["within_cap"], "file": f"proof_part_{name}.json"}
    inv_path = out_dir / "test_inventory.json"
    want = common.settings().get("amendment_tests", {})
    if not inv_path.exists():
        problems.append({"part": "inventory", "problem": "inventory_file_missing"})
        inv_info: dict[str, Any] = {"result": "MISSING"}
    else:
        inv = json.loads(inv_path.read_text(encoding="utf-8"))
        inv_rev = inv.get("run_info", {}).get("revision", {})
        inv_stale = inv_rev.get("bound_file_sha256") != revision["bound_file_sha256"] or inv_rev.get("head") != revision["head"]
        cov = inv.get("amendment_coverage", {})
        suites = inv.get("suites", [])
        cov_ok = (
            bool(want)
            and bool(suites)
            and all(s.get("exit_code") == 0 and s.get("failures") == 0 and s.get("errors") == 0 and s.get("passed", 0) > 0 for s in suites)
            and all(k in cov and cov[k].get("tests_matched", 0) > 0 and cov[k].get("missing_patterns") == [] for k in want)
        )
        if inv.get("result") != "PASS":
            problems.append({"part": "inventory", "problem": "inventory_not_pass"})
        if inv_stale:
            problems.append({"part": "inventory", "problem": "inventory_stale_revision"})
        if not cov_ok:
            problems.append({"part": "inventory", "problem": "inventory_incomplete_coverage"})
        inv_info = {"result": inv.get("result", "MISSING"), "stale": inv_stale, "coverage_ok": cov_ok, "suites": len(suites), "file": "test_inventory.json"}
    result = "PASS" if not problems else "FAIL"
    aggregate = {
        "proof": common.settings()["notes"]["aggregate_title"], "result": result, "problems": problems, "parts": parts, "test_inventory": inv_info,
        "note": common.settings()["notes"]["g4_remaining"],
        "run_info": {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "revision": {"head": revision["head"]}},
    }
    common.write_json(out_dir / "proof_g3_knowledge.json", aggregate)
    _say(result=result, aggregate=list(_PARTS), problems=problems)
    return 0 if result == "PASS" else 1


def _is_passed_testcase(node: ElementTree.Element) -> bool:
    return node.find("skipped") is None and node.find("failure") is None and node.find("error") is None


def run_inventory(out_dir: Path, runs: list[str]) -> int:
    """Join pytest runs (label|exit code|junit xml path|command) into one inventory: only PASSED testcases count toward coverage."""
    rows = []
    for spec in runs:
        label, exit_code, junit, *rest = spec.split("|")
        command = "|".join(rest)
        code = int(exit_code)
        root = ElementTree.parse(junit).getroot()
        suites = [root] if root.tag == "testsuite" else list(root)
        tests = sum(int(s.get("tests", 0)) for s in suites)
        passed_names = sorted(
            f"{c.get('classname', '').split('.')[-1]}::{c.get('name')}"
            for s in suites for c in s.iter("testcase")
            if code == 0 and _is_passed_testcase(c)
        )
        rows.append({
            "label": label, "command": command, "exit_code": code, "tests": tests, "passed": len(passed_names),
            "failures": sum(int(s.get("failures", 0)) for s in suites), "errors": sum(int(s.get("errors", 0)) for s in suites),
            "skipped": sum(int(s.get("skipped", 0)) for s in suites), "passed_test_names": passed_names,
        })
    want = common.settings().get("amendment_tests", {})
    names = [n for row in rows for n in row["passed_test_names"]]
    coverage = {
        key: {
            "patterns": pats,
            "matched": sorted({n for n in names if any(p in n for p in pats)}),
            "missing_patterns": [p for p in pats if not any(p in n for n in names)],
        }
        for key, pats in want.items()
    }
    ok = (
        bool(rows)
        and bool(want)
        and all(r["exit_code"] == 0 and r["failures"] == 0 and r["errors"] == 0 and r["passed"] > 0 for r in rows)
        and all(v["matched"] and not v["missing_patterns"] for v in coverage.values())
    )
    summary = [{k: v for k, v in r.items() if k != "passed_test_names"} for r in rows]
    common.write_json(
        out_dir / "test_inventory.json",
        {
            "suites": summary,
            "amendment_coverage": {k: {"patterns": v["patterns"], "tests_matched": len(v["matched"]), "missing_patterns": v["missing_patterns"]} for k, v in coverage.items()},
            "matched_test_names": {k: v["matched"] for k, v in coverage.items()},
            "run_info": {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "revision": common.revision()},
            "result": "PASS" if ok else "FAIL",
        },
    )
    _say(result="PASS" if ok else "FAIL", inventory_suites=len(rows), tests=sum(r["tests"] for r in rows))
    return 0 if ok else 1


def evidence_files(out_dir: Path, skip: tuple[str, ...] = ()) -> list[Path]:
    return sorted(p for p in out_dir.rglob("*") if p.is_file() and p.name not in skip)


def _name_sets(tmp: Path) -> tuple[set[str], set[str]]:
    live = common.settings()["live"]
    doc = json.loads((common.REPO_ROOT / live["snapshot_file"]).read_text(encoding="utf-8"))
    key = json.loads((common.REPO_ROOT / live["independent_key"]).read_text(encoding="utf-8"))
    db = g3_fixture.build_g3_sqlite(tmp / "names.sqlite")
    columns = common.hidden_only_columns(db, g3_fixture.G3_HIDDEN_TABLES)
    fixture = json.loads(common.FIXTURE_SNAPSHOT.read_text(encoding="utf-8"))
    return leak.fixture_names(fixture, g3_fixture.G3_HIDDEN_TABLES, columns), leak.live_names(doc["structure"], key)


def _all_names(tmp: Path) -> set[str]:
    fixture, live = _name_sets(tmp)
    return fixture | live


def _add_rendered_variants(out: set[str], value: Any, prefixes: list[str]) -> None:
    if isinstance(value, str) and value.strip():
        for prefix in prefixes:
            out.add(leak.fold(f"{prefix}{value}"))


def _collect_definition_nodes(doc: Any, cfg: dict[str, Any], out: set[str]) -> None:
    if not isinstance(doc, dict):
        return
    prefixes = list(cfg["prefixes"])
    prose_fields = list(cfg["prose_fields"])
    id_keys = list(cfg["id_keys"])
    formula_keys = list(cfg["formula_keys"])
    variant_containers = list(cfg["variant_containers"])

    for section in cfg["id_sections"]:
        mapping = doc.get(section)
        if not isinstance(mapping, dict):
            continue
        for key, entry in mapping.items():
            _add_rendered_variants(out, str(key), prefixes)
            if isinstance(entry, dict):
                for field in prose_fields:
                    _add_rendered_variants(out, entry.get(field), prefixes)

    for section in cfg["kpi_sections"]:
        rows = doc.get(section)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            for key in id_keys:
                _add_rendered_variants(out, row.get(key), prefixes)
            for field in prose_fields:
                _add_rendered_variants(out, row.get(field), prefixes)
            for key in formula_keys:
                raw_formula = row.get(key)
                if isinstance(raw_formula, str) and raw_formula.strip():
                    for variant in (raw_formula, f'"{raw_formula}"', f'"({raw_formula})"'):
                        _add_rendered_variants(out, variant, prefixes)
            for container in variant_containers:
                variants = row.get(container)
                if isinstance(variants, dict):
                    for vrow in variants.values():
                        if isinstance(vrow, dict):
                            for field in prose_fields:
                                _add_rendered_variants(out, vrow.get(field), prefixes)


def _pack_definition_text_nodes() -> set[str]:
    """Folded exact visible definition strings read from parsed YAML definition inputs (never comments or research notes)."""
    cfg = common.settings()["fixture_definition_prose"]
    allowed_names = set(cfg["files"])
    candidates = [
        p
        for root in (common.PACK, common.wfm_pack(), common.G3_DIR)
        for p in root.iterdir()
        if p.is_file() and p.name in allowed_names
    ]
    out: set[str] = set()
    for path in candidates:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        _collect_definition_nodes(doc, cfg, out)
    return out


def scan_evidence(out_dir: Path, evidence_md: Path) -> dict[str, Any]:
    """Every file is scanned against every independent name (including all file names), with all detectors.

    In the exact pack-rendered fixture reports (settings: `fixture_scoped_reports`), a hit is allowed ONLY when it is
    inside a visible HTML text node (never an attribute, comment, or hidden tag), is not a fixture-hidden name, is not a
    dot/bracket-qualified identifier, and the exact folded text node is an independently established definition string
    from the pack's YAML definition inputs (never comments or research notes).
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        fixture, live = _name_sets(Path(tmp))
    cfg = common.settings()
    exact_reports = set(cfg["fixture_scoped_reports"])
    hidden_tags = list(cfg["fixture_definition_prose"]["hidden_html_tags"])
    all_names = fixture | live
    allowed_nodes = _pack_definition_text_nodes()
    files = [(p.relative_to(out_dir).as_posix(), p.read_bytes()) for p in evidence_files(out_dir)]
    if evidence_md.exists():
        files.append((evidence_md.name, evidence_md.read_bytes()))
    scoped = [f for f in files if f[0] in exact_reports]
    rest = [f for f in files if f[0] not in exact_reports]
    parts = [
        leak.scan_files(rest, all_names),
        leak.scan_exempt_html_files(scoped, all_names, fixture, allowed_nodes, hidden_tags),
    ]
    merged = {key: parts[0][key] + parts[1][key] for key in ("files_scanned", "files_with_hits")}
    merged["hits_by_representation"] = {k: parts[0]["hits_by_representation"][k] + parts[1]["hits_by_representation"][k] for k in leak.REPRESENTATIONS}
    merged.update(names_checked=len(all_names), names_checked_fixture_scope=len(all_names), files_fixture_scoped=len(scoped),
                  tolerated_pack_words=len(allowed_nodes), clean=all(p["clean"] for p in parts))
    first = [p["first_hit_file"] for p in parts if p["first_hit_file"]]
    merged["first_hit_file"] = min(first) if first else None
    return merged


def run_finalize(out_dir: Path, evidence_md: Path) -> int:
    """Hidden-name attestation, then the checksum file. Order matters: the attestation is part of the checksummed set; the checksum file
    is not (non-circular); G3-EVIDENCE.md is scanned but not checksummed (it quotes the checksums)."""
    with common.offline_guard() as guard:
        scan = scan_evidence(out_dir, evidence_md)
        planted = leak.selftest()
        common.write_json(out_dir / "hidden_scan.json", {"scan": scan, "selftest": planted, "scanned_scope": common.settings()["notes"]["scan_scope"],
                                                         "guard": guard, "result": "PASS" if scan["clean"] and planted["all_planted_found"] else "FAIL"})
        listed = evidence_files(out_dir, (SUMS_NAME,))
        lines = [f"{common.sha256_file(p)}  {p.relative_to(out_dir).as_posix()}\n" for p in listed]
        common.write_bytes(out_dir / SUMS_NAME, "".join(lines).encode("utf-8"))
    ok = scan["clean"] and planted["all_planted_found"]
    _say(result="PASS" if ok else "FAIL", hidden_scan_files=scan["files_scanned"], files_with_hits=scan["files_with_hits"], checksummed=len(lines))
    return 0 if ok else 1


def verify_sums(out_dir: Path) -> dict[str, Any]:
    text = (out_dir / SUMS_NAME).read_bytes().decode("utf-8")
    listed: dict[str, str] = {}
    for line in text.splitlines():
        digest, name = line.split("  ", 1)
        listed[name] = digest
    actual = {p.relative_to(out_dir).as_posix(): common.sha256_file(p) for p in evidence_files(out_dir, (SUMS_NAME,))}
    wrong = sorted(n for n in listed if actual.get(n) != listed[n])
    return {"listed": len(listed), "present": len(actual), "mismatched_or_missing": len(wrong), "unlisted": len(set(actual) - set(listed)), "ok": not wrong and set(actual) == set(listed) and bool(listed)}


def run_verify(out_dir: Path) -> int:
    result = verify_sums(out_dir)
    _say(result="PASS" if result["ok"] else "FAIL", checksum_verify=result)
    return 0 if result["ok"] else 1


def run_final_scan(out_dir: Path, evidence_md: Path) -> int:
    """READ ONLY. Writes nothing. Any write after this run invalidates it."""
    with common.offline_guard():
        scan = scan_evidence(out_dir, evidence_md)
    sums = verify_sums(out_dir)
    ok = scan["clean"] and sums["ok"]
    _say(result="PASS" if ok else "FAIL", final_read_only_scan_files=scan["files_scanned"], files_with_hits=scan["files_with_hits"], checksums_ok=sums["ok"])
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--part", required=True, choices=(*_PARTS, "all", "inventory", "finalize", "verify", "final_scan"))
    parser.add_argument("--evidence-dir", type=Path, default=common.EVIDENCE_DIR)
    parser.add_argument("--evidence-md", type=Path, default=common.EVIDENCE_DIR.parent / "G3-EVIDENCE.md")
    parser.add_argument("--run", action="append", default=[])
    args = parser.parse_args(argv)
    out_dir = args.evidence_dir
    if args.part in _PARTS:
        return run_part(args.part, out_dir)
    if args.part == "all":
        return run_all(out_dir)
    if args.part == "inventory":
        return run_inventory(out_dir, args.run)
    if args.part == "finalize":
        return run_finalize(out_dir, args.evidence_md)
    if args.part == "verify":
        return run_verify(out_dir)
    return run_final_scan(out_dir, args.evidence_md)


if __name__ == "__main__":
    raise SystemExit(main())
