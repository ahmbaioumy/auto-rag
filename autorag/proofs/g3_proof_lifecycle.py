"""WO-G3-KNOW S6 `--part lifecycle`: generation 1 and 2 from the fixture snapshot and both packs, the answer matrix against the key and the
independent oracle (each generation with its own correct input set), rollback, tamper cases, the six-process crash matrix, the report
and the provenance chain. Every check is added to an inventory; a missing or empty check fails the part (amendment 6).
"""

from __future__ import annotations

import datetime as dt
import json
import random
import re
import shutil
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import yaml

from autorag.engine import knowledge_import as ki
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_report as kp
from autorag.engine import knowledge_resolve as kr
from autorag.engine import knowledge_store as ks
from autorag.engine.config import ConfigService, get_message
from autorag.proofs import g3_leakscan as leak
from autorag.proofs import g3_proof_common as common
from autorag.proofs import g3_proof_crash as crash
from autorag.testsupport import g3_fixture, g3_oracle

_FIELDS_OF_AN_ITEM = ("subject", "scope", "effective_from", "effective_to", "grain", "authority", "owner", "version")
_EXPIRED = "expired_or_not_yet_effective"
_COLUMNS = ("subject", "what", "source", "scope", "dates", "grain", "additivity", "authority", "status")  # the report table, in order
_COLUMN = {name: index for index, name in enumerate(_COLUMNS)}
_DIGEST = len(common.sha256_bytes(b""))  # characters of a SHA-256 hex digest


