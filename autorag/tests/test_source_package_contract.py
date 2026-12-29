"""Contract checks for the immutable source, group, and copy boundaries."""

from __future__ import annotations

import datetime as dt
import json
import math
import struct
from typing import get_origin

import pytest
from pydantic import ValidationError

from autorag.engine.canonical_copy import Cell, CopyManifest, CopyRow, CopyTable, Counts, RowProvenance, TimedSource, validate_copy_rows
from autorag.engine.knowledge_model import canonical_json, sha256_hex
from autorag.engine.source_package import (
    ArtifactRef, Column, Coverage, CoverageUnit, DataTime, Decision, Dependency, Envelope, Evidence, Grain, Locator, PackageError,
    Key, Link, Part, Presence, Profile, Resource, Rights, Scalar, Span, TablePayload, TextPayload, TypeSpec, Version,
    _primitive, assembly_inventory_hash, package_hash, read_package, recombine_packages, split_package,
    SET_LIKE_TUPLE_FIELDS, ORDERED_TUPLE_FIELDS,
)
from autorag.engine.topic_group import (
    CanonicalColumn, CodePair, CorrectionRule, GroupCard, IdentityRule, Mapping, Member, validate_group,
)

UTC = dt.timezone.utc
HASH = "a" * 64


def _locator(**changes):
    fields = dict(uri="registered:source", page=None, sheet=None, region=None, row=None, column=None,
                  start=None, end=None, selector=None)
    return Locator(**{**fields, **changes})


def _type(kind="int"):
    return TypeSpec(kind=kind, native_name=kind, precision=None, scale=None, max_length=None, timezone=None, collation=None)


def _resource(resource_id, kind, name, parent_id=None, source_id="source"):
    return Resource(id=resource_id, parent_id=parent_id, source_id=source_id, kind=kind, name=name,
                    native_key=None, incarnation="incarnation", locator=_locator())


def _decision(state="unknown"):
    return Decision(id="decision", state=state, actor_id=None, decided_at=None, answer_verbatim=None,
                    proposal_hash=HASH, evidence=(), dependencies=())


def _approved_decision():
    return Decision(id="decision", state="approved", actor_id="actor", decided_at=dt.datetime(2026, 1, 1, tzinfo=UTC),
                    answer_verbatim="confirmed", proposal_hash=HASH,
                    evidence=(Evidence(content_id="evidence", content_hash=HASH, locator=_locator(), quote="confirmed"),),
                    dependencies=(Dependency(kind="source", id="source", revision=HASH),))


def _package(count=1, private=False, profiles=(), deps=(), table_id="table", source_id="source"):
    source = _resource(source_id, "source", "Source", source_id=source_id)
    table_resource = _resource(table_id, "table", "Calls", source_id, source_id)
    columns = tuple(Column(resource=_resource(f"{table_id}-col-{index}", "column", f"Column {index}", table_id, source_id), ordinal=index + 1,
                          type=_type(), nullable=True, privacy=private if isinstance(private, str) else ("private" if private else "public"),
                          metadata_visible=True, comment=None) for index in range(count))
    table = TablePayload(table=table_resource, columns=columns, profiles=tuple(profiles), keys=(), links=(),
                         grain=Grain(state="unknown", description=None, row_kind="unknown", identity_columns=(),
                                     period_column_id=None, decision=_decision()), presence=(), source_rows=None,
                         copy_table_id="copy-table", schema_hash=HASH)
    now = dt.datetime(2026, 1, 1, tzinfo=UTC)
    envelope = Envelope(format=Version(major=1, minor=0), package_id="package", revision=1, payload_kind="TABLE",
                        source_id=source_id, resource_id=table_id, original_locator=_locator(),
                        data_time=DataTime(read_started=now, read_finished=now, source_modified=None, snapshot_at=None,
                                           basis="unestablished", consistency_token=None, source_timezone=None),
                        rights=Rights(policy_id="policy", revision=HASH, resource_ids=(source_id, table_id),
                                      row_scope_id="scope", allowed_roles=(), deny_roles=(), admin_only=False),
                        content_fingerprint=HASH, extraction_name="extractor", extraction_version="1",
                        dependencies=tuple(deps), coverage=Coverage(inventory_complete=True, inventory_hash=HASH,
                            units=(), copy_complete=True, schema_complete=True, profiles_complete=False, reasons=()),
                        part=Part(assembly_id="assembly", index=0, count=1, inventory_hash=assembly_inventory_hash("TABLE", table),
                                  column_ids=tuple(column.resource.id for column in columns), span_ids=()),
                        retained=(), related_resource_ids=(), package_hash=HASH, payload=table)
    return envelope.model_copy(update={"package_hash": package_hash(envelope)})


