"""Approved web pages -> immutable source packages, typed rows for the copy, and the passages the chat may quote.

The only module that talks to the web reader. Every table and the text of a page have their own identity and their own
fingerprint, so a change elsewhere on the page rebuilds nothing. A page that can not be read keeps its last state with its
date; only a real "not found" says that it is gone."""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import urllib.parse
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol, Sequence

from autorag.engine.config import ConfigService
from autorag.engine.file_package_adapter import CODE, _examples, _personal
from autorag.engine.file_private import ColumnRule
from autorag.engine.knowledge_model import canonical_json, sha256_hex
from autorag.engine.source_package import (
    ArtifactRef, Column, Coverage, CoverageUnit, DataTime, Decision, Envelope, Grain, Locator, Part, Profile, Resource,
    Rights, Scalar, Span, TablePayload, TextPayload, TypeSpec, Version, assembly_inventory_hash, package_hash,
)
from autorag.engine.sensitive import SensitivePolicy
from autorag.engine.source_rows import Broken, ReadError, lexical, type_spec
from autorag.engine.web_source import WebPage, WebReader, WebRules, normal_url

SECTION = "web_read"
SOURCE_NOTE = "source:"  # before the name of a connected file: its passages need the right of the layer
HIDDEN = "..."  # stands for a key or a person's data inside an address
_TOTALS = "possible_total_rows_need_confirmation"
SAME_HEADINGS = "tables_with_the_same_heading_and_titles"  # taken, and the admin is asked to look
_LONG_KEY = re.compile(r"(?=[^/]*\d)(?=[^/]*[A-Za-z])[A-Za-z0-9_\-.~+=]{24,}")


class WebAdapterError(ValueError):
    """Data-free refusal at the web package boundary."""


class IdentityRegistry(Protocol):
    def get_id(self, kind: str, path: tuple[str, ...]) -> str: ...


@dataclass(frozen=True)
class WebPackageContext:
    rights: Rights
    policy: SensitivePolicy
    row_sink: object | None = None
    preview_rows: int = 0  # values of each column shown to the AI, masked, as for a file
    svc: Any = None  # the settings; None: the app's own


@dataclass(frozen=True)
class TableState:
    envelope: Envelope
    fingerprint: str
    name: str
    columns: tuple[tuple[str, str, str, int | None, int | None], ...]  # (id, name, kind, precision, scale): counted ones
    rows: tuple[tuple[str | None, ...], ...]  # typed values of those columns, exact, as text
    written_ids: tuple[str, ...]
    written: tuple[tuple[str, ...], ...]  # the cells as written on the page; "" where marked
    marks: tuple[tuple[int, str, str], ...]  # (row, column id, why the cell is empty)
    row_places: tuple[int | None, ...]
    heading: tuple[str, ...] = ()  # the headings of the page the table stands under


@dataclass(frozen=True)
class PageState:
    address: str  # sha256 of the address the admin added
    key: str  # sha256 of this page's own address
    url: str  # as it may be shown: no key, no person's data
    state: str  # "read" | "not_read" | "missing": the last try
    reason: str
    read_at: str  # when the data kept here was read; "" never
    fingerprint: str = ""
    title: str = ""
    text: Envelope | None = None
    artifact: tuple[str, str] | None = None
    passages: tuple[tuple[str, str], ...] = ()  # (heading path, text) as packaged
    tables: tuple[TableState, ...] = ()
    notes: tuple[tuple[str, str], ...] = ()  # (what, why) not taken


@dataclass(frozen=True)
class WebPackageResult:
    pages: tuple[PageState, ...]
    coverage: Coverage
    changed_urls: tuple[str, ...] = ()
    unchanged_urls: tuple[str, ...] = ()
    questions: tuple[str, ...] = ()

    @property
    def packages(self) -> tuple[Envelope, ...]:
        return tuple(e for p in self.pages for e in (*((p.text,) if p.text else ()), *(t.envelope for t in p.tables)))

    @property
    def artifacts(self) -> tuple[tuple[str, str], ...]:
        return tuple(p.artifact for p in self.pages if p.artifact)

    @property
    def tables(self) -> tuple[TableState, ...]:
        return tuple(t for p in self.pages for t in p.tables)