class _Rows(HTMLParser):
    """Rows of the knowledge report: the class of each `tr` and the text of each cell."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, Any]] = []
        self._cell: list[str] | None = None
        self._row: dict[str, Any] | None = None
        self._section = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "section":
            self._section = dict(attrs).get("id") or ""
        elif tag == "tr":
            self._row = {"class": dict(attrs).get("class") or "", "cells": [], "section": self._section}
        elif tag == "td":
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append("\n")

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._row is not None and self._cell is not None:
            self._row["cells"].append("".join(self._cell))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row["cells"]:
                self.rows.append(self._row)
            self._row = None


def report_rows(page: str) -> list[dict[str, Any]]:
    parser = _Rows()
    parser.feed(page)
    parser.close()
    return [row for row in parser.rows if row["class"].startswith("item ") and row["section"] == "items"]


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, dt.date) else value


# ---------------------------------------------------------------------------------------------- normalised outcomes
def norm_product(out: kr.Resolution) -> dict[str, Any]:
    return {
        "status": out.status, "message_id": out.message_id, "winners": sorted(out.winner_ids), "ignored": sorted(out.ignored_ids),
        "admin_conflict": sorted(out.admin_conflict_ids), "validity": out.validity, "deciding_date": _iso(out.deciding_date),
        "sides": sorted(s.item_id for s in out.sides),
    }


def norm_oracle(doc: dict[str, Any]) -> dict[str, Any]:
    winners = doc.get("winner_item_ids") or ([doc["winner_item_id"]] if "winner_item_id" in doc else [])
    return {
        "status": doc["status"], "message_id": doc.get("message_id"), "winners": sorted(winners), "ignored": sorted(doc.get("ignored_item_ids", [])),
        "admin_conflict": sorted(doc.get("admin_conflict_item_ids", [])), "validity": doc.get("validity"), "deciding_date": doc.get("deciding_date"),
        "sides": sorted(s["item_id"] for s in doc.get("sides", [])),
    }


def key_mismatches(expect: dict[str, Any], out: kr.Resolution) -> list[str]:
    """Field by field comparison with the frozen key (the same fields the S4 test compares); the list names the fields that differ."""
    bad: list[str] = []
    if out.status != expect["status"]:
        bad.append("status")
    for field, got in (("message_id", out.message_id), ("validity", out.validity), ("same_content", out.same_content)):
        if field in expect and got != expect[field]:
            bad.append(field)
    if "winner_item_id" in expect and list(out.winner_ids) != [expect["winner_item_id"]]:
        bad.append("winner")
    if "winner_item_ids" in expect and sorted(out.winner_ids) != sorted(expect["winner_item_ids"]):
        bad.append("winners")
    if "also_item_ids" in expect and list(out.also_ids) != expect["also_item_ids"]:
        bad.append("also")
    if "ignored_item_ids" in expect and sorted(out.ignored_ids) != sorted(expect["ignored_item_ids"]):
        bad.append("ignored")
    if "admin_conflict_item_ids" in expect and sorted(out.admin_conflict_ids) != sorted(expect["admin_conflict_item_ids"]):
        bad.append("admin_conflict")
    if "deciding_date" in expect and _iso(out.deciding_date) != expect["deciding_date"]:
        bad.append("deciding_date")
    if "sides" in expect:
        want = sorted(expect["sides"], key=lambda s: s["item_id"])
        got_sides = sorted(out.sides, key=lambda s: s.item_id)
        same = len(want) == len(got_sides) and all(
            g.item_id == w["item_id"] and {k: getattr(g.source, k) for k in w["source"]} == w["source"] and _iso(g.effective_from) == w["effective_from"]
            and _iso(g.effective_to) == w["effective_to"] and g.authority == w["authority"] for g, w in zip(got_sides, want)
        )
        if not same:
            bad.append("sides")
    elif out.sides:
        bad.append("sides_unexpected")
    return bad


# ---------------------------------------------------------------------------------------------- builders
def changed_pack(tmp: Path) -> Path:
    spec = common.settings()["changed_definition"]
    target = tmp / "neutral_pack_changed"
    shutil.copytree(common.PACK, target)
    path = target / spec["file"]
    text = path.read_bytes().decode("utf-8")
    if spec["find"] not in text:
        raise AssertionError()
    path.write_bytes(text.replace(spec["find"], spec["replace"]).encode("utf-8"))
    return target


def write_sanitized_fixture_reports(out_dir: Path, as_of: dt.date, svc: ConfigService) -> tuple[dict[int, Path], dict[int, list[km.KnowledgeItem]], int]:
    """Render gen1/gen2 prose from sanitized temporary pack copies; generation checks still use original imports."""
    out_dir.mkdir(parents=True, exist_ok=True)
    replacements = common.settings()["report_sanitization"]["replacements"]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        tmp = Path(name)
        def sanitized_copy(source: Path, target: Path) -> tuple[Path, int]:
            shutil.copytree(source, target)
            changed = 0
            for path in target.rglob("*.yaml"):
                text = path.read_text(encoding="utf-8")
                for old, new in replacements.items():
                    text, count = re.subn(re.escape(old), new, text, flags=re.IGNORECASE)
                    changed += count
                path.write_text(text, encoding="utf-8")
            return target, changed
        neutral, n1 = sanitized_copy(common.PACK, tmp / "neutral")
        wfm, n2 = sanitized_copy(common.wfm_pack(), tmp / "wfm")
        changed_source = changed_pack(tmp)
        changed, n3 = sanitized_copy(changed_source, tmp / "neutral_changed")
        imports = (common.import_fixture([neutral, wfm]), common.import_fixture([changed, wfm], ("items", "rebuild_items")))
        hidden = imports[0].hidden_names
        reports: dict[int, Path] = {}
        items: dict[int, list[km.KnowledgeItem]] = {}
        for gen, imported in enumerate(imports, 1):
            items[gen] = list(imported.items)
            reports[gen] = kp.write_report(items[gen], out_dir, hidden_names=hidden, file_name=f"knowledge_report_gen{gen}.html", as_of=as_of, config_service=svc, generation=gen)
        return reports, items, n1 + n2 + n3


def plain_item(authority: str, scope: dict[str, str], start: dt.date, end: dt.date | None, formula: str, *, traceable: bool, item_id: str, owner: str) -> km.KnowledgeItem:
    source = km.ItemSource(kind="fixture", locator=f"fixture:{item_id}", file="f.yaml") if traceable else None
    prov = km.Provenance(item_sha256="a" * 64) if traceable else None
    return km.KnowledgeItem(
        item_id=item_id, kind="metric", subject="subj", scope=scope, effective_from=start, effective_to=end, authority=authority,  # type: ignore[arg-type]
        owner=owner, source=source, provenance=prov, traceable=traceable, content={"formula_hash": formula}, content_sha256="c" * 64,  # type: ignore[arg-type]
    )


class _Fixed:
    def __init__(self, items: list[km.KnowledgeItem]) -> None:
        self._items = items

    def read_items(self) -> list[km.KnowledgeItem]:
        return list(self._items)


def property_loop(seed: int, rounds: int) -> dict[str, Any]:
    """Seeded random interval/scope/authority sets: the product resolver against the oracle. Counts what really ran."""
    rng = random.Random(seed)
    shape = common.settings()["property_shape"]
    scopes = [{}, {"region": "north"}, {"channel": "web"}, {"region": "north", "channel": "web"}]
    base = dt.date.fromisoformat(common.settings()["as_of"]).replace(month=1, day=1)
    names = km.AUTHORITY_NAMES
    ran = 0
    mismatches = 0
    seen: dict[str, int] = {}
    for _ in range(rounds):
        specs = []
        for n in range(rng.randint(0, shape["max_items"])):
            start = base + dt.timedelta(days=rng.randint(0, shape["start_span_days"]))
            end = None if rng.random() < shape["open_end_probability"] else start + dt.timedelta(days=rng.randint(shape["length_min_days"], shape["length_max_days"]))
            specs.append({
                "item_id": f"p{n}", "subject": "subj", "scope": dict(rng.choice(scopes)), "effective_from": start.isoformat(),
                "effective_to": end.isoformat() if end else None, "authority": rng.choice(names), "formula": rng.choice(("f1", "f2")),
                "owner": "admin" if rng.random() < shape["admin_probability"] else "system", "traceable": rng.random() < shape["traceable_probability"], "source": {"kind": "fixture", "locator": f"fixture:p{n}"},
            })
        scope = dict(rng.choice(scopes))
        day = base + dt.timedelta(days=rng.randint(0, shape["day_span_days"]))
        items = ki.mark_admin_conflicts([
            plain_item(s["authority"], s["scope"], dt.date.fromisoformat(s["effective_from"]), dt.date.fromisoformat(s["effective_to"]) if s["effective_to"] else None,
                       s["formula"], traceable=s["traceable"], item_id=s["item_id"], owner=s["owner"]) for s in specs
        ])
        out = kr.resolve("subj", scope, day, _Fixed(items), kr.ResolveSettings(km.AUTHORITY_NAMES))
        want = g3_oracle.resolve_items(specs, [], scope, day.isoformat())
        product = norm_product(out)
        oracle = norm_oracle(want)
        same = product["status"] == oracle["status"] and product["message_id"] == oracle["message_id"]
        if product["status"] == "resolved":
            same = same and product["winners"] == oracle["winners"] and product["ignored"] == oracle["ignored"] and product["admin_conflict"] == oracle["admin_conflict"]
        mismatches += 0 if same else 1
        ran += 1
        seen[out.status] = seen.get(out.status, 0) + 1
    return {"seed": seed, "rounds_requested": rounds, "rounds_executed": ran, "mismatches": mismatches, "outcomes": dict(sorted(seen.items()))}


def _flip(path: Path) -> None:
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 1
    path.write_bytes(bytes(data))


# ---------------------------------------------------------------------------------------------- the part
def run(checks: common.Checks, clock: common.Clock, out_dir: Path) -> dict[str, Any]:
    cfg = common.settings()
    as_of = dt.date.fromisoformat(cfg["as_of"])
    svc = ConfigService()
    rs = kr.ResolveSettings.from_config(svc)
    key = yaml.safe_load(common.KEY_PATH.read_text(encoding="utf-8"))["vectors"]
    dated = common.dated_doc()
    data: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_name:
        tmp = Path(tmp_name)
        wfm = common.wfm_pack()
        with clock.phase("import"):
            imp1 = common.import_fixture([common.PACK, wfm])
            imp2 = common.import_fixture([changed_pack(tmp), wfm], ("items", "rebuild_items"))
        hidden = imp1.hidden_names
        data["import"] = {
            "gen1_items": len(imp1.items), "gen2_items": len(imp2.items), "gen1_rejected": len(imp1.rejected), "gen2_rejected": len(imp2.rejected),
            "rejected_codes_gen1": dict(sorted(_count(r.code for r in imp1.rejected).items())), "hidden_names_importer": len(hidden),
        }

        # ---- generations 1 and 2 in one store
        root = tmp / "main"
        store = ks.KnowledgeStore(common.store_settings(root))
        with clock.phase("publish_and_answers"):
            pub1 = store.publish_items(imp1.items, hidden_names=hidden)
            with store.reader() as reader:
                items1 = reader.read_items()
                rows1 = common.answers(reader, hidden, rs)
            bytes1 = common.answers_bytes(rows1)
            pub2 = store.publish_items(imp2.items, hidden_names=hidden)
            with store.reader() as reader:
                items2 = reader.read_items()
                rows2 = common.answers(reader, hidden, rs)
            bytes2 = common.answers_bytes(rows2)
        checks.add("gen1_gen2_built", pub2.gen_id == pub1.gen_id + 1 and store.verify_generation(1).ok and store.verify_generation(2).ok,
                   generations=[pub1.gen_id, pub2.gen_id], files=sorted(pub1.files))
        by1 = {i.item_id: i for i in items1}
        by2 = {i.item_id: i for i in items2}
        subject = cfg["changed_definition"]["subject"]
        pack_item = f"{imp1_pack_id()}:{subject}"
        differs = bytes1 != bytes2 and by1[pack_item].provenance.formula_hash != by2[pack_item].provenance.formula_hash and by1[pack_item].content_sha256 != by2[pack_item].content_sha256
        adm1 = next(r for r in rows1 if r["ask"]["subject"] == "adm_001")["answer"]["admin_conflict_ids"]
        adm2 = next(r for r in rows2 if r["ask"]["subject"] == "adm_001")["answer"]["admin_conflict_ids"]
        checks.add("generations_differ", differs and adm1 == [] and adm2 == ["iadm_sys"], changed_formula_hash_differs=True, admin_conflict_gen1=adm1, admin_conflict_gen2=adm2,
                   answers_sha256={"gen1": common.sha256_bytes(bytes1), "gen2": common.sha256_bytes(bytes2)})

        # ---- vectors: product vs key vs oracle, each generation with its own input set
        items_doc, rebuild_doc, _ = g3_oracle.load_fixture()
        subjects = cfg["expected"]["resolve_vector_subjects"]
        asks = dated["asks"]

        def day_of(subject_id: str) -> str:
            raw = asks[subject_id]["as_of"]
            return raw if isinstance(raw, str) else raw[-1]

        def product(reader_store: ks.KnowledgeStore, subject_id: str, gen: int, day: str) -> kr.Resolution:
            with reader_store.reader_for(gen) as reader:
                return kr.resolve(subject_id, asks[subject_id]["scope"], dt.date.fromisoformat(day), reader, rs)

        vector_rows = []
        for vector in cfg["expected"]["resolve_vectors"]:
            subject_id = subjects[vector]
            out = product(store, subject_id, 2, day_of(subject_id))
            oracle = g3_oracle.resolve_items([x for x in items_doc if x["subject"] == subject_id], [x for x in rebuild_doc if x["subject"] == subject_id],
                                             asks[subject_id]["scope"], day_of(subject_id))
            expect = key[vector]["result"]
            if expect["status"] == "rejected_at_build":
                rejected = sorted(r.item_id for r in imp2.rejected if r.code == ki.CODE_BAD_RANGE)
                key_bad = [] if (out.status, out.message_id) == ("unknown", "MSG-KNW-01") and rejected == sorted(r["item_id"] for r in expect["rejected_items"]) else ["rejected"]
                oracle_ok = oracle["status"] == "rejected_at_build" and sorted(r["item_id"] for r in oracle["rejected_items"]) == rejected
            else:
                key_bad = key_mismatches(expect, out)
                oracle_ok = norm_product(out) == norm_oracle(oracle)
            vector_rows.append({"vector": vector, "subject": subject_id, "as_of": day_of(subject_id), "key_mismatch": key_bad, "product_equals_oracle": oracle_ok})
        date_switch = []
        for day, expect in zip(("2026-02-28", "2026-03-01"), key["CORE-METRIC-02-G3-04"]["result"]["resolution"]):
            out = product(store, "cm02_04", 2, day)
            date_switch.append({"as_of": day, "key_mismatch": key_mismatches(expect, out), "product_equals_oracle": norm_product(out) == norm_oracle(
                g3_oracle.resolve_items([x for x in items_doc if x["subject"] == "cm02_04"], [], {}, day))})
        vector_ids = [r["vector"] for r in vector_rows]
        checks.add("vector_inventory", vector_ids == list(cfg["expected"]["resolve_vectors"]) and len(vector_rows) == len(set(vector_ids)) and len(date_switch) == len(key["CORE-METRIC-02-G3-04"]["result"]["resolution"]),
                   expected=len(cfg["expected"]["resolve_vectors"]), executed=len(vector_rows))
        checks.add("vectors_match_key_and_oracle", all(not r["key_mismatch"] and r["product_equals_oracle"] for r in vector_rows + date_switch),
                   failed=[r["vector"] if "vector" in r else r["as_of"] for r in vector_rows + date_switch if r["key_mismatch"] or not r["product_equals_oracle"]])

        # ---- the whole ask list per generation against the oracle built for THAT generation
        def lifecycle(gen: int, gen_items: list[km.KnowledgeItem], with_rebuild: bool) -> dict[str, Any]:
            compared = skipped = bad = 0
            for subject_id, scope, day in common.ask_list():
                mine = [i for i in gen_items if i.subject == subject_id]
                ids = {x["item_id"] for x in items_doc if x["subject"] == subject_id} | ({x["item_id"] for x in rebuild_doc if x["subject"] == subject_id} if with_rebuild else set())
                if not mine or {i.item_id for i in mine} != ids or any(not i.usable for i in mine):
                    skipped += 1  # pack items or hidden items share the subject: the oracle models the dated fixture items only
                    continue
                want = g3_oracle.resolve_items([x for x in items_doc if x["subject"] == subject_id],
                                               [x for x in rebuild_doc if x["subject"] == subject_id] if with_rebuild else [], scope, day)
                got = norm_product(product(store, subject_id, gen, day))
                if want["status"] == "rejected_at_build":
                    want = {"status": "unknown", "message_id": "MSG-KNW-01"}
                    got = {"status": got["status"], "message_id": got["message_id"]}
                    compared += 1
                    bad += got != want
                    continue
                compared += 1
                bad += got != norm_oracle(want)
            return {"generation": gen, "oracle_input": "items + rebuild_items" if with_rebuild else "items only", "asks_compared": compared, "asks_not_modelled_by_oracle": skipped, "mismatches": bad}

        life1 = lifecycle(1, items1, False)
        life2 = lifecycle(2, items2, True)
        checks.add("gen1_oracle_lifecycle", life1["asks_compared"] > 0 and life2["asks_compared"] >= life1["asks_compared"] and life1["mismatches"] == life2["mismatches"] == 0, gen1=life1, gen2=life2)
        write(out_dir / "resolve_vectors.json", {"vectors": vector_rows, "date_switch": date_switch, "lifecycle": [life1, life2],
                                                 "key_sha256": common.sha256_file(common.KEY_PATH), "oracle_sha256": common.sha256_file(common.ORACLE_PATH)})

        with clock.phase("property_loop"):
            loop = property_loop(int(cfg["property_loop"]["seed"]), int(cfg["property_loop"]["rounds"]))
        checks.add("property_loop_ran", loop["rounds_executed"] == loop["rounds_requested"] > 0 and loop["mismatches"] == 0 and all(loop["outcomes"].get(s, 0) > cfg["thresholds"]["min_outcome_count"] for s in ("resolved", "refused", "unknown", _EXPIRED)), **loop)

        # ---- reports and the manifests of both generations
        with clock.phase("reports"):
            reports, rendered_items, replacements = write_sanitized_fixture_reports(out_dir, as_of, svc)
        manifest_bytes = {gen: (store.gen_dir(gen) / ks.MANIFEST_NAME).read_bytes() for gen in (1, 2)}
        for gen, body in manifest_bytes.items():
            common.write_bytes(out_dir / f"gen{gen}_manifest.json", body)
        coverage = [report_coverage(reports[g].read_text(encoding="utf-8"), rendered_items[g], as_of, svc, rs, hidden) for g in (1, 2)]
        checks.add("report_coverage", all(c["complete"] for c in coverage) and replacements > 0, gen1=coverage[0], gen2=coverage[1], sanitized_occurrences=replacements)

        # ---- field presence, traceability, positive controls
        fields = [field_presence(items) for items in (items1, items2)]
        checks.add("field_presence", all(f["ok"] for f in fields), gen1=fields[0], gen2=fields[1])
        expected_untraceable = sorted(x["item_id"] for x in items_doc + rebuild_doc if not x.get("traceable", True))
        stored_untraceable = sorted(i.item_id for i in items2 if not i.traceable)
        report_untraceable = sum(1 for r in report_rows(reports[2].read_text(encoding="utf-8")) if r["class"].endswith("untraceable"))
        checks.add(
            "untraceable_classes",
            expected_untraceable == stored_untraceable and report_untraceable == sum(1 for i in rendered_items[2] if not i.traceable) > 0,
            expected=len(expected_untraceable),
            stored=len(stored_untraceable),
            report_rows=report_untraceable,
        )
        positives = []
        for vector in cfg["expected"]["resolve_vectors"]:
            expect = key[vector]["result"]
            if expect["status"] == "resolved":
                winner = expect.get("winner_item_id") or sorted(expect["winner_item_ids"])[0]
                item = by2[winner]
                out = product(store, subjects[vector], 2, day_of(subjects[vector]))
                positives.append({"vector": vector, "winner_is_usable_and_traceable": winner in out.winner_ids and item.usable and item.traceable and item.trust_level != "not_usable"})
        checks.add("usable_controls", len(positives) >= cfg["thresholds"]["min_positive_controls"] and all(p["winner_is_usable_and_traceable"] for p in positives), controls=len(positives))

        # ---- provenance chain
        prov = provenance(store, items1, items2, imp1, rs, common.settings())
        checks.add("provenance_chain", prov["ok"], **prov)

        # ---- B8 first reference ordering, no stored mapping, hidden-object views withheld
        hid = hidden_ids(items2, dated, store)
        checks.add("hidden_ids_first_reference", hid["ok"], **hid)

        # ---- hidden-name scan of the generation files and reports
        db = g3_fixture.build_g3_sqlite(tmp / "g3.sqlite")
        hidden_columns = common.hidden_only_columns(db, g3_fixture.G3_HIDDEN_TABLES)
        structure = json.loads(common.FIXTURE_SNAPSHOT.read_text(encoding="utf-8"))
        forbidden = leak.fixture_names(structure, g3_fixture.G3_HIDDEN_TABLES, hidden_columns)
        rec = leak.reconcile(forbidden, hidden, hidden_columns)
        planted = leak.selftest()
        checks.add("hidden_scan_selftest", planted["all_planted_found"] and planted["clean_control_hits"] == 0, **planted)
        files = [(p.relative_to(root).as_posix(), p.read_bytes()) for p in sorted(root.rglob("*")) if p.is_file() and p.suffix == ".json"]
        files += [(p.name, p.read_bytes()) for p in reports.values()]
        scan = leak.scan_files(files, forbidden)
        checks.add("hidden_scan_generation_files", scan["clean"] and scan["files_scanned"] >= cfg["thresholds"]["min_generation_files_scanned"] and rec["importer_subset_of_independent"] and rec["importer_only"] == 0 and rec["independent_only_unexplained"] == 0, scan=scan, reconcile=rec)

        data.update({
            "vectors_file": "resolve_vectors.json", "property_loop": loop,
            "determinism": {
                "gen1_items_sha256": common.sha256_file(store.gen_dir(1) / ks.ITEMS_FILE_NAME), "gen2_items_sha256": common.sha256_file(store.gen_dir(2) / ks.ITEMS_FILE_NAME),
                "gen1_manifest_sha256": common.sha256_bytes(manifest_bytes[1]), "gen2_manifest_sha256": common.sha256_bytes(manifest_bytes[2]),
                "gen1_report_sha256": common.sha256_file(reports[1]), "gen2_report_sha256": common.sha256_file(reports[2]),
            },
        })

        # ---- rollback, roll-forward, numbering, tamper cases
        data["rollback"] = rollback_cases(checks, tmp, store, imp1, imp2, hidden, rs, bytes1, bytes2)
        write(out_dir / "rollback.json", data["rollback"])

        # ---- the six-process crash matrix
        with clock.phase("crash_matrix"):
            want = {1: bytes1, 2: bytes2}
            rows = [crash.run_case(tmp, e, imp1.items, imp2.items, hidden, want, rs) for e in cfg["crash"]["expectations"]]
        verdicts = [crash.case_ok(r) for r in rows]
        checks.add("crash_six_processes", len(rows) == len(cfg["crash"]["expectations"]) == len({r["step"] for r in rows}) and all(v["terminated"] for v in verdicts), processes=len(rows))
        checks.add("crash_active_generations", [r["active_generation"] for r in rows] == [1, 1, 1, 1, 2, 2] and all(v["active"] for v in verdicts), active=[r["active_generation"] for r in rows])
        checks.add("crash_concurrent_readers", all(v["readers"] for v in verdicts), observations=[r["readers"]["observations"] for r in rows])
        checks.add("crash_cleanup", all(v["cleanup"] for v in verdicts), recovery=[r["recovery"] for r in rows])
        write(out_dir / "crash_inject.json", {"cases": rows, "supplement": cfg["notes"]["crash_supplement"]})
        data["crash_summary"] = [{"step": r["step"], "active": r["active_generation"], "observations": r["readers"]["observations"]} for r in rows]
    return data


def imp1_pack_id() -> str:
    return str(yaml.safe_load((common.PACK / "manifest.yaml").read_text(encoding="utf-8"))["id"])


def _count(values: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:
        out[value] = out.get(value, 0) + 1
    return out


def write(path: Path, obj: Any) -> None:
    common.write_json(path, obj)


# ---------------------------------------------------------------------------------------------- the individual proofs
def field_presence(items: list[km.KnowledgeItem]) -> dict[str, Any]:
    """Every stored item has every contract field present, or is stored with traceable=false. Fails on an empty list and on a list
    where everything is untraceable (amendment 6: a marker that is true for every item proves nothing)."""
    bad = 0
    untraceable = 0
    for item in items:
        doc = item.model_dump(mode="json")
        if not all(name in doc for name in _FIELDS_OF_AN_ITEM) or doc["authority"] not in km.AUTHORITY_NAMES:
            bad += 1
        if item.traceable:
            sha_ok = item.provenance is not None and len(item.provenance.item_sha256) == _DIGEST and all(len(h.sha256) == _DIGEST for h in item.provenance.inputs)
            bad += 0 if (item.source is not None and item.source.locator and sha_ok) else 1
        else:
            untraceable += 1
    traceable = len(items) - untraceable
    return {"ok": bad == 0 and traceable > 0 and untraceable > 0, "items": len(items), "traceable": traceable, "untraceable": untraceable, "bad": bad}


def report_coverage(page: str, items: list[km.KnowledgeItem], as_of: dt.date, svc: ConfigService, rs: kr.ResolveSettings, hidden: Any) -> dict[str, Any]:
    """One report row per item and the visible cells (source, scope, dates, authority, status) carry the item's own values."""
    rows = report_rows(page)
    statuses = kr.item_statuses(items, as_of, rs)
    missing = 0
    for item, status in zip(items, statuses):
        found = False
        for row in rows:
            cells = row["cells"]
            if not cells or len(cells) < common.settings()["thresholds"]["report_columns"]:
                continue
            source, scope, dates = cells[_COLUMN["source"]], cells[_COLUMN["scope"]], cells[_COLUMN["dates"]]
            ok = item.source is not None and item.source.locator in source or item.source is None and source == get_message("MSG-KRP-SRC-none")
            ok = ok and cells[_COLUMN["authority"]] == get_message(f"MSG-KRP-AUTH-{item.authority}") and row["class"].endswith(status)
            if item.effective_from is not None:
                ok = ok and item.effective_from.isoformat() in dates
            if item.effective_to is not None:
                ok = ok and item.effective_to.isoformat() in dates
            for scope_key, scope_value in item.scope.items():
                ok = ok and scope_key in scope and scope_value in scope
            if ok and cells[_COLUMN["subject"]] == km.redact_hidden(item.subject, hidden):
                found = True
                break
        missing += 0 if found else 1
    current = sum(1 for r in rows if r["class"].endswith(kr.ITEM_CURRENT))
    return {"complete": len(rows) == len(items) and missing == 0 and current > 0, "items": len(items), "rows": len(rows), "items_without_matching_row": missing, "rows_current": current}