def _text_package(words=("alpha", "beta", "gamma")):
    source = _resource("source", "source", "Source")
    document = _resource("document", "document", "Notes", "source")
    whole = "".join(words)
    spans = []
    offset = 0
    for order, word in enumerate(words):
        spans.append(Span(id=f"span-{order}", locator=_locator(start=offset, end=offset + len(word)), heading_path=(),
                          order=order, artifact_content_id="artifact", start=offset, end=offset + len(word),
                          text=word, method="native", limitations=(),
                          rights=Rights(policy_id="policy", revision=HASH, resource_ids=("source", "document"),
                                        row_scope_id="scope", allowed_roles=(), deny_roles=(), admin_only=False)))
        offset += len(word)
    text = TextPayload(document=document, title="Notes", spans=tuple(spans), linked_table_ids=(), extraction_limitations=())
    envelope = Envelope(format=Version(major=1, minor=0), package_id="text-package", revision=1, payload_kind="TEXT",
                        source_id="source", resource_id="document", original_locator=_locator(),
                        data_time=DataTime(read_started=dt.datetime(2026, 1, 1, tzinfo=UTC),
                                           read_finished=dt.datetime(2026, 1, 1, tzinfo=UTC), source_modified=None,
                                           snapshot_at=None, basis="immutable_bytes", consistency_token=None, source_timezone=None),
                        rights=Rights(policy_id="policy", revision=HASH, resource_ids=("source", "document"),
                                      row_scope_id="scope", allowed_roles=(), deny_roles=(), admin_only=False),
                        content_fingerprint=HASH, extraction_name="text-reader", extraction_version="1", dependencies=(),
                        coverage=Coverage(inventory_complete=True, inventory_hash=HASH, units=(), copy_complete=True,
                                          schema_complete=True, profiles_complete=False, reasons=()),
                        part=Part(assembly_id="text-assembly", index=0, count=1,
                                  inventory_hash=assembly_inventory_hash("TEXT", text), column_ids=(),
                                  span_ids=tuple(span.id for span in spans)),
                        retained=(ArtifactRef(content_id="artifact", path="notes.txt", sha256=HASH, bytes=len(whole.encode("utf-8")),
                                              media_type="text/plain;charset=utf-8"),),
                        related_resource_ids=(), package_hash=HASH, payload=text)
    return envelope.model_copy(update={"package_hash": package_hash(envelope)})


def test_wide_inventory_recombines():
    package = _package(2105)
    parts = split_package(package, {"max_columns": 40})
    assert len(parts) == 53
    combined = recombine_packages(parts)
    assert len(combined.payload.columns) == 2105
    assert len({column.resource.id for column in combined.payload.columns}) == 2105
    with pytest.raises(PackageError, match="missing_parts"):
        recombine_packages(parts[:17] + parts[18:])


def test_inventory_hash_catches_column_removed_with_its_part_id():
    package = _package(3)
    parts = split_package(package, {"max_columns": 2})
    first = parts[0]
    payload = first.payload.model_copy(update={"columns": first.payload.columns[:1]})
    part = first.part.model_copy(update={"column_ids": first.part.column_ids[:1]})
    forged = first.model_copy(update={"payload": payload, "part": part, "package_hash": HASH})
    forged = forged.model_copy(update={"package_hash": package_hash(forged)})
    with pytest.raises(PackageError, match="inventory_mismatch"):
        recombine_packages((forged, parts[1]))
    unsplit = package.model_copy(update={"part": package.part.model_copy(update={"inventory_hash": HASH}), "package_hash": HASH})
    with pytest.raises(ValidationError):
        Envelope.model_validate(unsplit.model_dump(mode="python"))


