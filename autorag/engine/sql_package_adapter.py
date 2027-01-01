"""Adapt one discovery Snapshot into permission-safe table packages."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping

from autorag.engine import generated_measures as gm
from autorag.engine.discovery import Snapshot, TableInfo
from autorag.engine.person_evidence import PERSON_TABLE
from autorag.engine.canonical_copy import CopyTable, Counts
from autorag.engine.config import ConfigService
from autorag.engine.copy_writer import CopyColumn
from autorag.engine.knowledge_model import canonical_json, sha256_hex
from autorag.engine.sensitive import UNJUDGED_REASONS, build_policy, column_key
from autorag.engine.source_package import (
    Column, Coverage, CoverageUnit, DataTime, Decision, Envelope, Grain, Key, Link, Locator, PackageError, Part, Profile,
    Resource, Rights, Scalar, TablePayload, TypeSpec, Version, assembly_inventory_hash, package_hash,
)
from autorag.engine.source_registry import SourceRegistry


@dataclass(frozen=True)
class CatalogColumn:
    precision: int | None
    scale: int | None
    declared_length: int | None
    collation: str | None
    native_key: str | None = None
    native_type_name: str | None = None


PERSON_MARK = "about a person"  # the start of the reason of a column closed by what the Build judged about persons

def _kind(name: str) -> str:
    value = name.casefold()
    if any(word in value for word in ("binary", "image", "rowversion", "timestamp")):
        return "binary"
    if any(word in value for word in ("char", "text", "xml", "json")):
        return "text"
    if any(word in value for word in ("decimal", "numeric", "money")):
        return "decimal"
    if any(word in value for word in ("float", "real")):
        return "float64"
    if any(word in value for word in ("bigint", "int", "smallint", "tinyint")):
        return "int"
    if "bit" in value:
        return "bool"
    if value == "time" or value.startswith("time("):
        return "time"
    if "date" in value and "time" not in value:
        return "date"
    if "time" in value:
        return "datetime"
    return "text"


def _scalar(kind: str, value: Any, spec: TypeSpec) -> Scalar | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        value = str(value).upper()
    try:
        if kind == "bool":
            if type(value) is bool:
                boolean = value
            elif type(value) is int and value in (0, 1):
                boolean = bool(value)
            else:
                raise ValueError("invalid_boolean")
            lexical = "true" if boolean else "false"
        elif kind == "int":
            if type(value) is not int:
                raise ValueError("invalid_integer")
            lexical = str(value)
        elif kind == "decimal":
            decimal_text = format(Decimal(str(value)), "f")
            lexical = decimal_text.rstrip("0").rstrip(".") if "." in decimal_text else decimal_text
            if lexical in ("", "-0"):
                lexical = "0"
        elif kind == "float64":
            import struct
            lexical = struct.pack(">d", float(value)).hex()
        elif kind == "binary":
            import base64
            lexical = base64.b64encode(bytes(value)).decode("ascii")
        elif isinstance(value, (dt.datetime, dt.date, dt.time)):
            lexical = value.isoformat()
        else:
            if type(value) is not str:
                raise ValueError("invalid_text")
            lexical = value
        return Scalar(type=spec, lexical=lexical)
    except Exception as exc:
        raise PackageError("profile_value_invalid") from exc


def _identity(registry: SourceRegistry, kind: str, path: tuple[str, ...], native_key: str | None = None) -> tuple[str, str]:
    found = registry.get_identity(kind, path, native_key=native_key)
    return found.id, found.incarnation


def _database_native_key(server: str, database: str, native_key: str | None) -> str | None:
    return f"{server}\x1f{database}\x1f{native_key}" if native_key is not None else None


def catalogue_from_connector(snapshot: Snapshot, connector: Any) -> dict[tuple[str, str, str], CatalogColumn]:
    """Type details and proven native identities of the discovered tables, from the connector's catalogue read."""
    catalogue: dict[tuple[str, str, str], CatalogColumn] = {}
    for table in snapshot.tables:
        metadata = connector.read_table_catalogue(schema=table.schema_name, table=table.name)
        if metadata.get("table_native_key"):
            catalogue[(table.schema_name, table.name, "")] = CatalogColumn(None, None, None, None,
                native_key=metadata["table_native_key"])
        for item in metadata.get("catalogue", ()):
            catalogue[(table.schema_name, table.name, str(item["column_name"]))] = CatalogColumn(
                precision=int(item["precision"]) if item.get("precision") is not None else None,
                scale=int(item["scale"]) if item.get("scale") is not None else None,
                declared_length=int(item["declared_length"]) if item.get("declared_length") is not None else None,
                collation=str(item["collation"]) if item.get("collation") is not None else None,
                native_key=str(item["native_key"]) if item.get("native_key") else None,
                native_type_name=str(item["native_type_name"]) if item.get("native_type_name") else None)
    return catalogue