def provenance(store: ks.KnowledgeStore, items1: list[km.KnowledgeItem], items2: list[km.KnowledgeItem], imp1: ki.ImportResult, rs: kr.ResolveSettings, cfg: dict[str, Any]) -> dict[str, Any]:
    """Trace the answer for NET_SALES through the pack file bytes, the dated fixture file bytes and the snapshot content hash,
    recomputed here from the files themselves; the plugin step is stated as not applicable when the manifest declares no plugin."""
    subject = cfg["changed_definition"]["subject"]
    by1 = {i.item_id: i for i in items1}
    by2 = {i.item_id: i for i in items2}
    pack_id = imp1_pack_id()
    manifest = yaml.safe_load((common.PACK / "manifest.yaml").read_text(encoding="utf-8"))
    pack_item1, pack_item2 = by1[f"{pack_id}:{subject}"], by2[f"{pack_id}:{subject}"]
    changed_dir = Path(tempfile.mkdtemp())
    try:
        changed = changed_pack(changed_dir)
        expect2 = {"definitions.yaml": common.sha256_file(changed / "definitions.yaml"), "manifest.yaml": common.sha256_file(changed / "manifest.yaml")}
    finally:
        shutil.rmtree(changed_dir, ignore_errors=True)
    expect1 = {"definitions.yaml": common.sha256_file(common.PACK / "definitions.yaml"), "manifest.yaml": common.sha256_file(common.PACK / "manifest.yaml")}
    got1 = {h.name: h.sha256 for h in pack_item1.provenance.inputs}
    got2 = {h.name: h.sha256 for h in pack_item2.provenance.inputs}
    dated_item = by1["iprov_a"]
    dated_ok = {h.name: h.sha256 for h in dated_item.provenance.inputs} == {common.DATED.name: common.sha256_file(common.DATED)}
    structure = json.loads(common.FIXTURE_SNAPSHOT.read_text(encoding="utf-8"))
    day = dt.date.fromisoformat(cfg["as_of"])

    def winner_of(items: list[km.KnowledgeItem], item_id: str) -> km.KnowledgeItem | None:
        """The answer for the subject of `item_id`: its single winner (None when the answer is not exactly that item)."""
        mine = next(i for i in items if i.item_id == item_id)
        out = kr.resolve(mine.subject, {}, day, _Fixed(items), rs)
        return next(i for i in items if i.item_id == out.winner_ids[0]) if out.status == "resolved" and out.winner_ids == (item_id,) else None

    pack_answer1, pack_answer2 = winner_of(items1, f"{pack_id}:SHIPPING_TOTAL"), winner_of(items2, f"{pack_id}:SHIPPING_TOTAL")
    answer_hashes1 = {h.name: h.sha256 for h in pack_answer1.provenance.inputs} if pack_answer1 else {}
    answer_hashes2 = {h.name: h.sha256 for h in pack_answer2.provenance.inputs} if pack_answer2 else {}
    grain_subjects = _count(i.subject for i in items1 if i.kind == "grain_candidate")
    grain_item = next(i for i in items1 if i.kind == "grain_candidate" and grain_subjects[i.subject] == 1)
    grain_answer = winner_of(items1, grain_item.item_id)
    snapshot_ok = grain_answer is not None and [h.sha256 for h in grain_answer.provenance.inputs] == [structure["content_sha256"]] == [common.fixture_snapshot().content_sha256]
    relation = next((i for i in items1 if i.kind == "relationship"), None)
    ok = (got1 == expect1 and got2 == expect2 and answer_hashes1 == expect1 and answer_hashes2 == expect2 and got1 != got2 and dated_ok and snapshot_ok
          and pack_item1.provenance.formula_hash != pack_item2.provenance.formula_hash and manifest["plugins"] == [])
    return {
        "ok": ok, "pack_answer_traced_gen1": answer_hashes1 == expect1, "pack_answer_traced_gen2": answer_hashes2 == expect2, "snapshot_answer_traced": snapshot_ok,
        "pack_file_hashes_recomputed_gen1": got1 == expect1, "pack_file_hashes_recomputed_gen2": got2 == expect2,
        "pack_hashes_change_with_the_pack": got1 != got2, "dated_file_hash": dated_ok, "snapshot_hash_chain": snapshot_ok,
        "formula_hash_changes_with_the_formula": pack_item1.provenance.formula_hash != pack_item2.provenance.formula_hash,
        "plugin_sha256": cfg["notes"]["plugin_not_applicable"] if manifest["plugins"] == [] else cfg["notes"]["plugin_unexpected"],
        "relation_item_in_fixture": relation is not None, "dialect": pack_item1.provenance.dialect, "sqlglot_version": pack_item1.provenance.sqlglot_version,
    }