def test_part_inventory_ids_reject_duplicates():
    package = _package(2)
    duplicate = package.part.model_copy(update={"column_ids": (package.part.column_ids[0],) * 2})
    forged = package.model_copy(update={"part": duplicate, "package_hash": HASH})
    forged = forged.model_copy(update={"package_hash": package_hash(forged)})
    with pytest.raises(ValidationError):
        Envelope.model_validate(forged.model_dump(mode="python"))
    text = _text_package(("alpha", "beta"))
    duplicate_text = text.part.model_copy(update={"span_ids": (text.part.span_ids[0],) * 2})
    forged_text = text.model_copy(update={"part": duplicate_text, "package_hash": HASH})
    with pytest.raises(ValidationError):
        Envelope.model_validate(forged_text.model_dump(mode="python"))


def test_text_split_preserves_spans_and_recombines():
    package = _text_package(("alpha", "beta", "gamma"))
    parts = split_package(package, {"max_spans": 2, "max_chars": 12})
    assert tuple(len(part.payload.spans) for part in parts) == (2, 1)
    assert tuple(span.text for span in recombine_packages(parts).payload.spans) == ("alpha", "beta", "gamma")
    with pytest.raises(PackageError, match="span_exceeds_size_limit"):
        split_package(package, {"max_chars": 4})


def test_set_like_tuple_fields_do_not_change_package_hash():
    package = _package(count=2, deps=(Dependency(kind="source", id="source-dep", revision=HASH),))
    rights = package.rights.model_copy(update={"resource_ids": tuple(reversed(package.rights.resource_ids))})
    reordered = package.model_copy(update={"rights": rights,
        "related_resource_ids": tuple(reversed(package.related_resource_ids)),
        "part": package.part.model_copy(update={"column_ids": tuple(reversed(package.part.column_ids))})})
    assert package_hash(package) == package_hash(reordered)


def test_every_package_tuple_field_has_an_explicit_order_classification():
    models = (Dependency, Locator, Resource, Rights, DataTime, Evidence, Decision, CoverageUnit, Coverage,
              ArtifactRef, Part, TypeSpec, Scalar, Column, Profile, Key, Link, Grain, Presence, TablePayload,
              Span, TextPayload, Envelope)
    actual = {f"{model.__name__}.{name}" for model in models for name, field in model.model_fields.items()
              if get_origin(field.annotation) is tuple}
    assert actual == set(SET_LIKE_TUPLE_FIELDS) | set(ORDERED_TUPLE_FIELDS)


def test_rename_keeps_identity():
    package = _package()
    old = package.payload.columns[0]
    renamed_resource = old.resource.model_copy(update={"name": "Seconds"})
    renamed_column = old.model_copy(update={"resource": renamed_resource})
    assert renamed_column.resource.id == old.resource.id
    assert renamed_column.resource.name != old.resource.name
    renamed_payload = package.payload.model_copy(update={"columns": (renamed_column,), "schema_hash": "b" * 64})
    renamed_package = package.model_copy(update={"payload": renamed_payload})
    assert renamed_package.payload.schema_hash != package.payload.schema_hash
    assert package_hash(renamed_package) != package_hash(package)


def test_absent_null_zero_empty():
    zero = Scalar(type=_type("int"), lexical="0")
    empty = Scalar(type=_type("text"), lexical="")
    assert zero.lexical == "0" and empty.lexical == ""
    assert Cell(column_id="zero", state="value", value=zero, locator=None, reason=None) != Cell(column_id="zero", state="null", value=None, locator=None, reason=None)
    assert Cell(column_id="missing", state="absent", value=None, locator=None, reason=None) != Cell(column_id="zero", state="null", value=None, locator=None, reason=None)
    assert zero != empty