def _coverage(units: tuple[CoverageUnit, ...], *, schema_complete: bool, reasons: tuple[str, ...]) -> Coverage:
    body = [{"resource_id": unit.resource_id, "state": unit.state, "selected": unit.selected,
             "reason": unit.reason, "locator": unit.locator.model_dump(mode="json")}
            for unit in sorted(units, key=lambda item: (item.resource_id, item.locator.column or 0))]
    return Coverage(inventory_complete=schema_complete, inventory_hash=sha256_hex(canonical_json(body)), units=units,
                    copy_complete=False, schema_complete=schema_complete, profiles_complete=False, reasons=reasons)


def package_snapshot(snapshot: Snapshot, *, registry: SourceRegistry, server_name: str, database_name: str,
                     rights: Rights, captured_at: dt.datetime,
                     catalogue: Mapping[tuple[str, str, str], CatalogColumn] | None = None,
                     connector: Any | None = None,
                     opened_columns: frozenset[tuple[str, str, str]] = frozenset(),
                     selected_tables: tuple[tuple[str, str], ...] | None = None) -> tuple[Envelope, ...]:
    """Build packages only from selected tables in a discovery snapshot and catalog facts supplied by the SQL reader.

    `opened_columns` (schema, table, column) are the columns the administrator opened knowingly; nothing else opens one."""
    if captured_at.tzinfo is None or captured_at.utcoffset() != dt.timedelta(0):
        raise ValueError("time_not_utc")
    if catalogue is None and connector is not None:
        catalogue = catalogue_from_connector(snapshot, connector)
    catalogue = catalogue or {}
    server_path = (server_name,)
    database_path = (*server_path, database_name)
    source_id, _source_incarnation = _identity(registry, "source", database_path)
    server_id, server_incarnation = _identity(registry, "server", server_path)
    database_id, database_incarnation = _identity(registry, "database", database_path)
    packages: list[Envelope] = []
    opened_names = registry.opened_names()  # opened on the page "Columns kept private", by name, before this copy
    closed_names = registry.closed_names()  # and the ones closed there
    selected = set(selected_tables) if selected_tables is not None else {(table.schema_name, table.name) for table in snapshot.tables}
    for table in snapshot.tables:
        if (table.schema_name, table.name) not in selected:
            continue
        table_path = (*database_path, table.schema_name, table.name)
        table_catalog = catalogue.get((table.schema_name, table.name, ""))
        table_id, table_incarnation = _identity(registry, "table", table_path,
            _database_native_key(server_name, database_name, table_catalog.native_key if table_catalog else None))
        schema_path = (*database_path, table.schema_name)
        schema_id, schema_incarnation = _identity(registry, "schema", schema_path)
        table_native_key = _database_native_key(server_name, database_name, table_catalog.native_key if table_catalog else None)
        locator = Locator(uri=f"sqlserver:{server_id}/{database_id}", page=None, sheet=None,
                          region=None, row=None, column=None, start=None, end=None, selector=None)
        table_resource = Resource(id=table_id, parent_id=schema_id, source_id=source_id, kind="table",
                                  name=table.name, native_key=table_native_key,
                                  incarnation=table_incarnation, locator=locator)
        units: list[CoverageUnit] = [CoverageUnit(resource_id=table_id, locator=locator, selected=True,
            state="complete", reason=None, exclusion_decision_id=None)]
        relevant_spots = tuple(spot for spot in snapshot.blind_spots
                               if (spot.schema_name in (None, table.schema_name)) and (spot.table in (None, table.name)))
        reasons = tuple(sorted({spot.reason_id for spot in relevant_spots}))
        table_spots = tuple(spot for spot in relevant_spots if spot.column is None)
        units[0] = units[0].model_copy(update={
            "state": "unreadable" if table_spots else "complete",
            "reason": table_spots[0].reason_id if table_spots else None,
        })
        columns: list[Column] = []
        profiles: list[Profile] = []
        for info in table.columns:
            meta = catalogue.get((table.schema_name, table.name, info.name))
            native_name = (meta.native_type_name if meta and meta.native_type_name else None) or info.declared_type_name or info.type_name
            declared_kind = _kind(native_name)
            looks_like_text_date = declared_kind == "text" and info.type_name.casefold() in ("date", "datetime")
            inferred_nontext = declared_kind == "text" and _kind(info.type_name) != "text"
            kind = declared_kind
            comment = info.comment
            if looks_like_text_date or inferred_nontext:
                comment = "value pattern differs from declared text type; source type remains text"
            state = info.sensitive_reason or "sensitive column"
            if info.sensitive_from:
                state = f"{state}: same column name as {info.sensitive_from}"
            judged = bool(info.sensitive) and bool(info.sensitive_from or info.sensitive_reason not in UNJUDGED_REASONS)
            # what the Build judged about persons closes the column, as a sensitive one. Not the guess "a column of a table of
            # persons" alone: on a list of a few lines it closed the date of the lines, and by the same name in every month
            person = info.person if info.person != PERSON_TABLE else ""
            if person and not judged:
                state = f"{PERSON_MARK}: {person}"
            closed = info.sensitive or bool(person)
            if column_key(info.name) in closed_names:
                privacy, comment = "private", "closed by the administrator"
            elif (table.schema_name, table.name, info.name) in opened_columns or \
                    closed and column_key(info.name) in opened_names:
                privacy, comment = "public", f"opened by the administrator (was: {state if closed else 'not judged'})"
            elif judged or person:
                privacy, comment = "private", state
            elif info.checked and not info.unreadable and not info.sensitive:
                privacy = "public"
            elif info.few_only:  # too few values to judge closes nothing; it stands in the admin's list with this note
                privacy, comment = "public", "please confirm: privacy could not be judged (too_few_values)"
            else:
                privacy = "unclassified"
                comment = f"please confirm: privacy could not be judged ({info.sensitive_reason or 'not checked'})"
            cpath = (*table_path, info.name)
            native_key = _database_native_key(server_name, database_name, meta.native_key if meta else None)
            column_id, incarnation = _identity(registry, "column", cpath, native_key)
            col_locator = Locator(uri=locator.uri, page=None, sheet=None, region=None, row=None,
                                  column=info.ordinal, start=None, end=None, selector=None)
            resource = Resource(id=column_id, parent_id=table_id, source_id=source_id, kind="column", name=info.name,
                                native_key=native_key, incarnation=incarnation, locator=col_locator)
            # SQL Server says precision 0 for a type that has none (text, for example)
            precision = meta.precision if meta and meta.precision else None
            spec = TypeSpec(kind=kind, native_name=native_name,
                precision=precision, scale=meta.scale if precision is not None else None,
                max_length=(meta.declared_length if meta and meta.declared_length is not None and meta.declared_length >= 0 else None),
                timezone=("offset" if native_name.casefold() == "datetimeoffset" else
                          "source_local_unspecified" if kind == "datetime" else None),
                collation=meta.collation if meta else None)
            columns.append(Column(resource=resource, ordinal=info.ordinal, type=spec, nullable=info.nullable,
                                  privacy=privacy, metadata_visible=True, comment=comment))
            column_spots = tuple(spot for spot in relevant_spots if spot.column == info.name)
            units.append(CoverageUnit(resource_id=column_id, locator=col_locator, selected=True,
                state="unreadable" if info.unreadable or meta is None or column_spots else "complete",
                reason=(column_spots[0].reason_id if column_spots else "catalog_metadata_unavailable" if meta is None
                        else info.sensitive_reason if info.sensitive else None),
                exclusion_decision_id=None))
            if privacy != "public":
                profiles.append(_no_profile(column_id, rights.revision))
                continue
            try:
                examples = tuple(scalar for sample in table.samples
                                 if (scalar := _scalar(kind, sample.get(info.name), spec)) is not None)
                profiles.append(Profile(column_id=column_id, scope_hash=rights.revision, method="sample",
                    examined_rows=len(table.samples), population_rows=None, truncated=True,
                    null_count=None, distinct_count=info.distinct_count, minimum=_scalar(kind, info.min_value, spec),
                    maximum=_scalar(kind, info.max_value, spec), examples=examples,
                    limitations=("discovery_profile_sample", "population_count_not_verified")))
            except PackageError:  # one odd value never stops the package; the column says it has no profile
                profiles.append(_no_profile(column_id, rights.revision, "profile_value_invalid"))
        schema_complete = not relevant_spots and all(catalogue.get((table.schema_name, table.name, col.name)) is not None for col in table.columns)
        coverage_reasons = reasons + (("catalog_metadata_unavailable",) if not schema_complete and not relevant_spots else ())
        coverage_reasons += ("catalog_partition_estimate_not_source_count",)
        coverage = _coverage(tuple(units), schema_complete=schema_complete, reasons=tuple(dict.fromkeys(coverage_reasons)))
        now = captured_at
        data_time = DataTime(read_started=now, read_finished=now, source_modified=None, snapshot_at=None,
                             basis="unestablished", consistency_token=None, source_timezone=None)
        column_ids = {column.resource.name: column.resource.id for column in columns}
        keys: list[Key] = []
        for key_index, names in enumerate((table.primary_key, *table.unique_keys)):
            resolved = tuple(column_ids[name] for name in names if name in column_ids)
            if resolved and len(resolved) == len(names):
                keys.append(Key(id=registry.get_id("key", (*table_path, str(key_index))), columns=resolved,
                                kind="primary" if key_index == 0 and bool(table.primary_key) else "unique",
                                origin="declared", validated=True, evidence=()))
        links: list[Link] = []
        related_ids: set[str] = set()
        for fk in snapshot.foreign_keys:
            if (fk.schema_name, fk.table) != (table.schema_name, table.name):
                continue
            left = tuple(column_ids[name] for name in fk.columns if name in column_ids)
            target_path = (*database_path, fk.ref_schema, fk.ref_table)
            target_catalog = catalogue.get((fk.ref_schema, fk.ref_table, ""))
            target_id, _target_incarnation = _identity(registry, "table", target_path,
                _database_native_key(server_name, database_name, target_catalog.native_key if target_catalog else None))
            right_ids: list[str] = []
            for name in fk.ref_columns:
                target_column = catalogue.get((fk.ref_schema, fk.ref_table, name))
                target_native = _database_native_key(server_name, database_name, target_column.native_key if target_column else None)
                right_ids.append(registry.get_id("column", (*target_path, name), native_key=target_native))
            right = tuple(right_ids)
            if len(left) != len(fk.columns) or len(right) != len(fk.ref_columns):
                continue
            related_ids.add(target_id)
            related_ids.update(right)
            links.append(Link(id=registry.get_id("link", (*table_path, fk.table, fk.ref_table, str(len(links)))),
                left_columns=left, right_columns=right, kind="foreign_key", matched_rows=None, examined_rows=None,
                decision=Decision(id=registry.get_id("decision", (*table_path, "fk", str(len(links)))), state="unknown",
                    actor_id=None, decided_at=None, answer_verbatim=None, proposal_hash=sha256_hex(canonical_json(fk.model_dump(mode="json"))),
                    evidence=(), dependencies=())))
        scoped_resources = {source_id, server_id, database_id, schema_id, table_id, *(col.resource.id for col in columns), *related_ids}
        scoped_rights = rights.model_copy(update={"resource_ids": tuple(sorted(set(rights.resource_ids) | scoped_resources))})
        schema_hash = sha256_hex(canonical_json({"table": table_resource.model_dump(mode="json"),
            "columns": [column.model_dump(mode="json") for column in columns],
            "keys": [key.model_dump(mode="json") for key in keys],
            "links": [link.model_dump(mode="json") for link in links]}))
        payload = TablePayload(table=table_resource, columns=tuple(columns), profiles=tuple(profiles), keys=tuple(keys), links=tuple(links),
            grain=Grain(state="unknown", description=None, row_kind="unknown", identity_columns=(), period_column_id=None,
                        decision=Decision(id=registry.get_id("decision", (*table_path, "grain")), state="unknown", actor_id=None,
                            decided_at=None, answer_verbatim=None, proposal_hash=sha256_hex(canonical_json(table.model_dump(mode="json"))), evidence=(), dependencies=())),
            presence=(), source_rows=None, copy_table_id=registry.get_id("copy-table", table_path), schema_hash=schema_hash,
            schema_name=table.schema_name)
        part = Part(assembly_id=registry.get_id("assembly", table_path), index=0, count=1,
                    inventory_hash=assembly_inventory_hash("TABLE", payload),
                    column_ids=tuple(column.resource.id for column in columns), span_ids=())
        fingerprint = sha256_hex(canonical_json(payload.model_dump(mode="json")))
        envelope = Envelope(format=Version(major=1, minor=0), package_id=registry.get_id("package", table_path), revision=1,
            payload_kind="TABLE", source_id=source_id, resource_id=table_id, original_locator=locator, data_time=data_time,
            rights=scoped_rights, content_fingerprint=fingerprint, extraction_name="discovery_snapshot", extraction_version="1",
            dependencies=(), coverage=coverage, part=part, retained=(), related_resource_ids=tuple(sorted(related_ids)), package_hash=fingerprint, payload=payload)
        packages.append(envelope.model_copy(update={"package_hash": package_hash(envelope)}))
    return apply_mapped_privacy(tuple(packages), _same_name(packages))


