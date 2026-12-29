from __future__ import annotations

from autorag.engine.source_registry import SourceRegistry


def test_same_path_is_stable_and_database_namespaces_are_distinct(tmp_path):
    registry = SourceRegistry(tmp_path / "sources.sqlite")
    first = registry.get_identity("table", ("server-a", "db-a", "dbo", "calls"))
    same = registry.get_identity("table", ("server-a", "db-a", "dbo", "calls"))
    other_database = registry.get_identity("table", ("server-a", "db-b", "dbo", "calls"))
    assert first.id == same.id
    assert first.id != other_database.id


def test_proven_native_identity_keeps_id_across_rename(tmp_path):
    registry = SourceRegistry(tmp_path / "sources.sqlite")
    first = registry.get_identity("table", ("server", "db", "dbo", "old_name"),
                                  native_key="object:814/create:2025-01-02T03:04:05")
    renamed = registry.get_identity("table", ("server", "db", "dbo", "new_name"),
                                    native_key="object:814/create:2025-01-02T03:04:05")
    assert first.id == renamed.id
    assert first.incarnation == renamed.incarnation


def test_recreated_native_object_gets_new_id_and_incarnation(tmp_path):
    registry = SourceRegistry(tmp_path / "sources.sqlite")
    first = registry.get_identity("table", ("server", "db", "dbo", "calls"), native_key="object:814/create:old")
    recreated = registry.get_identity("table", ("server", "db", "dbo", "calls"), native_key="object:927/create:new")
    assert first.id != recreated.id
    assert first.incarnation != recreated.incarnation


def test_native_identity_enrichment_keeps_same_path_id(tmp_path):
    registry = SourceRegistry(tmp_path / "sources.sqlite")
    first = registry.get_identity("table", ("server", "db", "dbo", "calls"))
    enriched = registry.get_identity("table", first.path, native_key="object:814/create:old")
    assert enriched.id == first.id
    assert enriched.incarnation == first.incarnation


def test_registry_reopen_preserves_identity(tmp_path):
    path = tmp_path / "sources.sqlite"
    first = SourceRegistry(path).get_id("document", ("share", "brief.md"))
    assert SourceRegistry(path).get_id("document", ("share", "brief.md")) == first


def test_reconciled_drop_and_recreate_gets_new_incarnation(tmp_path):
    registry = SourceRegistry(tmp_path / "sources.sqlite")
    path = ("server", "db", "dbo", "calls")
    first = registry.get_identity("table", path)
    registry.reconcile_scope("table", ("server", "db", "dbo"), ())
    recreated = registry.get_identity("table", path)
    assert first.id != recreated.id
    assert first.incarnation != recreated.incarnation