def address_key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def shown_address(url: str, policy: SensitivePolicy) -> str:
    """The address as it may be stored and shown: a key or a person's data in it is replaced."""
    split = urllib.parse.urlsplit(url)
    host = (split.hostname or "") + (f":{split.netloc.rsplit(':', 1)[1]}" if re.search(r":\d+$", split.netloc) else "")

    def secret(name: str, value: str) -> bool:
        return bool(name and (policy.secret_name(name) or policy.name_match(name))) or policy.mask_text(value) != value \
            or bool(_LONG_KEY.fullmatch(value))

    path = "/".join(HIDDEN if piece and secret("", urllib.parse.unquote(piece)) else piece
                    for piece in split.path.split("/"))
    query = "&".join(f"{name}={HIDDEN if secret(name, value) else value}"
                     for name, value in urllib.parse.parse_qsl(split.query, keep_blank_values=True))
    return urllib.parse.urlunsplit((split.scheme, host, path, query, ""))


def address_refusal(url: str, policy: SensitivePolicy) -> str:
    """Why an address can not be added; "" when it can."""
    try:
        plain = normal_url(url.strip())
    except ReadError as exc:
        return exc.reason
    split = urllib.parse.urlsplit(plain)
    if shown_address(plain, policy).count(HIDDEN) or len(split.query) and any(
            policy.secret_name(name) for name, _value in urllib.parse.parse_qsl(split.query, keep_blank_values=True)):
        return "address_holds_a_key_or_personal_data"
    return ""


def reader_for(svc: Any, addresses: Sequence[str], egress: Any = None) -> WebReader:
    """The one reader, from the settings. An address the admin added is approved, also inside the company network."""
    def setting(key: str) -> Any:
        return svc.engine_setting(SECTION, key)

    hosts = tuple(urllib.parse.urlsplit(a).hostname or "" for a in addresses)
    rules = WebRules(approved=tuple(addresses), enabled=bool(setting("enabled")), private_hosts=hosts,
                     local_only=not setting("allow_internet"), max_bytes=int(setting("max_page_bytes")),
                     timeout_sec=float(setting("timeout_seconds")), max_pages=int(setting("max_pages")),
                     respect_robots=bool(setting("respect_robots")),
                     host_pause_sec=float(setting("host_pause_seconds")))
    return WebReader(rules, guard=getattr(egress, "socket_guard", egress))  # the guard of the sockets itself


def check_address(reader: WebReader, url: str) -> tuple[str, int, int]:
    """The admin's Test: ("" or the plain reason, tables, text pieces) of the first page. Nothing is kept."""
    try:
        page = reader.read(url).pages[0]
    except ReadError as exc:
        return exc.reason, 0, 0
    return ("" if page.state == "read" else page.reason), len(page.tables), page.text_piece_count


def _id(registry: IdentityRegistry, kind: str, *path: str) -> str:
    try:
        value = registry.get_id(kind, tuple(path))
    except Exception as exc:
        raise WebAdapterError("identity_registry_refused") from exc
    if not isinstance(value, str) or not value:
        raise WebAdapterError("identity_registry_invalid")
    return value


def _coverage(units: Sequence[CoverageUnit], complete: bool | None = None) -> Coverage:
    units = tuple(units)
    complete = all(u.state == "complete" for u in units) if complete is None else complete
    body = [{"resource_id": u.resource_id, "selected": u.selected, "state": u.state, "reason": u.reason,
             "locator": u.locator.model_dump(mode="json")} for u in units]
    return Coverage(inventory_complete=complete, inventory_hash=sha256_hex(canonical_json(body)), units=units,
                    copy_complete=False, schema_complete=complete, profiles_complete=False, reasons=())