def _same_name(packages: list[Envelope]) -> tuple[tuple[str, ...], ...]:
    """Column ids by column name. A name that is private in one table is private in every table that is copied: a running
    total or a wide table that declares it as its key would else put the same values into the copy as they are. A name the
    administrator opened anywhere is left to that choice."""
    found: dict[str, list[Column]] = {}
    for package in packages:
        for column in package.payload.columns:
            found.setdefault(column_key(column.resource.name), []).append(column)
    return tuple(tuple(column.resource.id for column in columns) for columns in found.values()
                 if not any(str(column.comment or "").startswith("opened by the administrator") for column in columns)
                 and not _only_about_a_person(columns))


def _only_about_a_person(columns: list[Column]) -> bool:
    """A column of one word ("name") closed only for what it holds in its own table says nothing about the column of the
    same word elsewhere: the name of a product is not the name of a person."""
    private = [column for column in columns if column.privacy == "private"]
    return bool(private) and len(gm.words_of(private[0].resource.name)) == 1 and all(
        str(column.comment or "").startswith(PERSON_MARK) for column in private)


def apply_mapped_privacy(packages: tuple[Envelope, ...], same_meaning: tuple[tuple[str, ...], ...]) -> tuple[Envelope, ...]:
    """Columns mapped to one meaning (column ids, one tuple per meaning) all take the strictest state: one private
    member makes every member private, and its profile goes. The reason names the column it came from."""
    columns = {column.resource.id: (package, column) for package in packages for column in package.payload.columns}
    closed: dict[str, str] = {}
    for group in same_meaning:
        source = next((key for key in group if key in columns and columns[key][1].privacy == "private"), None)
        if source is None:
            continue
        package, column = columns[source]
        named = f"same meaning as {package.payload.table.name}.{column.resource.name}"
        closed.update({key: named for key in group if key in columns and columns[key][1].privacy != "private"})
    result: list[Envelope] = []
    for package in packages:
        payload = package.payload
        if not any(column.resource.id in closed for column in payload.columns):
            result.append(package)
            continue
        payload = payload.model_copy(update={
            "columns": tuple(column.model_copy(update={"privacy": "private", "comment": closed[column.resource.id]})
                             if column.resource.id in closed else column for column in payload.columns),
            "profiles": tuple(_no_profile(profile.column_id, profile.scope_hash)
                              if profile.column_id in closed else profile for profile in payload.profiles)})
        envelope = package.model_copy(update={"payload": payload, "content_fingerprint":
                                              sha256_hex(canonical_json(payload.model_dump(mode="json")))})
        result.append(envelope.model_copy(update={"package_hash": package_hash(envelope)}))
    return tuple(result)