def test_private_value_never_serialized():
    for privacy in ("private", "unclassified"):
        profile = Profile(column_id="table-col-0", scope_hash=HASH, method="full", examined_rows=1, population_rows=1,
                          truncated=False, null_count=0, distinct_count=1, minimum=Scalar(type=_type("text"), lexical="555-0198"),
                          maximum=None, examples=(Scalar(type=_type("text"), lexical="555-0198"),), limitations=())
        with pytest.raises(ValidationError):
            _package(private=privacy, profiles=(profile,))
        safe = Profile(column_id="table-col-0", scope_hash=HASH, method="none", examined_rows=0, population_rows=None,
                        truncated=False, null_count=None, distinct_count=None, minimum=None, maximum=None, examples=(), limitations=())
        package = _package(private=privacy, profiles=(safe,))
        assert privacy in ("private", "unclassified") and "555-0198" not in canonical_json(package.model_dump(mode="json"))


def test_truncated_profile_complete_copy():
    profile = Profile(column_id="table-col-0", scope_hash=HASH, method="sample", examined_rows=100, population_rows=900,
                      truncated=True, null_count=2, distinct_count=None, minimum=None, maximum=None, examples=(), limitations=())
    package = _package(profiles=(profile,))
    assert package.coverage.copy_complete is True
    assert package.coverage.profiles_complete is False
    assert package.payload.profiles[0].distinct_count is None


def test_same_table_two_databases():
    left = _package(table_id="table-db1", source_id="database-1")
    right = _package(table_id="table-db2", source_id="database-2")
    assert left.payload.table.name == right.payload.table.name
    assert left.payload.table.id != right.payload.table.id
    assert left.payload.columns[0].resource.id != right.payload.columns[0].resource.id


def test_hash_stable_under_reordering_and_sensitive_to_values_and_dependencies():
    dependencies = (Dependency(kind="schema", id="schema-a", revision=HASH),
                    Dependency(kind="source", id="source-a", revision=HASH))
    first = _package(deps=dependencies)
    reordered = first.model_copy(update={"dependencies": tuple(reversed(first.dependencies))})
    assert package_hash(first) == package_hash(reordered)
    columns_reversed = first.payload.model_copy(update={"columns": tuple(reversed(first.payload.columns))})
    assert package_hash(first) == package_hash(first.model_copy(update={"payload": columns_reversed}))
    changed_column = first.payload.columns[0].model_copy(update={"comment": "changed"})
    changed_payload = first.payload.model_copy(update={"columns": (changed_column,)})
    assert package_hash(first) != package_hash(first.model_copy(update={"payload": changed_payload}))
    changed = _package(deps=(Dependency(kind="schema", id="schema-b", revision=HASH),))
    assert package_hash(first) != package_hash(changed)
    profiled = _package(profiles=(Profile(column_id="table-col-0", scope_hash=HASH, method="full", examined_rows=1,
                      population_rows=1, truncated=False, null_count=0, distinct_count=1,
                      minimum=Scalar(type=_type("int"), lexical="1"), maximum=Scalar(type=_type("int"), lexical="1"),
                      examples=(), limitations=()),))
    changed_value = profiled.payload.model_copy(update={"profiles": (profiled.payload.profiles[0].model_copy(update={
        "minimum": Scalar(type=_type("int"), lexical="2")}),)})
    assert package_hash(profiled) != package_hash(profiled.model_copy(update={"payload": changed_value}))
    changed_rights = first.model_copy(update={"rights": first.rights.model_copy(update={"row_scope_id": "different-scope"})})
    assert package_hash(first) != package_hash(changed_rights)


def test_read_package_validates_serialized_hash():
    package = _package()
    raw = json.dumps(package.model_dump(mode="json"), ensure_ascii=False).encode("utf-8")
    assert read_package(raw) == package
    changed = raw.replace(b'"revision": 1,', b'"revision": 2,', 1)
    assert changed != raw
    with pytest.raises(PackageError):
        read_package(changed)


def test_decimal_precision():
    value = "12345678901234567890.123456789"
    assert Scalar(type=_type("decimal"), lexical=value).lexical == value
    assert Scalar(type=_type("decimal"), lexical="0.01").lexical == "0.01"
    with pytest.raises(ValidationError):
        Scalar(type=_type("decimal"), lexical="-0")
    with pytest.raises(ValidationError):
        Scalar(type=_type("decimal"), lexical="1e3")