def _locator(url: str, **more: Any) -> Locator:
    values = dict(uri=url, page=None, sheet=None, region=None, row=None, column=None, start=None, end=None,
                  selector=None)
    values.update(more)
    return Locator(**values)


def _unit(resource_id: str, locator: Locator, state: str = "complete", reason: str | None = None) -> CoverageUnit:
    return CoverageUnit(resource_id=resource_id, locator=locator, selected=True, state=state, reason=reason,
                        exclusion_decision_id=None)


def _rights(context: WebPackageContext, *ids: str) -> Rights:
    return context.rights.model_copy(update={"resource_ids": tuple(sorted(set(context.rights.resource_ids) | set(ids)))})


def _envelope(*, kind: str, package_id: str, source_id: str, resource: Resource, rights: Rights, read_at: dt.datetime,
              fingerprint: str, coverage: Coverage, part: Part, payload: Any,
              retained: tuple[ArtifactRef, ...] = ()) -> Envelope:
    made = Envelope(format=Version(major=1, minor=0), package_id=package_id, revision=1, payload_kind=kind,
                    source_id=source_id, resource_id=resource.id, original_locator=resource.locator,
                    data_time=DataTime(read_started=read_at, read_finished=read_at, source_modified=None,
                                       snapshot_at=None, basis="unestablished", consistency_token=None,
                                       source_timezone=None),
                    rights=rights, content_fingerprint=fingerprint, extraction_name="web_package_adapter",
                    extraction_version="1", dependencies=(), coverage=coverage, part=part, retained=retained,
                    related_resource_ids=(), package_hash=fingerprint, payload=payload)
    return made.model_copy(update={"package_hash": package_hash(made)})


def _text(page: WebPage, key: str, url: str, title: str, passages: tuple[tuple[tuple[str, ...], str], ...],
          fingerprint: str, registry: IdentityRegistry, context: WebPackageContext,
          masked: bool) -> tuple[Envelope, tuple[str, str]]:
    source_id = _id(registry, "source", key)
    path = (key, "document")
    document_id = _id(registry, "document", *path)
    document = Resource(id=document_id, parent_id=source_id, source_id=source_id, kind="document", name=title or url,
                        native_key=None, incarnation=_id(registry, "incarnation", *path), locator=_locator(url))
    text = "\n\n".join(piece for _heading, piece in passages)
    content_id = _id(registry, "content", *path, fingerprint)
    artifact = ArtifactRef(content_id=content_id, path=f"{content_id}.txt", sha256=sha256_hex(text),
                           bytes=len(text.encode("utf-8")), media_type="text/plain;charset=utf-8")
    limitations = ("foreign_source_text", "sensitive_text_masked") if masked else ("foreign_source_text",)
    rights = _rights(context, source_id, document_id)
    spans, cursor = [], 0
    for order, (heading, piece) in enumerate(passages):
        end = cursor + len(piece)
        spans.append(Span(id=_id(registry, "span", *path, fingerprint, str(order)),
                          locator=_locator(url, start=cursor, end=end), heading_path=heading, order=order,
                          artifact_content_id=content_id, start=cursor, end=end, text=piece, method="native",
                          limitations=limitations, rights=rights))
        cursor = end + 2
    payload = TextPayload(document=document, title=title, spans=tuple(spans), linked_table_ids=(),
                          extraction_limitations=limitations)
    part = Part(assembly_id=_id(registry, "assembly", *path, fingerprint), index=0, count=1,
                inventory_hash=assembly_inventory_hash("TEXT", payload), column_ids=(),
                span_ids=tuple(s.id for s in spans))
    envelope = _envelope(kind="TEXT", package_id=_id(registry, "package", "TEXT", key, fingerprint),
                         source_id=source_id, resource=document, rights=rights, read_at=page.read_at,
                         fingerprint=fingerprint, coverage=_coverage((_unit(document_id, document.locator),)),
                         part=part, payload=payload, retained=(artifact,))
    return envelope, (content_id, text)


