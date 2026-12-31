"""G4 answer factory: builds the answer engine from the config service, the installed pack, the physical model and the store
(finding 6). Nothing here is a hard-coded value: the metrics come from `answer.metric_ids`, the mask setting is read through the
config service on every answer, the glossary and parameters come from the pack, and the member names come from the data.

G5 SEAM: the entrypoint is passed in; with the G5 merge it becomes the real refresh entrypoint (see WO-G4-QA-STAMP "after G5 merge").

M1 wiring (WO app2 point 4): `build_engine` without a model builds the answer model per published generation (`GenerationModels`,
memoised by generation, pack hash, `answer.metric_ids` and the hidden names); its fingerprint is part of the answer cache key, and
a KPI whose pack fields are not bound in that model is not in the answerable list (its words stay unknown, so it is refused).

G5 STEP-2 SEAM (fails closed): g5-step2 brings the per-source snapshot and the per-column tags (`read_column_tags`). This tree has
neither, so the generation's discovery snapshot and `answer_model.classes_from_column_info` (the temporary class map) are used; a
generation without a readable snapshot gives an empty model, so every number is refused.
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import json
import re
import threading
import time
from collections import Counter
from typing import Any, Callable, Collection, Mapping, Sequence

from sqlglot import expressions as exp

from autorag.engine import answer_engine as ae
from autorag.engine import answer_model as am
from autorag.engine import topic_answers
from autorag.engine import discovery
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_refresh as kref
from autorag.engine import language
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine import refresh_contract as rc
from autorag.engine import value_store as vs
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore
from autorag.engine.sensitive import build_policy
from autorag.engine.sql_connector import ConnectorSecurityError, ReadOnlySqlConnector
from autorag.engine.sql_guard import SERVER_MEMBER_COLLATION

_METRICS_KEY = "answer.metric_ids"
_KPI_KIND = "kpi"
_DIMENSION_KIND = "dimension"
_MEMBER_ALIAS = "member_value"
_BLANKS = ("\t", "\n", "\r", "\xa0")  # what strip() drops and SQL TRIM keeps
_LOWER_ASCII = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
_MEMBER_COUNT_ALIAS = "member_count"
_MEMBER_BYTES = "member_bytes"


def _spellings(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """A member read without its helper column."""
    return [{key: value for key, value in row.items() if key != _MEMBER_BYTES} for row in rows]
_SEPARATOR = "/"  # resource paths: source/schema/table/column
_HIDDEN_UNREADABLE = "hidden_names_unreadable"  # internal reason code, never shown as text
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _member_query(table: str, column: str, dialect: str, row_filter: exp.Expression | None = None) -> exp.Select:
    """Select distinct raw member spellings; SQL Server compares them under a binary collation."""
    member = exp.column(exp.to_identifier(column))
    if dialect in {"tsql", "mssql"}:
        member = exp.Collate(this=member, expression=exp.Var(this=SERVER_MEMBER_COLLATION))
    selected = [exp.alias_(member, _MEMBER_ALIAS)]
    if dialect in {"tsql", "mssql"}:  # without it DISTINCT keeps one of 'a' and 'a ': every spelling is a member of its own
        selected.append(exp.alias_(mg._bytes_of(exp.column(exp.to_identifier(column)), False), _MEMBER_BYTES))
    query = exp.select(*selected).distinct().from_(mg._table_node(table))
    if row_filter is not None:
        query = query.where(row_filter.copy())
    return query


def _member_count_query(table: str, column: str, dialect: str, row_filter: exp.Expression | None = None) -> exp.Select:
    member = exp.column(exp.to_identifier(column))
    if dialect in {"tsql", "mssql"}:
        member = mg._bytes_of(member, False)
    distinct = exp.Distinct(expressions=[member])
    query = exp.select(exp.alias_(exp.Count(this=distinct), _MEMBER_COUNT_ALIAS)).from_(mg._table_node(table))
    if row_filter is not None:
        query = query.where(row_filter.copy())
    return query


def make_gate(config_service: ConfigService, policy_source: pg.PolicySource) -> pg.PolicyGate:
    """The policy gate; the mask setting is a reader, so a saved change applies to the next answer without a restart."""
    config = config_service.load()
    return pg.PolicyGate(policy_source, sensitive=build_policy(config, config_service),
                         mask_enabled=lambda: mask_setting_enabled(config_service))


def mask_setting_enabled(config_service: ConfigService) -> bool:
    """A missing mask setting fails closed; only an explicit false disables masking."""
    key = str(config_service.engine_setting("discovery_catalog", "mask_config_key"))
    value = config_service.load().get(key)
    return True if value is None else bool(value)


def glossary_terms(pack: Mapping[str, Any], metric_ids: Collection[str]) -> tuple[str, ...]:
    """Pack glossary words the question may use: every concept/role term, and the KPI terms of the metrics that are answered.
    A KPI that is not answered stays an unknown word, so the question is refused naming it rather than half answered."""
    wanted = set(metric_ids)
    out: list[str] = []
    for entry in pack.get("glossary", ()) or ():
        if not isinstance(entry, Mapping):
            continue
        if entry.get("kind") == _KPI_KIND and entry.get("kpi") not in wanted:
            continue
        out += [str(entry.get("term", ""))] + [str(s) for s in entry.get("synonyms_en", ()) or ()]
    return tuple(dict.fromkeys(t.strip() for t in out if t and t.strip()))


def dimension_terms(pack: Mapping[str, Any]) -> tuple[str, ...]:
    """The pack glossary's English terms and synonyms of the entries that name a dimension: "by <term>" is a breakdown."""
    out: list[str] = []
    for entry in pack.get("glossary", ()) or ():
        if isinstance(entry, Mapping) and entry.get("kind") == _DIMENSION_KIND:
            out += [str(entry.get("term", ""))] + [str(s) for s in entry.get("synonyms_en", ()) or ()]
    return tuple(dict.fromkeys(t.strip() for t in out if t and t.strip()))