def test_reconcile_dispositions():
    assert Counts(source=10, accepted=7, superseded=1, rejected=1, excluded=1).source == 10
    with pytest.raises(ValidationError):
        Counts(source=10, accepted=8, superseded=1, rejected=1, excluded=1)


def test_text_span_exact():
    # Offsets use Python Unicode code points, so the astral symbol occupies one position.
    assert len("A😀B") == 3
    from autorag.engine.source_package import Span
    Span(id="span", locator=_locator(), heading_path=(), order=0, artifact_content_id="text", start=0,
         end=3, text="A😀B", method="native", limitations=(),
         rights=Rights(policy_id="policy", revision=HASH, resource_ids=(), row_scope_id="scope",
                       allowed_roles=(), deny_roles=(), admin_only=False))
    with pytest.raises(ValidationError):
        Span(id="span", locator=_locator(), heading_path=(), order=0, artifact_content_id="text", start=0,
             end=4, text="A😀B", method="native", limitations=(),
             rights=Rights(policy_id="policy", revision=HASH, resource_ids=(), row_scope_id="scope",
                           allowed_roles=(), deny_roles=(), admin_only=False))


def test_version_and_size_fail_closed():
    with pytest.raises(ValidationError):
        Envelope.model_validate(_package().model_dump(mode="python") | {"format": {"major": 1, "minor": 1}})
    with pytest.raises(PackageError):
        split_package(_package(), {"max_columns": 0})


def test_changed_code_meaning_changes_mapping_value():
    left = CodePair(source=Scalar(type=_type("text"), lexical="C"), target=Scalar(type=_type("int"), lexical="1"), meaning="closed")
    right = left.model_copy(update={"meaning": "cancelled"})
    assert canonical_json(left.model_dump(mode="json")) != canonical_json(right.model_dump(mode="json"))


def test_changed_code_meaning_invalidates_group_hash():
    package = _package()
    pair = CodePair(source=Scalar(type=_type("text"), lexical="C"), target=Scalar(type=_type("int"), lexical="1"), meaning="closed")
    mapping = Mapping(id="mapping", table_id="table", source_column_id="table-col-0", canonical_column_id="canonical",
                      effective_from=None, effective_to=None, cast="exact", scale="1", offset="0", codes=(pair,),
                      unknown_code="block", decision=_decision())
    member = Member(table_id="table", source_id="source", schema_hash=HASH, content_hash=HASH, period_start=None,
                    period_end=None, period_meaning=None, state="excluded", decision=_approved_decision())
    column = CanonicalColumn(id="canonical", name="Calls", type=_type(), meaning=None, unit=None, aliases=(), decision=_decision())
    group = GroupCard(format=Version(major=1, minor=0), id="group", revision=1, name="Group", members=(member,),
                      columns=(column,), mappings=(mapping,),
                      presence=(Presence(table_id="table", canonical_column_id="canonical", source_column_id="table-col-0", state="present", decision_id=None),),
                      grain=Grain(state="unknown", description=None, row_kind="unknown", identity_columns=(), period_column_id=None, decision=_decision()),
                      identity=IdentityRule(canonical_key_ids=(), namespace="table", decision=_decision()),
                      correction=CorrectionRule(mode="none", order_column_ids=(), table_priority=(), direction="ascending", ties="block", decision=_decision()),
                      links=(), rights=package.rights, dependencies=(), decision=_decision(), content_hash=HASH)
    body = group.model_dump(mode="json")
    body["content_hash"] = ""
    group = group.model_copy(update={"content_hash": sha256_hex(canonical_json(body))})
    validate_group(group, (package,))
    changed_mapping = mapping.model_copy(update={"codes": (pair.model_copy(update={"meaning": "cancelled"}),)})
    changed = group.model_copy(update={"mappings": (changed_mapping,)})
    with pytest.raises(PackageError, match="group_hash_mismatch"):
        validate_group(changed, (package,))