def hidden_ids(items: list[km.KnowledgeItem], dated: dict[str, Any], store: ks.KnowledgeStore) -> dict[str, Any]:
    """B8: `hidden-<n>` follows the order of first reference in the fixture files (not the alphabet); no mapping is stored;
    no view definition of a hidden object is copied."""
    order: dict[str, int] = {}
    for entry in dated["items"]:
        name = entry.get("hidden_ref")
        if name and name.lower() not in order:
            order[name.lower()] = len(order) + 1
    expected = {entry["item_id"]: [f"hidden-{order[entry['hidden_ref'].lower()]}"] for entry in dated["items"] if entry.get("hidden_ref")}
    by = {i.item_id: i for i in items}
    stored = {item_id: by[item_id].source.hidden_refs if by[item_id].source else None for item_id in expected}
    alphabetical = sorted(order)
    follows_alphabet = [order[n] for n in alphabetical] == sorted(order.values())
    structure = json.loads(common.FIXTURE_SNAPSHOT.read_text(encoding="utf-8"))
    hidden_tables = {t.lower() for t in g3_fixture.G3_HIDDEN_TABLES}
    views_with_text = [v for v in structure.get("views", []) if v.get("definition") and any(t in v["definition"].lower() for t in hidden_tables)]
    files = [store.gen_dir(g) / ks.ITEMS_FILE_NAME for g in store.generation_ids()]
    mapping_stored = any('"hidden_names"' in f.read_text(encoding="utf-8") or '"name_to_id"' in f.read_text(encoding="utf-8") for f in files)
    return {
        "ok": stored == expected and bool(expected) and len(order) >= 2 and not follows_alphabet and not views_with_text and not mapping_stored and not any(i.kind == "view" for i in items),
        "referencing_items": len(expected), "ids_match_first_reference_order": stored == expected, "order_differs_from_alphabet": not follows_alphabet,
        "view_definitions_naming_hidden_objects": len(views_with_text), "name_to_id_mapping_stored": mapping_stored,
    }