def _no_profile(column_id: str, scope_hash: str, why: str = "privacy_or_classification_blocks_profile") -> Profile:
    return Profile(column_id=column_id, scope_hash=scope_hash, method="none", examined_rows=0, population_rows=None,
                   truncated=False, null_count=None, distinct_count=None, minimum=None, maximum=None, examples=(),
                   limitations=(why,))


def _countable(column: Column, config_service: ConfigService) -> bool:
    """May a private column be copied as one-way codes, to recognise repeats and count different ones? Not a secret (a
    password, a token) and not a picture or a file."""
    said = str(column.comment or "").split(":")[0]
    if column.type.kind == "binary" or said == "binary_value":
        return False
    if said in set(config_service.engine_setting("sensitive_floor", "secret_value_ids")):
        return False
    return not build_policy(config_service.load(), config_service).secret_name(column.resource.name)


def copy_columns(package: Envelope, *, unsupported_types: frozenset[str] = frozenset(),
                 config_service: ConfigService | None = None) -> tuple[CopyColumn, ...]:
    """Every column of the table for the writer: a private one goes in as one-way codes, what is not copied carries the
    reason."""
    result = []
    for column in package.payload.columns:
        native = column.type.native_name.casefold()
        reason, coded = "", False
        if native in unsupported_types:
            reason = f"type_not_supported: {native}"
        elif column.privacy != "public":
            coded = _countable(column, config_service or ConfigService())
            reason = "" if coded else f"{column.privacy}: {column.comment or ''}".rstrip(": ")
        result.append(CopyColumn(column.resource.id, column.resource.name, column.type.kind, precision=column.type.precision,
                                 scale=column.type.scale, private=column.privacy == "private", native=native,
                                 reason=reason, coded=coded))
    return tuple(result)


def copy_template(package: Envelope, columns: tuple[CopyColumn, ...], *, data_time_id: str) -> CopyTable:
    return CopyTable(table_id=package.payload.copy_table_id, schema_hash=package.payload.schema_hash,
        source_column_ids=tuple(column.id for column in columns if column.copied),
        canonical_column_ids=(), group_id=None, map_hash=None,
        counts=Counts(source=0, accepted=0, superseded=0, rejected=0, excluded=0), rows_hash=sha256_hex(b""),  # no row is copied yet
        coverage=package.coverage.model_copy(update={"copy_complete": False}), rights=package.rights,
        data_time_id=data_time_id)
