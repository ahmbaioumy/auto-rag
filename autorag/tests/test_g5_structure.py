"""G5 step 2a: owner rule, structure capture, per-column result for G4, selection before profiling (PM-RULING 1, 2, 4, 8).

Real SQLite database with unknown names, real discovery.scan, real import_knowledge, real publish. Nothing is injected but the
settings (as an admin would save them)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from autorag.engine import config as cfg_mod
from autorag.engine import discovery
from autorag.engine import knowledge_import as ki
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_refresh as kr
from autorag.engine import knowledge_store as ks
from autorag.engine import refresh_contract as rc
from autorag.engine.sql_connector import ReadOnlySqlConnector

SRC = "src_reporting"
# Values that must never reach the store (row values, the one e-mail among ordinary notes).
_LONE_EMAIL = "solo.person@example.invalid"
_ROW_VALUES = ("plain remark", "quokka", "ZEBRA", "contact.row", _LONE_EMAIL)


def _db(path: Path, statements: list[str]) -> Path:
    with sqlite3.connect(path) as conn:
        for sql in statements:
            conn.execute(sql)
    return path


def _unknown_db(path: Path) -> Path:
    sql = [
        'CREATE TABLE "Kunden Liste" ("Kunden Nr" TEXT PRIMARY KEY, "select" TEXT, notiz TEXT, email TEXT)',
        "CREATE TABLE leer (id INTEGER PRIMARY KEY, wert TEXT)",
        "CREATE TABLE ohne_schluessel (a TEXT, b INTEGER)",
        "CREATE TABLE nullen (id INTEGER PRIMARY KEY, nichts TEXT)",
        "CREATE TABLE geheim_tab (id INTEGER PRIMARY KEY, x TEXT)",
    ]
    for n in range(1, 31):
        note = f"contact me at {_LONE_EMAIL}" if n == 7 else f"plain remark number {n}"
        sql.append(
            f"INSERT INTO \"Kunden Liste\" VALUES ('K-ZEBRA-{n:03d}', 'v{n % 3}', '{note}', 'contact.row{n}@example.invalid')"
        )
        sql.append(f"INSERT INTO ohne_schluessel VALUES ('quokka {n}', {n})")
        sql.append(f"INSERT INTO nullen VALUES ({n}, NULL)")
        sql.append(f"INSERT INTO geheim_tab VALUES ({n}, 'x{n}')")
    return _db(path, sql)


def _service(db: Path, *, selected: list[str] | None = None, excluded: list[str] | None = None, output_dir: Path | None = None):
    base = cfg_mod.ConfigService()
    data = base.load().to_dict()
    data["sources"]["sql_connections"] = [{"id": SRC, "dialect": "sqlite", "server": "local", "database": str(db)}]
    data["sources"]["selected_tables"] = list(selected or [])
    data["auto_build"]["excluded_tables"] = list(excluded or [])
    if output_dir is not None:
        data["discovery"]["output_dir"] = str(output_dir)
    built = base._validate_and_build(data)

    class _Svc(cfg_mod.ConfigService):
        def load(self, overrides: Any = None):  # type: ignore[override]
            return built

    return _Svc()


def _factory(db: Path, svc: cfg_mod.ConfigService, asked: list[list[str]] | None = None):
    def factory(allowed):
        if asked is not None:
            asked.append([str(a) for a in allowed])
        return ReadOnlySqlConnector.for_sqlite(db, allowed_tables=list(allowed), config_service=svc)

    return factory


def _scan(db: Path, svc: cfg_mod.ConfigService, asked: list[list[str]] | None = None, **kw: Any) -> discovery.Snapshot:
    catalog = ReadOnlySqlConnector.for_sqlite(db, allowed_tables=[], config_service=svc)
    return discovery.scan(catalog, data_connector_factory=_factory(db, svc, asked), config_service=svc, config=svc.load(), **kw)


def _store(root: Path) -> ks.KnowledgeStore:
    return ks.KnowledgeStore(ks.StoreSettings(str(root), 2, 2, 10, 5, 3, 1))


def _publish_structure(tmp_path: Path, db: Path, svc: cfg_mod.ConfigService):
    snap = _scan(db, svc, selected_tables=svc.load().get("sources.selected_tables"), write_output=False)
    res = ki.import_knowledge(config=svc.load(), config_service=svc, snapshot=snap, snapshot_label=SRC)
    store = _store(tmp_path / "store")
    coord = kr.RefreshCoordinator(store, config_service=svc)
    pub = coord.publish([coord.build_structure_capture(SRC, snap, res.items, "structure-mark")], "structure-run-1")
    return snap, res, store, pub


def _all_store_bytes(root: Path) -> bytes:
    return b"".join(p.read_bytes() for p in root.rglob("*") if p.is_file())


# ---- owner rule (PM ruling 1, decision 1) -----------------------------------------------------------------------------
def _item(kind: str, file: str | None, scope: dict[str, str] | None = None) -> km.KnowledgeItem:
    return km.build_item(
        item_id=f"{kind}:x", kind="grain_candidate", subject="main.t", scope=scope or {}, effective_from=None, effective_to=None,
        grain=km.Grain(keys=["id"]), additivity=None, authority="data_evidence", owner="system", trust_level="inferred",
        source=km.ItemSource(kind=kind, locator="main.t", file=file), inputs=[("x", "y", None)], content={"keys": ["id"]},
    )


def test_owner_rule_falls_back_to_file_only_for_structure_items_of_a_configured_sql_source() -> None:
    sql = {SRC}
    assert kr.item_owner(_item("snapshot", SRC), sql) == SRC
    assert kr.item_owner(_item("relationship", SRC), sql) == SRC
    assert kr.item_owner(_item("snapshot", "other_db"), sql) == ""  # not a configured SQL source
    for kind in ("pack", "admin_edit", "document", "sql"):  # pack, admin and document items never fall back
        assert kr.item_owner(_item(kind, SRC), sql) == ""
    assert kr.item_owner(_item("pack", SRC, {"source_id": "src_x"}), sql) == "src_x"  # scope always wins


def test_relationship_items_name_their_snapshot_label_as_file(tmp_path: Path) -> None:
    db = _db(tmp_path / "rel.sqlite", [
        "CREATE TABLE kopf (id INTEGER PRIMARY KEY)",
        "CREATE TABLE zeile (id INTEGER PRIMARY KEY, kopf_id INTEGER REFERENCES kopf(id))",
        "INSERT INTO kopf VALUES (1)",
        "INSERT INTO zeile VALUES (1, 1)",
    ])
    svc = _service(db)
    snap = _scan(db, svc, write_output=False)
    from autorag.engine.join_evidence import propose_joins  # the production join step

    joins = propose_joins(snap, data_connector_factory=_factory(db, svc), config_service=svc, config=svc.load())
    res = ki.import_knowledge(config=svc.load(), config_service=svc, snapshot=snap, snapshot_label=SRC, relationships=joins)
    rels = [i for i in res.items if i.kind == "relationship"]
    assert rels and all(i.source is not None and i.source.file == SRC for i in rels)
    assert all(kr.item_owner(i, {SRC}) == SRC for i in res.items if i.source and i.source.kind in km.STRUCTURE_SOURCE_KINDS)


# ---- selection and exclusion act before profiling; no output file (ruling 8, decisions 2 and 3) ---------------------------
def test_only_selected_tables_are_profiled_and_the_refresh_scan_writes_no_file(tmp_path: Path) -> None:
    db = _unknown_db(tmp_path / "u.sqlite")
    out = tmp_path / "scan_out"
    svc = _service(db, selected=["Kunden Liste"], output_dir=out)
    asked: list[list[str]] = []
    snap = _scan(db, svc, asked, selected_tables=["Kunden Liste"], write_output=False)
    assert [t.name for t in snap.tables] == ["Kunden Liste"]
    assert asked and all(set(a) <= {"Kunden Liste"} for a in asked)  # no other table ever reached the data connection
    assert not out.exists() or not any(out.iterdir())
    assert discovery.SELECTED_TABLE_MISSING not in {b.reason_id for b in snap.blind_spots}


def test_a_selected_table_that_does_not_exist_is_a_blind_spot_not_ignored(tmp_path: Path) -> None:
    db = _unknown_db(tmp_path / "u.sqlite")
    svc = _service(db, selected=["Kunden Liste", "gibt_es_nicht"])
    snap = _scan(db, svc, selected_tables=["Kunden Liste", "gibt_es_nicht"], write_output=False)
    missing = [b for b in snap.blind_spots if b.reason_id == discovery.SELECTED_TABLE_MISSING]
    assert [b.table for b in missing] == ["gibt_es_nicht"]


def test_an_excluded_table_is_never_profiled(tmp_path: Path) -> None:
    db = _unknown_db(tmp_path / "u.sqlite")
    svc = _service(db, excluded=["geheim_tab"])
    asked: list[list[str]] = []
    snap = _scan(db, svc, asked, write_output=False)
    assert "geheim_tab" not in {t.name for t in snap.tables}
    assert asked and all("geheim_tab" not in a for a in asked)


# ---- structure publication: one result per column, no values stored (ruling 2, 4, addition) ------------------------------
def test_structure_publish_classifies_every_column_once_and_stores_no_value(tmp_path: Path) -> None:
    db = _unknown_db(tmp_path / "u.sqlite")
    svc = _service(db, excluded=["geheim_tab"])
    snap, _res, store, pub = _publish_structure(tmp_path, db, svc)
    assert pub.published, pub.message_id
    tags = kr.read_column_tags(store, pub.generation, SRC)
    expected = {f"{t.schema_name}.{t.name}/{c.name}" for t in snap.tables for c in t.columns}
    assert set(tags) == expected and expected  # every column has exactly one entry, none silently missing
    assert set(tags.values()) <= kr.COLUMN_TAGS
    assert tags["main.Kunden Liste/email"] == kr.TAG_SECRET  # name match: cannot tell password from e-mail -> secret
    assert tags["main.Kunden Liste/notiz"] == kr.TAG_PUBLIC  # one e-mail among ordinary notes: checked, below the share
    assert tags["main.nullen/nichts"] == kr.TAG_UNCHECKED  # all NULL
    assert tags["main.leer/wert"] == kr.TAG_UNCHECKED  # empty table
    assert all(tags[k] == kr.TAG_PUBLIC for k in ("main.ohne_schluessel/a", "main.ohne_schluessel/b"))
    assert not any(k.startswith("main.geheim_tab/") for k in tags)
    blob = _all_store_bytes(store.root)
    for value in _ROW_VALUES:
        assert value.encode("utf-8") not in blob, value
    stored = kr._structure_snapshots((store.gen_dir(pub.generation) / "structure_snapshots.json").read_bytes())[SRC]
    assert all(not t.samples and all(c.min_value is None and c.max_value is None for c in t.columns) for t in stored.tables)


def test_a_database_of_only_keyless_unrelated_tables_publishes_and_can_be_prepared(tmp_path: Path) -> None:
    db = _db(tmp_path / "k.sqlite", ["CREATE TABLE eins (a TEXT)", "CREATE TABLE zwei (b INTEGER)"]
             + [f"INSERT INTO eins VALUES ('quokka {n}')" for n in range(20)]
             + [f"INSERT INTO zwei VALUES ({n})" for n in range(20)])
    svc = _service(db)
    snap, res, store, pub = _publish_structure(tmp_path, db, svc)
    assert not [i for i in res.items if i.kind == "grain_candidate"]
    assert pub.published, pub.message_id
    assert set(kr.read_column_tags(store, pub.generation, SRC)) == {"main.eins/a", "main.zwei/b"}
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", ["reader"], [SRC])
    handoff = kr.AnswerOrchestrator(store, acl, config_service=svc).prepare("How many rows are in eins?", "alice", source_ids=(SRC,))
    assert handoff.pin.generation == pub.generation


def test_an_incomplete_scan_marks_every_column_unchecked(tmp_path: Path) -> None:
    db = _unknown_db(tmp_path / "u.sqlite")
    svc = _service(db, selected=["Kunden Liste", "gibt_es_nicht"])
    _snap, _res, store, pub = _publish_structure(tmp_path, db, svc)
    tags = kr.read_column_tags(store, pub.generation, SRC)
    assert tags and set(tags.values()) == {kr.TAG_UNCHECKED}


def test_without_values_keeps_structure_and_counts_only(tmp_path: Path) -> None:
    db = _unknown_db(tmp_path / "u.sqlite")
    snap = _scan(db, _service(db), write_output=False)
    bare = discovery.without_values(snap)
    assert [t.name for t in bare.tables] == [t.name for t in snap.tables]
    assert [t.row_count for t in bare.tables] == [t.row_count for t in snap.tables]
    assert all(not t.samples for t in bare.tables)
    assert discovery.read_snapshot(bare.model_dump_json()).content_sha256 == bare.content_sha256


@pytest.mark.parametrize("field", ["pack_item", "unknown_file"])
def test_a_structure_capture_with_a_foreign_item_is_refused(tmp_path: Path, field: str) -> None:
    db = _unknown_db(tmp_path / "u.sqlite")
    svc = _service(db)
    snap = _scan(db, svc, write_output=False)
    foreign = _item("snapshot", "other_db") if field == "unknown_file" else _item("pack", SRC)
    coord = kr.RefreshCoordinator(_store(tmp_path / "store"), config_service=svc)
    pub = coord.publish([coord.build_structure_capture(SRC, snap, [foreign], "m")], "run-foreign")
    assert isinstance(pub, rc.PublicationResult) and not pub.published