def dimension_aliases(pack: Mapping[str, Any]) -> Mapping[str, tuple[str, ...]]:
    """Return only glossary terms explicitly assigned to a model dimension."""
    out: dict[str, list[str]] = {}
    for entry in pack.get("glossary", ()) or ():
        if not isinstance(entry, Mapping) or entry.get("kind") != _DIMENSION_KIND:
            continue
        dimension_id = str(entry.get("dimension_id", entry.get("dimension", ""))).strip()
        if not dimension_id:
            continue
        values = [str(entry.get("term", "")), *(str(s) for s in entry.get("synonyms_en", ()) or ())]
        out.setdefault(dimension_id, []).extend(value.strip() for value in values if value.strip())
    return {key: tuple(dict.fromkeys(values)) for key, values in out.items()}


def _with_words(given: Mapping[str, tuple[str, ...]], words: Mapping[str, Sequence[str]]) -> dict[str, tuple[str, ...]]:
    """The pack's dimension words with the administrator's own words for a group after them."""
    out = dict(given)
    for key, more in words.items():
        out[key] = tuple(dict.fromkeys([*out.get(key, ()), *more]))
    return out


def column_dimension_aliases(model: mg.Model, given: Mapping[str, tuple[str, ...]]) -> Mapping[str, tuple[str, ...]]:
    """run-measures G6: without a pack glossary a breakdown or filter still finds a dimension by its column name, as written and
    with its words spoken (snake and camel split: "RegionName" -> "Region Name"); a pack term stays first. A short name two
    dimensions share is given to both, so "per status" over two tables is never silently one (the breakdown then names neither)."""
    from autorag.engine import generated_measures as gm  # the one word splitter of column names

    out = {key: list(values) for key, values in given.items()}
    for dim in model.dimensions:
        spoken = " ".join(gm.words_of(dim.column))
        out.setdefault(dim.id, []).extend(w for w in (dim.column, spoken) if w and w.casefold() != dim.id.casefold())
    return {key: tuple(dict.fromkeys(values)) for key, values in out.items()}


def _visible_members(column: str, raw: Sequence[Mapping[str, Any]], release: Callable[[Sequence[Mapping[str, Any]]], list[dict[str, Any]]],
                     redact: Callable[[str], str]) -> list[str]:
    """The values of one column that may be listed: through THE release, then without any hidden name, in the one order."""
    own = [{column: row.get(_MEMBER_ALIAS)} for row in raw]  # judged under the column's own name, not the query's alias
    released = {str(value) for before, after in zip(own, release(own)) for value in after.values()
                if before[column] is not None and value == before[column]}
    return sorted((value for value in released if value.strip() and redact(value) == value),
                  key=lambda value: (value.strip().casefold(), value.strip().isupper() or value.strip().islower(), value))