def _table(page: WebPage, table: Any, written: Sequence[Sequence[Any]], name: str, identity: str, key: str, url: str,
           fingerprint: str, registry: IdentityRegistry, context: WebPackageContext
           ) -> tuple[TableState | None, list[tuple[str, str]]]:
    """(the table, what of it was not taken and why). A private column and a column with a merged or damaged cell are not
    counted; the latter keeps its cells as written, empty and marked."""
    policy = context.policy
    source_id = _id(registry, "source", key)
    path = (key, "table", identity)
    table_id = _id(registry, "table", *path)
    locator = _locator(url, region=table.region, selector=name)
    resource = Resource(id=table_id, parent_id=source_id, source_id=source_id, kind="table", name=name,
                        native_key=None, incarnation=_id(registry, "incarnation", *path), locator=locator)
    typed = tuple(table._typed())
    notes: list[tuple[str, str]] = []
    columns: list[Column] = []
    counted: list[int] = []
    shown: list[tuple[int, str]] = []  # (position in the table, column id) of the columns that may be shown
    rule = ColumnRule(context.svc or ConfigService(), policy)
    closed, _heading = rule.columns([[item.name for item in table.columns]]
                                    + [["" if isinstance(cell, Broken) else str(cell) for cell in row] for row in written], name)
    for index, item in enumerate(table.columns):
        sensitive = bool(policy.name_match(item.name)) or policy.mask_text(item.name) != item.name
        if sensitive or index in closed or _personal(table, index, item.kind, item.scale, policy):
            notes.append((f"column {index + 1}" if sensitive else item.name, "personal_column_not_taken"))
            continue
        column_path = (*path, str(item.position))
        column_id = _id(registry, "column", *column_path)
        shown.append((index, column_id))
        if any(isinstance(row[index], Broken) for row in written):
            notes.append((item.name, "column_with_merged_or_damaged_cells_not_counted"))
            continue
        # where two readings fit, the app does not choose: the column stays as written and has no figures
        kind = item
        if item.question is not None:
            notes.append((item.name, item.question.reason))
            kind = replace(item, kind="text", precision=None, scale=None)
        column = Resource(id=column_id, parent_id=table_id, source_id=source_id, kind="column",
                          name=item.name, native_key=str(item.position),
                          incarnation=_id(registry, "incarnation", *column_path),
                          locator=_locator(url, region=table.region, column=item.position, selector=name))
        columns.append(Column(resource=column, ordinal=len(columns) + 1, type=type_spec(kind), nullable=True,
                              privacy="public", metadata_visible=True, comment=None))
        counted.append(index)
    if not columns:
        notes.append((name, "table_has_no_column_that_can_be_taken"))
        return None, notes
    proposal = {"name": name, "header": [c.resource.name for c in columns]}
    rows = tuple(tuple(lexical(row.cells[i].value) if row.cells[i].state == "value" else None for i in counted)
                 for row in typed)
    profiles = tuple(
        Profile(column_id=c.resource.id, scope_hash=context.rights.revision,
                method="sample" if context.preview_rows else "none",
                examined_rows=len(rows) if context.preview_rows else 0, population_rows=None, truncated=False,
                null_count=None, distinct_count=None, minimum=None, maximum=None,
                examples=tuple(Scalar(type=c.type, lexical=value)
                               for value in _examples(rows, place, context.preview_rows)
                               if policy.mask_text(value) == value) if context.preview_rows else (),
                limitations=("profile_not_produced_by_reader",))
        for place, c in enumerate(columns))
    payload = TablePayload(
        table=resource, columns=tuple(columns), profiles=profiles,
        keys=(), links=(),
        grain=Grain(state="unknown", description=None, row_kind="unknown", identity_columns=(), period_column_id=None,
                    decision=Decision(id=_id(registry, "decision", *path), state="unknown", actor_id=None,
                                      decided_at=None, answer_verbatim=None,
                                      proposal_hash=sha256_hex(canonical_json(proposal)), evidence=(),
                                      dependencies=())),
        presence=(), source_rows=None, copy_table_id=_id(registry, "copy-table", *path),
        schema_hash=sha256_hex(canonical_json({"table": resource.model_dump(mode="json"),
                                               "columns": [c.model_dump(mode="json") for c in columns]})))
    part = Part(assembly_id=_id(registry, "assembly", *path, fingerprint), index=0, count=1,
                inventory_hash=assembly_inventory_hash("TABLE", payload),
                column_ids=tuple(c.resource.id for c in columns), span_ids=())
    envelope = _envelope(kind="TABLE", package_id=_id(registry, "package", "TABLE", key, identity, fingerprint),
                         source_id=source_id, resource=resource,
                         rights=_rights(context, source_id, table_id, *(c.resource.id for c in columns)),
                         read_at=page.read_at, fingerprint=fingerprint,
                         coverage=_coverage((_unit(table_id, locator),)), part=part, payload=payload)
    cells = tuple(tuple("" if isinstance(row[i], Broken) else str(row[i]) for i, _id_ in shown) for row in written)
    marks = tuple((number, column_id, row[i].reason) for number, row in enumerate(written, 1)
                  for i, column_id in shown if isinstance(row[i], Broken))
    state = TableState(envelope, fingerprint, name,
                       tuple((c.resource.id, c.resource.name, c.type.kind, c.type.precision, c.type.scale)
                             for c in columns),
                       rows, tuple(column_id for _i, column_id in shown), cells, marks,
                       tuple(row.place.row for row in typed))
    return state, notes