def rollback_cases(checks: common.Checks, tmp: Path, store: ks.KnowledgeStore, imp1: ki.ImportResult, imp2: ki.ImportResult, hidden: Any, rs: kr.ResolveSettings,
                   bytes1: bytes, bytes2: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {}
    first, second = store.generation_ids()[:2]
    switch = store.rollback()
    with store.reader() as reader:
        after = common.answers_bytes(common.answers(reader, hidden, rs))
    out["rollback"] = {"from": switch.from_gen, "to": switch.to_gen, "answers_bytes_equal_gen1": after == bytes1, "answers_sha256": common.sha256_bytes(after),
                       "gen1_gen2_observably_different": bytes1 != bytes2, "gen1_sha256_before": common.sha256_bytes(bytes1)}
    checks.add("rollback_bytes_equal", switch.to_gen == first and after == bytes1 and bytes1 != bytes2 and store.verify_generation(first).ok and store.verify_generation(second).ok and store.verify_audit_chain(), **out["rollback"])
    forward = store.activate(second)
    with store.reader() as reader:
        again = common.answers_bytes(common.answers(reader, hidden, rs))
    out["roll_forward"] = {"to": forward.to_gen, "answers_bytes_equal_gen2": again == bytes2}
    checks.add("roll_forward", forward.to_gen == second and again == bytes2, **out["roll_forward"])
    store.rollback()
    new = store.publish_items(imp2.items, hidden_names=hidden)
    out["numbering"] = {"new_generation": new.gen_id, "generation_2_intact": store.verify_generation(second).ok, "folder_2_exists": store.gen_dir(second).is_dir(), "generations": store.generation_ids()}
    checks.add("numbering_after_rollback", new.gen_id == second + 1 and store.verify_generation(second).ok and store.gen_dir(second).is_dir() and store.generation_ids() == [first, second, new.gen_id], **out["numbering"])

    # corrupt active: recovery refuses it and falls back; activating a corrupt generation is refused; the read path of a pinned generation does not re-verify
    copy = tmp / "tamper_active"
    shutil.copytree(store.root, copy)
    _flip(copy / store.gen_dir(new.gen_id).name / ks.ITEMS_FILE_NAME)
    broken = ks.KnowledgeStore(common.store_settings(copy))
    verify = broken.verify_generation(new.gen_id).ok
    try:
        broken.activate(new.gen_id)
        activate_refused = False
    except ks.StoreRefusedError:
        activate_refused = True
    report = broken.recover()
    out["corrupt_active"] = {"verify_ok": verify, "activate_refused": activate_refused, "recovery_refused": report.refused, "fell_back_to": report.fell_back_to, "active_after": broken.active_generation(),
                             "read_path_note": common.settings()["notes"]["read_path"]}
    checks.add("corrupt_active_refused", (not verify) and activate_refused and report.refused[:1] == [new.gen_id] and report.fell_back_to == second and broken.active_generation() == second, **out["corrupt_active"])

    copy = tmp / "tamper_candidate"
    shutil.copytree(store.root, copy)
    _flip(copy / store.gen_dir(second).name / ks.ITEMS_FILE_NAME)
    skipping = ks.KnowledgeStore(common.store_settings(copy))
    skipped = skipping.rollback()
    out["corrupt_candidate"] = {"from": skipped.from_gen, "to": skipped.to_gen, "skipped": skipped.skipped}
    checks.add("corrupt_candidate_skipped", (skipped.from_gen, skipped.to_gen, skipped.skipped) == (new.gen_id, first, [second]), **out["corrupt_candidate"])

    copy = tmp / "tamper_all"
    shutil.copytree(store.root, copy)
    _flip(copy / store.gen_dir(second).name / ks.ITEMS_FILE_NAME)
    _flip(copy / store.gen_dir(first).name / ks.ITEMS_FILE_NAME)
    none = ks.KnowledgeStore(common.store_settings(copy))
    before = none.active_generation()
    try:
        none.rollback()
        refused, message = False, None
    except ks.StoreRefusedError as exc:
        refused, message = True, exc.message_id
    out["no_valid_candidate"] = {"refused": refused, "message_id": message, "active_unchanged": none.active_generation() == before}
    checks.add("no_valid_candidate_refused", refused and none.active_generation() == before, **out["no_valid_candidate"])
    return out