def test_overlapping_mappings_refused():
    mapping = Mapping(id="map-1", table_id="table", source_column_id="col-0", canonical_column_id="canonical",
                      effective_from=None, effective_to=None, cast="identity", scale="1", offset="0", codes=(),
                      unknown_code="block", decision=_decision())
    member = Member(table_id="table", source_id="source", schema_hash=HASH, content_hash=HASH, period_start=None,
                    period_end=None, period_meaning=None, state="excluded", decision=_approved_decision())
    canonical = CanonicalColumn(id="canonical", name="Calls", type=_type(), meaning=None, unit=None, aliases=(), decision=_decision())
    with pytest.raises(ValidationError):
        GroupCard(format=Version(major=1, minor=0), id="group", revision=1, name="Group", members=(member,),
                  columns=(canonical,), mappings=(mapping, mapping.model_copy(update={"id": "map-2"})), presence=(
                      Presence(table_id="table", canonical_column_id="canonical", source_column_id="col-0", state="present", decision_id=None),),
                  grain=Grain(state="unknown", description=None, row_kind="unknown", identity_columns=(), period_column_id=None, decision=_decision()),
                  identity=IdentityRule(canonical_key_ids=(), namespace="table", decision=_decision()),
                  correction=CorrectionRule(mode="none", order_column_ids=(), table_priority=(), direction="ascending", ties="block", decision=_decision()),
                  links=(), rights=_package().rights, dependencies=(), decision=_decision(), content_hash=HASH)


def test_approved_grain_without_evidence_refused():
    approved = Decision(id="decision", state="approved", actor_id="actor", decided_at=dt.datetime(2026, 1, 1, tzinfo=UTC),
                        answer_verbatim="confirmed", proposal_hash=HASH,
                        dependencies=(Dependency(kind="source", id="source", revision=HASH),), evidence=())
    with pytest.raises(ValidationError):
        Grain(state="approved", description="daily", row_kind="event", identity_columns=("col-0",),
              period_column_id=None, decision=approved)


def test_naive_time_refused_where_utc_is_required():
    with pytest.raises(ValidationError):
        DataTime(read_started=dt.datetime(2026, 1, 1), read_finished=dt.datetime(2026, 1, 1), source_modified=None,
                 snapshot_at=None, basis="unestablished", consistency_token=None, source_timezone=None)


def test_nan_refused():
    with pytest.raises(ValidationError):
        Scalar(type=_type("float64"), lexical=struct.pack(">d", math.nan).hex())


def test_canonical_json_never_receives_implicitly_stringified_type():
    with pytest.raises(PackageError):
        _primitive({"unsupported": object()})
    assert json.loads(canonical_json({"supported": 1})) == {"supported": 1}


def test_copy_rows_references_and_dispositions_reconcile():
    now = dt.datetime(2026, 1, 1, tzinfo=UTC)
    package = _package()
    source = _resource("source", "source", "Source")
    table = CopyTable(table_id="table", schema_hash=HASH, source_column_ids=("table-col-0",), canonical_column_ids=(),
                      group_id=None, map_hash=None, counts=Counts(source=1, accepted=1, superseded=0, rejected=0, excluded=0),
                      rows_hash=HASH, coverage=package.coverage, rights=package.rights, data_time_id="time")
    timed = TimedSource(id="time", source_id="source", time=package.data_time, frozen_at=None)
    manifest = CopyManifest(format=Version(major=1, minor=0), id="manifest", capture_id="capture", created_at=now,
                            resources=(source, package.payload.table, package.payload.columns[0].resource), tables=(table,),
                            times=(timed,), artifacts=(), package_hashes=(package.package_hash,), group_hashes=(),
                            dependencies=(), selected_scope=(), excluded_scope=(), coverage=package.coverage, content_hash=HASH)
    row = CopyRow(id="row", provenance=RowProvenance(source_id="source", table_id="table", capture_id="capture",
                  ordinal=1, locator=_locator(), data_time_id="time", rights_scope_id="scope"), cells=(),
                  disposition="accepted", reason=None, decision_id=None, superseded_by=None)
    validate_copy_rows(manifest, (row,))
    invalid = row.model_copy(update={"provenance": row.provenance.model_copy(update={"data_time_id": "missing"})})
    with pytest.raises(PackageError, match="unresolved_row_reference"):
        validate_copy_rows(manifest, (invalid,))