def _page_state(page: WebPage, address: str, url: str, old: PageState | None, registry: IdentityRegistry,
                context: WebPackageContext, questions: list[str]) -> PageState:
    policy, key = context.policy, address_key(page.url)
    title = policy.mask_text(page.title)
    notes: list[tuple[str, str]] = []
    passages, masked = [], False
    rule = ColumnRule(context.svc or ConfigService(), policy)
    for index, block in enumerate(page.texts):
        # a page of plain text may hold a table: masked as before, and without its private cells
        safe = rule.close_masked(block.text, policy.mask_text(block.text), policy.mask_text, title)
        masked = masked or safe != block.text
        if safe.strip():
            heading = page.heading_paths[index] if index < len(page.heading_paths) else ()
            passages.append((tuple(policy.mask_text(h) for h in heading), safe))
    text_fingerprint = sha256_hex(canonical_json([title, [[list(h), t] for h, t in passages]]))
    text = artifact = None
    if passages:
        if old and old.text and old.text.content_fingerprint == text_fingerprint:
            text, artifact = old.text, old.artifact  # unchanged: the same package, nothing is built again
        else:
            text, artifact = _text(page, key, url, title, tuple(passages), text_fingerprint, registry, context, masked)

    described = []
    for number, table in enumerate(page.tables):
        heading, caption = page.table_context[number] if number < len(page.table_context) else ((), "")
        header = [column.name for column in table.columns]
        identity = sha256_hex(canonical_json([list(heading), caption, header]))
        name = policy.mask_text(caption or (heading[-1] if heading else "") or title or "table")
        written = page.table_raw[number]
        content = sha256_hex(canonical_json(
            [list(heading), caption, header, [[c.kind, c.scale] for c in table.columns],
             [[{"mark": c.reason} if isinstance(c, Broken) else str(c) for c in row] for row in written]]))
        described.append((table, written, name, identity, content))
    repeated = {identity for _t, _w, _n, identity, _c in described
                if sum(1 for item in described if item[3] == identity) > 1}
    before = {t.envelope.resource_id: t for t in old.tables} if old else {}
    tables: list[TableState] = []
    names: dict[str, int] = {}
    for number, (table, written, name, identity, content) in enumerate(described):
        names[name] = names.get(name, 0) + 1
        if names[name] > 1:
            name = f"{name} ({names[name]})"
        if identity in repeated:  # heading, header and caption do not tell them apart: the admin is asked
            questions.append(f"table_identity_not_unique:{url}:{name}")
            notes.append((name, SAME_HEADINGS))
            identity = sha256_hex(identity + content)
        if any(q.reason == _TOTALS for q in table.questions):
            questions.append(f"table_with_a_total_line_not_taken:{url}:{name}")
            notes.append((name, "table_with_a_total_line_not_taken"))
            continue
        made, more = _table(page, table, written, name, identity, key, url, content, registry, context)
        notes += more
        if made is None:
            continue
        held = before.get(made.envelope.resource_id)
        above = page.table_context[number][0] if number < len(page.table_context) else ()
        tables.append(replace(held if held and held.fingerprint == content else made,
                              heading=tuple(policy.mask_text(h) for h in above)))
    notes += [("table", "table_structure_not_supported")] * page.unreadable_table_count
    for resource_id, held in before.items():
        if resource_id not in {t.envelope.resource_id for t in tables}:
            questions.append(f"table_gone:{url}:{held.name}")
    fingerprint = sha256_hex(canonical_json([text.content_fingerprint if text else "",
                                             [t.fingerprint for t in tables]]))
    return PageState(address, key, url, "read", "", page.read_at.astimezone(dt.timezone.utc).isoformat(), fingerprint,
                     title, text, artifact, tuple((" / ".join(h), t) for h, t in passages), tuple(tables), tuple(notes))