def _floor_release(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return ae.release_result(rows, {}, policy=build_policy(ConfigService().load()), audit=None)


def _normal_column(column: str, params: dict[str, Any]) -> exp.Expression:
    """The column in the normal form the answers compare in (`strip().casefold()`): outer blanks of any kind and letter case
    do not count."""
    normal: exp.Expression = exp.column(exp.to_identifier(column))
    for index, blank in enumerate(_BLANKS):
        params[f"b{index}"], params[f"s{index}"] = blank, " "
        normal = exp.Replace(this=normal, expression=exp.Placeholder(this=f"b{index}"),
                             replacement=exp.Placeholder(this=f"s{index}"))
    return exp.Lower(this=exp.Trim(this=normal))


def _normal_words(terms: Sequence[str]) -> tuple[str, ...]:
    """What `_normal_column` can give for these words: SQL Server lowers every letter, SQLite only a-z."""
    found: dict[str, None] = {}
    for term in terms:
        word = term.strip()
        for spelled in (word, word.lower(), word.upper(), word.title(), word.capitalize()):
            found.setdefault(spelled.translate(_LOWER_ASCII))
        found.setdefault(word.lower())
    return tuple(found)


def _lookup(connector: ReadOnlySqlConnector, dim: mg.Dimension, terms: Sequence[str],
            rows: exp.Expression | None) -> list[dict[str, Any]]:
    """S4: every spelling the column holds NOW of these words. The words are bound parameters, never text of the query."""
    params: dict[str, Any] = {}
    member = _normal_column(dim.column, params)
    words = _normal_words(terms)
    params.update({f"w{index}": word for index, word in enumerate(words)})
    query = _member_query(dim.table, dim.column, connector.dialect, rows).where(
        exp.In(this=member, expressions=[exp.Placeholder(this=f"w{index}") for index in range(len(words))]))
    plan = mg.Decision(True, plan=mg._quote_reserved(query), columns=(_MEMBER_ALIAS,))
    return _spellings(connector.execute_query(plan.sql(connector.dialect), params))


def _named(values: Sequence[str], question: str) -> list[str]:
    """The stored values the question names, found the way `AnswerEngine._members_in` finds them."""
    lowered = question.lower()
    return [value.strip() for value in values if language.may_stand(value.strip(), question, lowered)
            and re.search(rf"(?<![\w-]){re.escape(value.strip())}(?![\w-])", question, re.IGNORECASE)]


def list_members(connector: ReadOnlySqlConnector, model: mg.Model, *, gate: pg.PolicyGate, principal_id: str, source_id: str,
                 hidden_names: Collection[str] = (),
                 release: Callable[[Sequence[Mapping[str, Any]]], list[dict[str, Any]]] | None = None,
                 max_members: int | None = None, stored: Mapping[str, Mapping[str, Any]] | None = None,
                 value_columns: Sequence[tuple[str, str]] = (),
                 question: str = "", known_words: Collection[str] = (),
                 service: ConfigService | None = None) -> tuple[tuple[str, str], ...]:
    """(dimension id, member value) that ONE principal may see (top PM ruling, major 3):
    - a dimension column the principal may not read (no grant, DENY, a secret or customer-data tag on it or above it) is never read;
    - the principal's row rule is applied, so a value only on rows the principal may not see is not listed;
    - identifiers are quoted by the G3 plan functions (`metric_guards._table_node` / `_quote_reserved`), SQL Server gets its
      Unicode literals the same way as a plan (`Decision.sql`), and the query goes through the read-only connector and its guard;
    - a hidden name is never listed;
    - the rows go through THE release (`answer_engine.release_result`, no aggregate origin: the column's own name and values
      decide); a value the release masks is never listed (it could only be matched as a masked token).
    Called per principal (Catalogue.member_reader), so a member list is never shared between users with different rights.
    run-speed: `stored` (value_store, usable under the policy in force) holds the released values of the columns as they were
    when the generation was made. It serves a column only after the gate allowed it and only for a principal with no row rule
    on its table. A column over the store's limit, and a word of the question the stored values do not hold, are looked up live
    by exact comparison in the same permitted columns."""
    found: list[tuple[str, str]] = []
    visible_total = 0
    limit = int(max_members if max_members is not None else ConfigService().load().get("sources.max_rows_per_query"))
    release = release or _floor_release
    redact = pg.PolicyGate.redactor(hidden_names)
    dimensions = list(model.dimensions)
    dimension_columns = {(dim.table, dim.column) for dim in dimensions}
    searchable_ids: set[str] = set()
    over_limit = False
    over_ids: set[str] = set()
    # The generation value store covers source text columns that did not make the answer layer too. Keep those values
    # available for disambiguation, but never let their made-up ids turn into executable layer filters.
    for table, column in value_columns:
        identifier = f"{table}.{column}"
        if (table, column) not in dimension_columns:
            dimensions.append(mg.Dimension(identifier, table, column))
            searchable_ids.add(identifier)
            dimension_columns.add((table, column))
    prepared: list[tuple[mg.Dimension, exp.Expression | None, Sequence[str]]] = []  # served from the store
    # the column a breakdown is by is listed first: it must not lose its list to the columns before it
    for dim in sorted(dimensions, key=lambda d: d.id not in vs.GROUPED.get()):
        table_path = _SEPARATOR.join((*((source_id,) if source_id else ()), *dim.table.split(".")))
        if not gate.check(principal_id, (table_path + _SEPARATOR + dim.column,)).allowed:
            continue  # hidden or denied column: not read at all
        rows = gate.row_filter(principal_id, table_path)
        if pg.lets_no_row(rows):
            continue
        entry = stored.get(vs.column_key(dim.table, dim.column)) if stored is not None else None
        if entry is not None and entry.get("over"):
            over_ids.add(dim.id)  # not kept: the typed words are looked up in it like in every column
        if dim.id in vs.GROUPED.get():
            entry = None  # a breakdown puts every spelling into its group: that column is read live
        if dim.id in searchable_ids:
            values = tuple(entry.get("values") or ()) if entry is not None and not entry.get("over") \
                and (rows is None or pg.lets_every_row(rows)) else ()  # a row rule: looked up live, never the kept copy
            prepared.append((dim, rows, values))
            found += [(dim.id, value) for value in values]
            continue
        if entry is not None and (rows is None or pg.lets_every_row(rows)):
            values = () if entry.get("over") else tuple(entry.get("values") or ())
            prepared.append((dim, rows, values))
            found += [(dim.id, value) for value in values]
            continue
        if over_limit:  # no list any more: only the typed words are looked up in this column
            over_ids.add(dim.id)
            vs.CUT.set((*vs.CUT.get(), dim.id))
            prepared.append((dim, rows, ()))
            continue
        count_query = _member_count_query(dim.table, dim.column, connector.dialect, rows)
        count_plan = mg.Decision(True, plan=mg._quote_reserved(count_query), columns=(_MEMBER_COUNT_ALIAS,))
        count_rows = connector.execute_query(count_plan.sql(connector.dialect))
        member_count = int(count_rows[0][_MEMBER_COUNT_ALIAS]) if count_rows else 0
        visible_total += member_count
        if visible_total > limit:
            if not question:
                raise mg.MemberListLimitExceeded
            over_limit = True
            over_ids.add(dim.id)
            vs.CUT.set((*vs.CUT.get(), dim.id))
            prepared.append((dim, rows, ()))
            continue
        query = _member_query(dim.table, dim.column, connector.dialect, rows)
        plan = mg.Decision(True, plan=mg._quote_reserved(query), columns=(_MEMBER_ALIAS,))
        raw = _spellings(connector.execute_query(plan.sql(connector.dialect)))
        found += [(dim.id, value) for value in _visible_members(dim.column, raw, release, redact)]
    if prepared and question:
        service = service or ConfigService()
        lowered = question.casefold()
        known = set(known_words) | vs.words_of(value for _, value in found if value.casefold() in lowered)
        phrases = vs.phrases(question, known, max_words=vs.setting(service, "lookup_max_words"),
                             max_phrases=vs.setting(service, "lookup_max_phrases"))
        # a value the store knows is completed with every spelling the source holds now (never a part of its rows)
        named = tuple(dict.fromkeys(_named([value for _, value in found], question)))
        most = vs.setting(service, "lookup_max_columns")
        for index, (dim, rows, values) in enumerate(prepared):
            terms = tuple(dict.fromkeys((*named, *(phrases if index < most or dim.id in searchable_ids or dim.id in over_ids else ()))))
            if not terms:
                continue
            # a hidden name is dropped HERE, so a question with one takes the same path as one with an invented word
            raw = [row for row in _lookup(connector, dim, terms, rows)
                   if redact(str(row.get(_MEMBER_ALIAS))) == str(row.get(_MEMBER_ALIAS))]
            if raw:
                found += [(dim.id, value) for value in _visible_members(dim.column, raw, release, redact) if value not in values]
    return tuple(found)


_TIMED_OUT = "interrupted"  # what SQLite says when the query time limit stops a statement


def _gave_up(exc: BaseException, numbers: Collection[int]) -> bool:
    """The statement was stopped for its time: by our limit, by the driver, or cancelled by SQL Server (error number)."""
    found = (exc, getattr(exc, "orig", None), exc.__cause__)
    return any(isinstance(e, TimeoutError) or getattr(e, "msg_no", None) in numbers for e in found) or _TIMED_OUT in str(exc)


def prepare_values(connect: Callable[[list[str]], Any], snapshot: discovery.Snapshot, classes: Mapping[tuple[str, str, str], str],
                   hidden_names: Collection[str], config_service: ConfigService, *, source_id: str = "",
                   denied: Collection[str] = ()) -> dict[str, Any]:
    """run-speed: the value store of one source for the generation being made (value_store.document). Only text columns the
    answer model may use: public or restricted and no hidden name, so no hidden, secret or customer-data column is ever stored,
    and no personal one (`generated_measures.is_personal`; one the admin lets in use is read at the question).
    Each value passes THE release and the hidden-name removal first. A column over the limit, or past the total limit, is
    marked "over" and looked up live. No rights are applied here: the store belongs to no user. But a column some role is
    DENIED (`denied`: resource ids) is never stored either: it is marked "over", so who may read it finds its values live."""
    refused = tuple(tuple(part.casefold() for part in resource.split(_SEPARATOR)) for resource in denied)
    names, usable = am.usable_columns(snapshot, classes, tuple(hidden_names))
    types = am._Settings.read(config_service).dimension_types  # noqa: SLF001 - the model's own text types
    personal = gm.Settings.read(config_service)
    spoken_table = {plan: info.name for plan, info in names.values()}
    wanted = [(table, column) for (table, column), info in usable.items()
              if mg._base_type(info.type_name) in types and not info.not_comparable  # noqa: SLF001
              and not gm.is_personal(column, personal, spoken_table[table], info.about_a_person)]
    columns: dict[str, dict[str, Any]] = {}
    if wanted:
        per_column = vs.setting(config_service, "max_values_per_column")
        left = vs.setting(config_service, "max_values_total")
        longest = vs.setting(config_service, "max_average_value_length")
        policy = build_policy(config_service.load(), config_service)
        until = time.monotonic() + vs.setting(config_service, "max_prepare_seconds")  # the whole step, all columns
        gave_up = {int(n) for n in config_service.engine_setting(vs.SECTION, "time_limit_error_numbers")}

        def release(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
            return ae.release_result(rows, {}, policy=policy, audit=None, config_service=config_service)

        redact = pg.PolicyGate.redactor(hidden_names)
        connector = connect(sorted({table for table, _ in wanted}))
        try:
            status = connector.test_connection()
            if not status.ok:
                raise ConnectorSecurityError(status.message)
            for table, column in wanted:
                path = tuple(part.casefold() for part in (*((source_id,) if source_id else ()), *table.split("."), column))
                if time.monotonic() >= until or any(path[:len(parts)] == parts for parts in refused):
                    columns[vs.column_key(table, column)] = {"over": True}
                    continue
                try:
                    count_query = _member_count_query(table, column, connector.dialect)
                    count_plan = mg.Decision(True, plan=mg._quote_reserved(count_query), columns=(_MEMBER_COUNT_ALIAS,))
                    count_rows = connector.execute_query(count_plan.sql(connector.dialect))
                    count = int(count_rows[0][_MEMBER_COUNT_ALIAS]) if count_rows else 0
                    if count > min(per_column, left):
                        columns[vs.column_key(table, column)] = {"over": True}
                        continue
                    query = _member_query(table, column, connector.dialect)
                    plan = mg.Decision(True, plan=mg._quote_reserved(query), columns=(_MEMBER_ALIAS,))
                    raw = _spellings(connector.execute_query(plan.sql(connector.dialect)))
                    # documents and notes are typed by nobody: not copied, looked up live like a column over the limit
                    long_texts = sum(len(str(row.get(_MEMBER_ALIAS))) for row in raw) > longest * len(raw)
                    if long_texts or len(raw) < count:  # the query row limit cut the list: never a part of a column as all of it
                        columns[vs.column_key(table, column)] = {"over": True}
                        continue
                    left -= count
                    columns[vs.column_key(table, column)] = {"values": _visible_members(column, raw, release, redact)}
                except Exception as exc:  # noqa: BLE001 - only a time limit is passed over
                    if not _gave_up(exc, gave_up):
                        raise
                    columns[vs.column_key(table, column)] = {"over": True}  # too large to read in time: looked up live
        finally:
            close = getattr(connector, "close", None)
            if callable(close):
                close()
    return vs.document(columns, service=config_service, hidden_names=hidden_names)


def model_fingerprint(model: mg.Model) -> str:
    """sha256 of the model's canonical JSON (names and types only), the same form as `answer_model.ModelBuild.fingerprint`."""
    return km.sha256_hex(km.canonical_json(mg.model_record(model)))


def bound_metric_ids(pack: Mapping[str, Any], metric_ids: Sequence[str], metrics: Sequence[mb.MetricSpec],
                     model: mg.Model) -> tuple[str, ...]:
    """The metric ids whose pack fields are all bound in the model (M1). A KPI with an unbound field is left out of the answerable
    list: its words stay unknown, so a question about it is refused (never planned against a guessed column)."""
    fields = {str(f) for f in pack.get("standard_fields") or {}}
    bound = {m.id for m in model.measures}
    unbound = {spec.metric_id for spec in metrics
               if (set(_TOKEN.findall(f"{spec.formula} {spec.where or ''}")) & fields) - bound}
    return tuple(i for i in metric_ids if i not in unbound)


def build_catalogue(*, config_service: ConfigService, pack: Mapping[str, Any], model: mg.Model, source_id: str,
                    connector: ReadOnlySqlConnector, gate: pg.PolicyGate, hidden_names: Sequence[str] = (),
                    members: Sequence[tuple[str, str]] | None = None, audit: AuditStore | None = None,
                    fingerprint: str | None = None, pending_fields: Collection[str] | Mapping[str, str] = (),
                    proof_checked_at: str = "", generated: Sequence[Any] = (),
                    group_words: Mapping[str, Sequence[str]] | None = None, kept_paths: Sequence[tuple[str, str]] = (),
                    waiting_groups: Sequence[tuple[str, str]] = (), stored_values: Mapping[str, Any] | None = None,
                    entries: Sequence[Any] = (), values_withheld: Callable[[], bool] = lambda: False,
                    source_columns: Sequence[tuple[str, str]] = ()) -> ae.Catalogue:
    """`members` (fixed, the same for every user) only for tests and tools; the app leaves it out and the members are read per
    principal on every answer. `pending_fields`: pack fields whose proposed binding waits for the admin (source review), with their
    proposed place ("table.column") when known: the words of an unbound measure that reads one of them are refused with MSG-KNW-04
    for a user with rights on every table of that binding, never answered; everybody else gets the unknown-word reply."""
    answerable = mb.resolve_metric_ids(pack, tuple(config_service.load().get(_METRICS_KEY) or ()))  # setting overrides, else the pack's list
    candidates = mb.load_metrics(pack, answerable.ids)
    metric_ids = bound_metric_ids(pack, answerable.ids, candidates, model)
    # n10 point H: taken over from app-join (609e4ce): a waiting measure carries the ACL paths of every table it depends on
    places = dict(pending_fields) if isinstance(pending_fields, Mapping) else {str(f): "" for f in pending_fields}
    bound_words = {str(t).casefold() for spec in candidates if spec.metric_id in metric_ids
                for t in (spec.name, spec.metric_id, *spec.aliases) if t}  # a word of a measure that answers is never held back
    parameters = mb.load_parameters(pack)
    pending_list = []
    for spec in candidates:
        if spec.metric_id in metric_ids:
            continue
        # B2: every table the waiting measure depends on (THE function mb.dependencies on the checked formula and filter tree:
        # the proposed places of the waiting fields, the homes of the bound measures and dimensions, the connection paths)
        found = mb.dependencies(spec, model, parameters=parameters, places={f: p for f, p in places.items() if p})
        unplaced = {f for f, p in places.items() if not p}
        if found is None:  # not checkable, a waiting field without a known place, or the path limit: nobody is told it waits
            check = mb.dependencies(spec, model, parameters=parameters, places={f: p or "-.-" for f, p in places.items()})
            if check is None or not check.names & set(places):
                continue
            paths: tuple[str, ...] = ()
        elif not found.names & set(places) or found.names & unplaced:
            continue
        else:
            paths = mb.dependency_paths(found, model, source_id, places)  # n11 K1: tables AND columns
        pending_list += [(term, spec.name or spec.metric_id, paths)
                         for term in dict.fromkeys((spec.name, spec.metric_id, *spec.aliases)) if term and str(term).casefold() not in bound_words]
    metrics = mb.load_metrics(pack, metric_ids)
    made, waiting = generated_metrics(generated, metrics, source_id, model)  # run-measures: the Build's own figures; a pack term wins
    metrics = (*metrics, *made)
    taken_words = {str(t).casefold() for spec in metrics for t in (spec.name, spec.metric_id, *spec.aliases, *spec.shared_aliases) if t}
    pending_list += [entry for entry in waiting if entry[0].casefold() not in taken_words and entry[0].casefold() not in bound_words]
    from autorag.engine import generated_measures as gm  # the one spoken form of a column name

    for table, column in waiting_groups:  # a group that waits says "not confirmed", to a user with rights on its column only
        path = _SEPARATOR.join((*((source_id,) if source_id else ()), *table.split("."), column))
        name = gm.spoken(column)
        pending_list += [(word, name, (path,)) for word in dict.fromkeys((name, column))
                         if word.casefold() not in taken_words and word.casefold() not in bound_words]
    pending_terms = tuple(pending_list)
    known = tuple(members) if members is not None else ()
    hidden = tuple(hidden_names)

    policy = build_policy(config_service.load(), config_service)

    def release(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return ae.release_result(rows, {}, policy=policy, audit=audit, config_service=config_service)

    head = pack.get("pack", {}) or {}
    known_words = _known_words(metrics, model, glossary_terms(pack, metric_ids), dimension_terms(pack))
    value_types = {str(value).casefold() for value in config_service.engine_setting("answer_model", "dimension_types")}
    waiting_columns = {tuple(place) for place in waiting_groups}
    value_columns = tuple(dict.fromkeys((entry.table, entry.column) for entry in entries
                                        if entry.kind == gm.COLUMN and entry.role != gm.R_PERSONAL
                                        and (entry.table, entry.column) not in waiting_columns
                                        and mg._base_type(entry.column_type).casefold() in value_types))  # noqa: SLF001
    searched = {(d.table, d.column) for d in model.dimensions} | set(value_columns)

    def reader(principal_id: str) -> tuple[tuple[str, str], ...]:
        return list_members(connector, model, gate=gate, principal_id=principal_id, source_id=source_id, hidden_names=hidden,
                            release=release, max_members=int(config_service.load().get("sources.max_rows_per_query")),
                            stored=None if values_withheld() else vs.usable_columns(stored_values, service=config_service,
                                                                                     hidden_names=hidden),
                            value_columns=value_columns,
                            question=vs.QUESTION.get(), known_words=known_words, service=config_service)

    return ae.Catalogue(
        metrics=metrics, model=model, parameters=mb.load_parameters(pack), pack_id=str(head.get("id", "")),
        pack_version=str(head.get("version", "")), source_id=source_id,
        dimension_values=tuple(dict.fromkeys(value for _, value in known)),
        glossary_terms=glossary_terms(pack, metric_ids), dimension_words=dimension_terms(pack),
        dimension_aliases=column_dimension_aliases(model, _with_words(dimension_aliases(pack), group_words or {})),
        hidden_names=hidden, members=known,
        member_reader=None if members is not None else reader, admin_notices=answerable.notices,
        model_fingerprint=fingerprint if fingerprint is not None else model_fingerprint(model),
        pending_terms=pending_terms, proof_checked_at=proof_checked_at, entries=tuple(entries),
        closed_columns=tuple(place for place in source_columns if place not in searched),
        absent_tables=tuple(sorted({table for table, _ in source_columns} - {entry.table for entry in entries})),
        kept_paths=tuple(_SEPARATOR.join((*((source_id,) if source_id else ()), *table.split("."), column))
                         for table, column in kept_paths),
    )


def _known_words(metrics: Sequence[mb.MetricSpec], model: mg.Model, glossary: Sequence[str], dimensions: Sequence[str]) -> set[str]:
    """The words a question may hold that are never looked up as a new value: measure and dimension names and the language's
    own words."""
    lang = language.load()
    spoken = [item for name in vars(lang) if isinstance(getattr(lang, name), tuple)
              for item in getattr(lang, name) if isinstance(item, str)]
    names = [t for m in metrics for t in (m.name, *m.aliases, *m.shared_aliases) if t]
    return vs.words_of([*spoken, *names, *glossary, *dimensions, *(d.id.replace("_", " ") for d in model.dimensions)])


def generated_metrics(generated: Sequence[Any], pack_metrics: Sequence[mb.MetricSpec], source_id: str, model: mg.Model | None = None,
                      ) -> tuple[tuple[mb.MetricSpec, ...], list[tuple[str, str, tuple[str, ...]]]]:
    """run-measures: READY generated figures as metric specs (same path as pack KPIs: same planner, guards, rights); WAITING ones
    as waiting words (refused with the true reason only for a user with rights on the column, like a pending pack binding).
    A pack name or word always wins; a word two generated figures share names neither (ask back, never silently one).
    A generated figure over a column that a pack figure already reads answers to its name but is listed after the pack's."""
    from autorag.engine import generated_measures as gm  # the ranks of the generated figures

    places = {m.id: (m.table, m.column) for m in (model.measures if model is not None else ())}
    covered = {places[word] for s in pack_metrics for word in _TOKEN.findall(s.formula) if word in places}
    pack_words = {str(t).casefold() for s in pack_metrics for t in (s.name, s.metric_id, *s.aliases, *s.shared_aliases) if t}
    ready = [g for g in generated if g.state == "ready" and g.name.casefold() not in pack_words]
    owners = Counter(w for g in ready for w in {w.casefold() for w in (g.name, *g.aliases)})  # one figure counts a word once
    specs = []
    for g in ready:
        spellings = {w.casefold(): w for w in reversed((g.name, *g.aliases))}  # "in invoice" and "in Invoice" are one word
        words = [w for w in reversed(spellings.values()) if w.casefold() not in pack_words]
        specs.append(mb.MetricSpec(g.metric_id, "", g.formula, None, tuple(w for w in words if owners[w.casefold()] == 1), "",
                                   g.name, tuple(w for w in words if owners[w.casefold()] > 1), definition=g.definition,
                                   rank=gm.RANK_COUNT if g.rank == gm.RANK_OWN and (g.table, g.column) in covered else g.rank,
                                   built_by_app=True))
    waiting = []
    for g in generated:
        if g.state != "waiting":
            continue
        path = _SEPARATOR.join((*((source_id,) if source_id else ()), *g.table.split("."), g.column))
        waiting += [(w, g.name, (path,)) for w in dict.fromkeys((g.name, *g.aliases)) if w and w.casefold() not in pack_words]
    return tuple(specs), waiting


def _empty_model(config_service: ConfigService) -> mg.Model:
    """No proven knowledge: no table, so every number is refused (fail closed)."""
    units = tuple(str(u) for u in config_service.engine_setting("answer_model", "time_units"))
    return mg.Model(tables=(), measures=(), dimensions=(), links=(), time_units=units)


class GenerationModels:
    """The answer model per published generation (M1 wiring). Memoised by (generation, pack hash, `answer.metric_ids`, hidden names),
    so a new generation, another pack or a changed measure list always builds a new model; thread-safe."""

    def __init__(self, *, config_service: ConfigService, pack: Mapping[str, Any], source_id: str, store: KnowledgeStore,
                 connector: ReadOnlySqlConnector, gate: pg.PolicyGate, audit: AuditStore | None, hidden_names: Sequence[str] = (),
                 members: Sequence[tuple[str, str]] | None = None, confirmations: Sequence[am.Confirmation] = (),
                 hidden_names_reader: Callable[[int], Collection[str]] | None = None, confirm_groups: bool = False) -> None:
        """`confirm_groups`: EVERY group or filter column waits for the administrator (else only personal and doubtful ones).
        `hidden_names_reader(generation)`: the hidden names in force for an answer on that generation, read on EVERY answer
        (a name hidden after the start applies at once). Default: the hidden-names file of that generation. `hidden_names` are
        always added. A reader that fails gives the empty model (no number)."""
        self._service, self._pack, self._source_id, self._store = config_service, pack, source_id, store
        self._hidden_reader, self._confirm_groups = hidden_names_reader, confirm_groups
        self._connector, self._gate, self._audit = connector, gate, audit
        self._hidden, self._members, self._confirmations = tuple(hidden_names), members, tuple(confirmations)
        self._pack_hash = km.sha256_hex(km.canonical_json(json.loads(json.dumps(pack, default=str))))
        self._lock = threading.Lock()
        self._memo: dict[tuple[Any, ...], ae.Catalogue] = {}

    def empty(self, hidden: Sequence[str] | None = None) -> ae.Catalogue:
        return self._catalogue(_empty_model(self._service), None, hidden=hidden)

    def _catalogue(self, model: mg.Model, fingerprint: str | None, pending: Collection[str] | Mapping[str, str] = (),
                   hidden: Sequence[str] | None = None, checked_at: str = "", generated: Sequence[Any] = (),
                   group_words: Mapping[str, Sequence[str]] | None = None, kept_paths: Sequence[tuple[str, str]] = (),
                   pack: Mapping[str, Any] | None = None, waiting_groups: Sequence[tuple[str, str]] = (),
                   stored_values: Mapping[str, Any] | None = None, entries: Sequence[Any] = (),
                   source_columns: Sequence[tuple[str, str]] = ()) -> ae.Catalogue:
        return build_catalogue(source_columns=source_columns, config_service=self._service, pack=self._pack if pack is None else pack, model=model, source_id=self._source_id,
                               connector=self._connector, gate=self._gate, hidden_names=self._hidden if hidden is None else hidden,
                               members=self._members, audit=self._audit, fingerprint=fingerprint, pending_fields=pending,
                               proof_checked_at=checked_at, generated=generated, group_words=group_words, kept_paths=kept_paths,
                               waiting_groups=waiting_groups, stored_values=stored_values, entries=entries,
                               values_withheld=lambda: vs.waiting(self._store))

    def _read_at(self, generation: int, reader: Any) -> str:
        """When this source was last read for the generation (ISO); "" when the generation does not say."""
        from autorag.engine import knowledge_build as kb  # late import, see __call__

        try:
            if not (self._store.gen_dir(generation) / kb.READ_TIMES_FILE).exists():
                return ""
            return str(json.loads(reader.read_file(kb.READ_TIMES_FILE).decode("utf-8")).get(self._source_id) or "")
        except Exception:
            return ""

    def _values(self, generation: int, reader: Any) -> Mapping[str, Any] | None:
        """This source's value store of the generation; none, or unreadable: every column is read live."""
        try:
            if not (self._store.gen_dir(generation) / vs.VALUES_FILE).exists():
                return None
            return vs.load(self._store, reader.read_file(vs.VALUES_FILE)).get(self._source_id)
        except Exception:
            return None

    def hidden_now(self, generation: int) -> tuple[str, ...] | None:
        """The hidden names in force for `generation` (sorted, with the start list); None when they can not be read."""
        from autorag.engine import knowledge_build as kb  # late import, see __call__

        try:
            read = self._hidden_reader(generation) if self._hidden_reader is not None else kb.read_hidden_names(self._store, generation)
            return tuple(sorted({*self._hidden, *(str(n) for n in read)}))
        except Exception:
            return None

    def __call__(self, generation: int) -> ae.Catalogue:
        metric_ids = tuple(self._service.load().get(_METRICS_KEY) or ())
        hidden = self.hidden_now(generation)
        if hidden is None:  # the hide list can not be read: no model, so no number (fail closed); never memoised
            return self.empty()
        key = (generation, self._pack_hash, metric_ids, hidden)
        with self._lock:
            found = self._memo.get(key)
        if found is not None:
            return found
        from autorag.engine import knowledge_build as kb  # late import: the build module imports the factory's neighbours
        from autorag.engine import knowledge_layer as kl
        from autorag.engine import source_review as sr

        with self._store.reader_for(generation) as reader:
            items = reader.read_items()
            stored_values = self._values(generation, reader)
            read_at = self._read_at(generation, reader)
        # the model is only READ from the generation (the layer written at publish); calculated here just for an older
        # generation, another program or settings, or confirmations passed in by a tool
        fits_key = {"config_service": self._service, "pack": self._pack, "hidden": hidden, "confirm_groups": self._confirm_groups}
        build = None if self._confirmations else kl.read(self._store, generation, self._source_id, **fits_key)
        if build is None:
            build = kl.compute(self._store, generation, self._source_id, confirmations=self._confirmations, **fits_key)
        if build is None:
            catalogue = self.empty(hidden)
        else:
            structure = kb.read_structure(self._store, generation, self._source_id)
            pack = kl._effective_pack(self._pack, structure, self._service)  # noqa: SLF001
            columns = () if structure is None else tuple(
                (am.physical_name(structure.dialect, t.schema_name, t.name), c.name) for t in structure.tables for c in t.columns)
            accepted = sr.accepted(items, self._source_id)
            review = sr.read_reviews(self._store, generation).get(self._source_id) or {}
            proof = kb.read_proof(self._store, generation)
            measured = proof.measured_on if proof is not None and isinstance(proof.measured_on, Mapping) else {}
            catalogue = self._catalogue(build.model, build.fingerprint, sr.pending_places(review, accepted), hidden=hidden,
                                        checked_at=str(measured.get("at", "") or ""), generated=build.generated,
                                        group_words=build.group_words, kept_paths=build.kept_paths,
                                        waiting_groups=build.waiting_groups, pack=pack, stored_values=stored_values,
                                        entries=build.entries, source_columns=columns)
            protected = [(e.table, e.column, tuple(n[0] for n in e.names)) for e in build.entries
                         if e.role == gm.R_PERSONAL and not any(ready for _, ready in e.operations)]
            listed = {(e.table, e.column) for e in build.entries}
            snapshot = kb.read_structure(self._store, generation, self._source_id)
            reach_tags = {str(r) for r in self._service.engine_setting("column_tags", "contact_data")}
            secrets = tuple(str(t) for key in ("secret_name_tokens", "secret_whole_tokens")
                            for t in self._service.engine_setting("sensitive_floor", key))
            for table in snapshot.tables:
                plan = am.physical_name(snapshot.dialect, table.schema_name, table.name)
                # of the columns hidden at the scan, only those about a person are "protected information"; a secret stays unknown
                protected += [(plan, c.name, ()) for c in table.columns if c.sensitive and (plan, c.name) not in listed
                              and (re.sub(r"_\d+$", "", c.sensitive_reason or "") in reach_tags
                                   or (c.sensitive_reason == "name" and not any(
                                       w.casefold().startswith(secrets) for w in gm.words_of(c.name))))]
            # an amount about persons the admin opened: its totals only over groups of enough persons
            opened = {(e.table, e.column) for e in build.entries if e.role == gm.R_PERSONAL
                      and any(ready and op in (gm.OP_SUM, gm.OP_AVG, gm.OP_MIN, gm.OP_MAX) for op, ready in e.operations)}
            keys = {am.physical_name(snapshot.dialect, t.schema_name, t.name): t for t in snapshot.tables}
            amounts = []
            for plan, column in opened:
                t = keys[plan]
                links = [k.child_column for k in build.model.links if k.child_table == plan and k.accepted]
                key = links[0] if links else t.primary_key[0] if len(t.primary_key) == 1 else "*"
                amounts.append((plan, column, key))
            catalogue = dataclasses.replace(catalogue, layer=build.layer, protected=tuple(dict.fromkeys(protected)),
                                            person_amounts=tuple(amounts),
                                            confirmable=frozenset(
                frozenset((s.child, s.parent)) for s in build.link_states
                if s.state == am.L_UNCONFIRMED or (s.state == am.L_WAITING and s.can_accept)))
        catalogue = dataclasses.replace(catalogue, read_at=read_at)
        with self._lock:
            self._memo = {k: v for k, v in self._memo.items() if k[0] == generation}  # older generations are never asked again
            self._memo[key] = catalogue
        return catalogue


def _with_topic(models: Callable[[int], ae.Catalogue], store: KnowledgeStore) -> Callable[[int], ae.Catalogue]:
    """A generation that holds a topic table: its catalogue also says what is proven in it."""
    held: dict[int, Any] = {}

    def catalogue_for(generation: int) -> ae.Catalogue:
        catalogue = models(generation)
        path = store.gen_dir(generation) / topic_answers.FACTS_NAME
        if not path.is_file():
            return catalogue
        if generation not in held:
            held.clear()
            held[generation] = topic_answers.facts(path)
        return dataclasses.replace(catalogue, topic=held[generation])

    return catalogue_for


def build_engine(*, config_service: ConfigService, pack: Mapping[str, Any], source_id: str, store: KnowledgeStore,
                 connector: ReadOnlySqlConnector, egress: EgressGuard, audit: AuditStore, gate: pg.PolicyGate,
                 entrypoint: rc.AnswerEntrypoint, model: mg.Model | None = None, hidden_names: Sequence[str] = (),
                 members: Sequence[tuple[str, str]] | None = None, confirmations: Sequence[am.Confirmation] = (),
                 today: Callable[[], _dt.date] = _dt.date.today,
                 hidden_names_reader: Callable[[int], Collection[str]] | None = None,
                 confirm_groups: bool = False) -> ae.AnswerEngine:
    """`model` given (tests, tools): that model for every answer. Left out (the app): the model of each published generation."""
    # M1c: a connector that fails its read-only probe never answers
    status = connector.test_connection()
    if not status.ok:
        raise ConnectorSecurityError(status.message)
    per_generation: GenerationModels | None = None
    if model is not None:
        catalogue = build_catalogue(config_service=config_service, pack=pack, model=model, source_id=source_id, connector=connector,
                                    gate=gate, hidden_names=hidden_names, members=members, audit=audit)
    else:
        per_generation = GenerationModels(config_service=config_service, pack=pack, source_id=source_id, store=store,
                                          connector=connector, gate=gate, audit=audit, hidden_names=hidden_names, members=members,
                                          confirmations=confirmations, hidden_names_reader=hidden_names_reader,
                                          confirm_groups=confirm_groups)
        catalogue = per_generation.empty()
    catalogue_for = per_generation
    if per_generation is not None:
        catalogue_for = _with_topic(per_generation, store)
    live: Callable[[], Collection[str]] | None = None
    if per_generation is not None:
        models = per_generation

        def _live() -> Collection[str]:  # B3: the hidden names in force now, for every refusal text (one place in the engine)
            generation = store.active_generation()
            if generation is None:
                return tuple(hidden_names)
            names = models.hidden_now(generation)
            if names is None:
                raise RuntimeError(_HIDDEN_UNREADABLE)
            return names
        live = _live
    return ae.AnswerEngine(gate=gate, cache=pg.AnswerCache(), entrypoint=entrypoint, store=store, connector=connector, egress=egress,
                           audit=audit, config=config_service.load(), catalogue=catalogue, today=today,
                           catalogue_for=catalogue_for, config_service=config_service, hidden_names_reader=live)
