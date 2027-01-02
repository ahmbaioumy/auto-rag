"""Order layfast: the same prepared data published by two trees. `prepare` runs the app's Build and the admin's answers
once; `publish` publishes that folder, confirms the recommended choices and one figure, and writes every table and
field of the generation in use, the stored layer and the admin's page as one JSON file, nothing blanked: what may
differ is named field by field in `test_layer_speed.MAY_DIFFER`.

    python layfast_same.py prepare <work folder>
    python layfast_same.py publish <work folder> <out.json>        (on a fresh copy of the prepared folder each time)
"""
from __future__ import annotations

import json
import sqlite3
import sys
import unittest
from contextlib import closing
from dataclasses import asdict, is_dataclass, replace
from pathlib import Path

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import build_run
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_layer as kl
from autorag.engine import knowledge_store as ks
from autorag.engine import layer_publish
from autorag.engine import value_store as vs
from autorag.engine.audit import AuditStore
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.rights import AuthPolicySource
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_build_publish as bp
from autorag.tests import topic_calls as tc

def setup(work: Path):
    svc = ConfigService.for_settings_file(work / "settings.yaml")
    egress = EgressGuard.from_config(svc.load(), config_service=svc, audit_db_path=work / "egress.sqlite",
                                     last_block_path=work / "block.json")
    return svc, egress


def prepare(work: Path) -> None:
    svc, egress = setup(work)
    databases = tc.sources(work / "sources", bp.SIZE)
    sources = [layer_publish.reading(name, lambda path=path: path, svc, None, egress) for name, path in databases.items()]
    made = bp.build(sources, svc=svc, data=work / "data")
    service = BuildReviewService(work / "data", svc=svc)
    bp.answer_on_the_pages(service, made)
    assert service.finish("admin") == "saved"


def plain(value):
    if is_dataclass(value):
        value = asdict(value)
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted((plain(v) for v in value), key=repr)
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    return value if value is None or isinstance(value, (bool, int, float)) else str(value)


def database(path: Path) -> dict:
    out = {}
    with closing(sqlite3.connect(path)) as db:
        for name, sql in db.execute("SELECT name,sql FROM sqlite_master ORDER BY name").fetchall():
            if db.execute("SELECT type FROM sqlite_master WHERE name=?", (name,)).fetchone()[0] != "table":
                out[name] = {"definition": sql}
                continue
            cursor = db.execute(f'SELECT * FROM "{name}"')
            heads = [d[0] for d in cursor.description]
            out[name] = {"definition": sql, "columns": heads,
                         "rows": [dict(zip(heads, plain(list(row)))) for row in cursor.fetchall()]}  # the stored order
    return out


def generation_files(store: KnowledgeStore) -> dict:
    folder, out = store.gen_dir(store.active_generation()), {}
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        name = path.relative_to(folder).as_posix()
        if path.suffix == ".sqlite":
            out[name] = database(path)
        elif path.suffix == ".json":
            held = json.loads(path.read_text(encoding="utf-8"))
            if name == kl.FILE:  # the stored model decoded, and beside it everything else the file holds (its keys)
                out["layer_envelope"] = {ident: {k: v for k, v in one.items() if k != "build"}
                                         for ident, one in held["sources"].items()} | {
                    "": {k: v for k, v in held.items() if k != "sources"}}
                held = {ident: plain(kl.decode(one["build"])) for ident, one in held["sources"].items()}
            out[name] = held
            if name == vs.VALUES_FILE:  # the generation holds the name only; the values stand in the file it names
                out["member_values"] = plain(vs.load(store, path.read_bytes()))
        else:
            out[name] = path.read_bytes().hex()
    return out


def publish(work: Path, target: Path) -> None:
    svc, egress = setup(work)
    store = KnowledgeStore(replace(StoreSettings.from_config(svc), store_folder=str(work / "store")))
    service = BuildReviewService(work / "data", svc=svc)
    served = {}
    service.publisher = lambda actor: served.update(
        layer=layer_publish.publish_run(work / "data", svc=svc, store=store, egress=egress, actor=actor))
    assert service.publish("admin") == "saved"
    source, shown = served["layer"]
    case = unittest.TestCase()
    auth = tr._auth(case)  # noqa: SLF001
    auth.grant_resource("analyst", [source.source_id])
    _engine, _entry, admin = app_main.build_source_components(
        source, store=store, config=shown.load(), config_service=shown, pack={}, egress=egress,
        audit=AuditStore(work / "audit.sqlite"), gate=af.make_gate(shown, AuthPolicySource(auth)), auth=auth)
    assert isinstance(admin.recommended(by="admin"), int)
    open_ones = sorted((e["proposal"] for _t, listed in admin.columns("admin")["tables"] for e in listed
                        if not e["choice"] and gm.OP_SUM in e["proposal"].allowed), key=lambda p: p.subject)
    assert admin.choose(open_ones[0].subject, gm.OP_SUM, by="admin", name="", words=(), time_column="") == "saved"
    assert service.publish("admin") == "saved"  # the same prepared figures once more: the decisions stay
    _outcome, _packages, approved = build_run.approve(work / "data", svc)
    seen = {"files": generation_files(store), "page": plain(admin.columns("admin")), "table": approved.table_name}
    target.write_text(json.dumps(seen, ensure_ascii=False, sort_keys=True, indent=0), encoding="utf-8")  # nothing blanked
    case.doCleanups()


if __name__ == "__main__":
    folder = Path(sys.argv[2]).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if sys.argv[1] == "prepare":
        prepare(folder)
    else:
        publish(folder, Path(sys.argv[3]).resolve())