def ingest_web(reader: WebReader, addresses: Sequence[str], *, registry: IdentityRegistry,
               context: WebPackageContext, previous: WebPackageResult | None = None) -> WebPackageResult:
    """Read the addresses during a Build or an update and package their text and tables."""
    if not addresses:
        raise WebAdapterError("web_address_required")
    earlier = {page.key: page for page in previous.pages} if previous else {}
    pages: list[PageState] = []
    changed, unchanged, questions = [], [], []
    for address in addresses:
        read = reader.read(address)  # raises when reading is off: nothing is tried
        owner = address_key(address)
        seen: set[str] = set()
        failed = False
        for page in read.pages:
            key = address_key(page.url)
            seen.add(key)
            url = shown_address(page.url, context.policy) if page.url.startswith(("http://", "https://")) else ""
            old = earlier.get(key)
            if page.state != "read":
                failed = True
                if page.state == "missing" and old:
                    questions.append(f"page_missing:{url}")
                state = "missing" if page.state == "missing" else "not_read"
                pages.append(replace(old, address=owner, state=state, reason=page.reason) if old
                             else PageState(owner, key, url, state, page.reason, ""))
                continue
            made = _page_state(page, owner, url, old, registry, context, questions)
            (unchanged if old and old.fingerprint == made.fingerprint else changed).append(url)
            pages.append(made)
        if failed or read.notes:  # the following pages were not reached: their last state stays
            pages += [replace(old, state="not_read", reason="not_reached") for key, old in earlier.items()
                      if old.address == owner and key not in seen]
    units = []
    for page in pages:
        locator = _locator(page.url)
        document = _id(registry, "document", page.key, "document")
        if page.state == "read":
            units.append(_unit(document, locator))
        else:
            units.append(_unit(document, locator, "missing" if page.state == "missing" else "unreadable", page.reason))
        for number, (what, why) in enumerate(page.notes):
            if why == SAME_HEADINGS:  # the table is taken
                continue
            units.append(_unit(_id(registry, "column", page.key, "not-taken", str(number)),
                               _locator(page.url, selector=what), "excluded", why))
    result = WebPackageResult(tuple(pages), _coverage(units), tuple(changed), tuple(unchanged), tuple(questions))
    if context.row_sink is not None:
        for table in result.tables:
            context.row_sink(table.envelope.resource_id, [(c[0], c[2]) for c in table.columns], table.rows)
    return result


def kept_pages(previous: WebPackageResult | None, addresses: Sequence[str]) -> WebPackageResult:
    """While web reading is off nothing is tried: what was read last of these addresses stays, with its date."""
    wanted = {address_key(a) for a in addresses}
    return WebPackageResult(tuple(replace(page, state="not_read", reason="web_reading_is_off")
                                  for page in (previous.pages if previous else ()) if page.address in wanted), _coverage(()))


def page_marks(result: WebPackageResult | None) -> list[list[str]]:
    """[address key, page key, fingerprint of what is held, address as it may be shown] of every page."""
    return sorted([p.address, p.key, p.fingerprint, p.url] for p in (result.pages if result else ()))


# ---- kept between Builds: only what was packaged (no personal column, masked text)
def save_state(path: Path, result: WebPackageResult) -> None:
    def plain(value: Any) -> Any:
        if isinstance(value, Envelope):
            return {"__package__": value.model_dump_json()}
        if dataclasses.is_dataclass(value):
            return {f.name: plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
        if isinstance(value, (tuple, list)):
            return [plain(item) for item in value]
        return value

    _replace(Path(path), json.dumps([plain(page) for page in result.pages], ensure_ascii=False))


def load_state(path: Path) -> WebPackageResult | None:
    def frozen(value: Any) -> Any:
        if isinstance(value, dict):
            return Envelope.model_validate_json(value["__package__"])
        return tuple(frozen(item) for item in value) if isinstance(value, list) else value

    try:
        stored = json.loads(Path(path).read_text(encoding="utf-8"))
        pages = tuple(PageState(**{
            **{name: frozen(value) for name, value in page.items() if name != "tables"},
            "tables": tuple(TableState(**{name: frozen(value) for name, value in table.items()})
                            for table in page["tables"])}) for page in stored)
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return WebPackageResult(pages, _coverage(()))


def copy_tables(copy: Any, result: WebPackageResult, registry: IdentityRegistry) -> None:
    """The typed rows into the one local copy, as the rows of a database table."""
    from autorag.engine.copy_writer import CopyColumn
    from autorag.engine.sql_package_adapter import copy_template

    for table in result.tables:
        package = table.envelope
        columns = tuple(CopyColumn(ident, name, kind, precision=precision, scale=scale)
                        for ident, name, kind, precision, scale in table.columns)
        template = copy_template(package, columns, data_time_id=_id(registry, "time", package.source_id, table.name))
        writer = copy.table(package.resource_id, columns=columns, name=table.name,
                            copy_table_template=template.model_copy(update={"table_id": package.resource_id}))
        writer.add([[int(value) if value is not None and column.kind == "int" else value
                     for value, column in zip(row, columns)] for row in table.rows])
        writer.close(expected_count=len(table.rows))


def _replace(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=path.parent)
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        stream.write(text)
    os.replace(name, path)


def write_passages(path: Path, result: WebPackageResult | None, *, config: Any, svc: Any, policy: SensitivePolicy,
                   documents: Sequence[Envelope] = (), notes: Sequence[tuple] = ()) -> bool:
    """The text of the pages and of the files read at Build as an index of quotable passages (the same index as for
    documents), each passage with its place: heading, page or paragraph. False: no text, and no index."""
    path = Path(path)
    path.unlink(missing_ok=True)
    held = [*_page_places(result, svc), *_file_places(documents, svc), *notes]
    if not held:
        return False
    add_passages(path, held, config=config, svc=svc, policy=policy)
    return True


def add_passages(path: Path, held: Sequence[tuple], *, config: Any, svc: Any, policy: SensitivePolicy) -> None:
    """(id, source, name, [(place, text)]) entries added to the passage index, which is made when there is none."""
    from autorag.engine import doc_index, doc_ingest

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    index = doc_index.DocIndex(path, svc=svc)
    try:
        for ident, source, name, sections in held:
            text = "\n\n".join(piece for _place, piece in sections)
            document = doc_ingest.ExtractedDocument(
                source_path=Path(name), format_name="txt", text=text, raw_sha256=sha256_hex(text),
                sections=tuple(doc_ingest.ExtractedSection(label=place, text=piece) for place, piece in sections))
            gated = doc_ingest.gate_extracted_document(document, gate=policy.mask_text, policy=policy, svc=svc)
            cut = doc_ingest.cut_passages_and_pieces(gated, doc_id=ident, folder="", config=config, svc=svc)
            # the source of a passage is when it was read and the address or the name of the file
            index.add_passages_and_pieces(cut, config=config, source_path=source, content_hash=document.raw_sha256)
    finally:
        index.close()


def _page_places(result: WebPackageResult | None, svc: Any) -> list[tuple[str, str, str, list[tuple[str, str]]]]:
    """(id, source, name, [(place, text)]) of every web page: its texts under their headings, and one line for every
    table, so that a heading that stands only over a table is kept and belongs to it."""
    held = []
    for page in result.pages if result is not None else ():
        sections = [(heading or page.title, text) for heading, text in page.passages]
        for table in page.tables:
            heading = " / ".join(table.heading)
            if heading:
                sections.append((heading, svc.get_message("UI-PLACE-TABLE", name=table.name, heading=heading)))
        if sections:
            held.append((page.key, f"{page.read_at} {page.url}", page.key, sections))
    return held


def _file_places(documents: Sequence[Envelope], svc: Any) -> list[tuple[str, str, str, list[tuple[str, str]]]]:
    """(id, source, name, [(place, text)]) of every file with text: each paragraph with its heading, page and number."""
    found: dict[str, tuple[str, str, list[tuple[str, str]]]] = {}
    counted: dict[tuple[str, int | None], int] = {}
    headings: dict[str, str] = {}
    for package in documents:
        if package.payload_kind != "TEXT":
            continue
        payload = package.payload
        for span in sorted(payload.spans, key=lambda s: (s.order, s.start)):
            name, page = span.locator.uri, span.locator.page
            ident = payload.document.id
            source = f"{package.data_time.read_finished.isoformat()} {name}"
            sections = found.setdefault(ident, (source, name, []))[2]
            above = "" if page else " / ".join(h for h in span.heading_path if h != payload.title)
            if CODE in span.limitations:  # a whole function is one passage, its empty lines and all
                sections.append((f"{above}, {svc.get_message('UI-PLACE-LINE', line=span.locator.row)}", span.text))
                continue
            for paragraph in re.split(r"\r?\n[ \t]*\r?\n", span.text):
                if not paragraph.strip():
                    continue
                if paragraph.lstrip().startswith("#"):
                    headings[ident] = paragraph.lstrip("# \t").splitlines()[0]
                counted[ident, page] = counted.get((ident, page), 0) + 1
                place = [above or headings.get(ident, ""),
                         svc.get_message("UI-PLACE-PAGE", page=page) if page else "",
                         svc.get_message("UI-PLACE-PARAGRAPH", number=counted[ident, page])]
                sections.append((", ".join(part for part in place if part), paragraph.strip()))
    return [(ident, source, name, sections) for ident, (source, name, sections) in found.items() if sections]


def passages_held(path: Path, svc: Any) -> tuple[int, int, str]:
    """(documents, passages, fingerprint of what they say) of a passage index; (0, 0, "") when there is none. The read
    time is no part of the fingerprint: the same text read again is the same."""
    if not Path(path).is_file():
        return 0, 0, ""
    parents = str(svc.engine_setting("doc_retrieval", "parent_table"))
    sources = str(svc.engine_setting("doc_retrieval", "sources_table"))
    with closing(sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)) as db:
        rows = db.execute(f"SELECT s.source_path, p.section_label, p.text FROM {parents} p "
                          f"JOIN {sources} s ON s.doc_id = p.doc_id").fetchall()
    said = sorted([str(source).partition(" ")[2], str(place), str(text)] for source, place, text in rows)
    return len({item[0] for item in said}), len(said), sha256_hex(canonical_json(said)) if said else ""
