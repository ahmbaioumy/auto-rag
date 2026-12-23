"""G4 answer factory: builds the answer engine from the config service, the installed pack, the physical model and the store
(finding 6). Nothing here is a hard-coded value: the metrics come from `answer.metric_ids`, the mask setting is read through the
config service on every answer, the glossary and parameters come from the pack, and the member names come from the data.

G5 SEAM: the entrypoint is passed in; with the G5 merge it becomes the real refresh entrypoint (see WO-G4-QA-STAMP "after G5 merge").
"""

from __future__ import annotations

import datetime as _dt
from typing import Any, Callable, Collection, Mapping, Sequence

from sqlglot import expressions as exp

from autorag.engine import answer_engine as ae
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine import refresh_contract as rc
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore
from autorag.engine.sensitive import build_policy
from autorag.engine.sql_connector import ReadOnlySqlConnector

_METRICS_KEY = "answer.metric_ids"
_KPI_KIND = "kpi"
_DIMENSION_KIND = "dimension"
_MEMBER_ALIAS = "member_value"
_SEPARATOR = "/"  # resource paths: source/schema/table/column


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


def list_members(connector: ReadOnlySqlConnector, model: mg.Model, *, gate: pg.PolicyGate, principal_id: str, source_id: str,
                 hidden_names: Collection[str] = ()) -> tuple[tuple[str, str], ...]:
    """(dimension id, member value) that ONE principal may see (top PM ruling, major 3):
    - a dimension column the principal may not read (no grant, DENY, a secret or customer-data tag on it or above it) is never read;
    - the principal's row rule is applied, so a value only on rows the principal may not see is not listed;
    - identifiers are quoted by the G3 plan functions (`metric_guards._table_node` / `_quote_reserved`), SQL Server gets its
      Unicode literals the same way as a plan (`Decision.sql`), and the query goes through the read-only connector and its guard;
    - a hidden name is never listed.
    Called per principal (Catalogue.member_reader), so a member list is never shared between users with different rights."""
    found: list[tuple[str, str]] = []
    for dim in model.dimensions:
        table_path = _SEPARATOR.join((*((source_id,) if source_id else ()), *dim.table.split(".")))
        if not gate.check(principal_id, (table_path + _SEPARATOR + dim.column,)).allowed:
            continue  # hidden or denied column: not read at all
        rows = gate.row_filter(principal_id, table_path)
        if pg.lets_no_row(rows):
            continue
        query = exp.select(exp.alias_(exp.column(exp.to_identifier(dim.column)), _MEMBER_ALIAS)).distinct().from_(mg._table_node(dim.table))
        if rows is not None:
            query = query.where(rows.copy())
        plan = mg.Decision(True, plan=mg._quote_reserved(query), columns=(_MEMBER_ALIAS,))
        result = connector.execute_query(plan.sql(connector.dialect))
        values = {str(row[_MEMBER_ALIAS]).strip() for row in result if row.get(_MEMBER_ALIAS) is not None} - {""}
        visible = sorted(v for v in values if not hidden_names or pg.PolicyGate.redact_names(v, hidden_names) == v)
        found += [(dim.id, value) for value in visible]
    return tuple(found)


def build_catalogue(*, config_service: ConfigService, pack: Mapping[str, Any], model: mg.Model, source_id: str,
                    connector: ReadOnlySqlConnector, gate: pg.PolicyGate, hidden_names: Sequence[str] = (),
                    members: Sequence[tuple[str, str]] | None = None) -> ae.Catalogue:
    """`members` (fixed, the same for every user) only for tests and tools; the app leaves it out and the members are read per
    principal on every answer."""
    answerable = mb.resolve_metric_ids(pack, tuple(config_service.load().get(_METRICS_KEY) or ()))  # setting overrides, else the pack's list
    metric_ids = answerable.ids
    metrics = mb.load_metrics(pack, metric_ids)
    known = tuple(members) if members is not None else ()
    hidden = tuple(hidden_names)

    def reader(principal_id: str) -> tuple[tuple[str, str], ...]:
        return list_members(connector, model, gate=gate, principal_id=principal_id, source_id=source_id, hidden_names=hidden)

    head = pack.get("pack", {}) or {}
    return ae.Catalogue(
        metrics=metrics, model=model, parameters=mb.load_parameters(pack), pack_id=str(head.get("id", "")),
        pack_version=str(head.get("version", "")), source_id=source_id,
        dimension_values=tuple(dict.fromkeys(value for _, value in known)),
        glossary_terms=glossary_terms(pack, metric_ids), dimension_words=dimension_terms(pack), dimension_aliases=dimension_aliases(pack),
        hidden_names=hidden, members=known,
        member_reader=None if members is not None else reader, admin_notices=answerable.notices,
    )


def build_engine(*, config_service: ConfigService, pack: Mapping[str, Any], model: mg.Model, source_id: str, store: KnowledgeStore,
                 connector: ReadOnlySqlConnector, egress: EgressGuard, audit: AuditStore, gate: pg.PolicyGate,
                 entrypoint: rc.AnswerEntrypoint, hidden_names: Sequence[str] = (),
                 members: Sequence[tuple[str, str]] | None = None,
                 today: Callable[[], _dt.date] = _dt.date.today) -> ae.AnswerEngine:
    catalogue = build_catalogue(config_service=config_service, pack=pack, model=model, source_id=source_id, connector=connector,
                                gate=gate, hidden_names=hidden_names, members=members)
    return ae.AnswerEngine(gate=gate, cache=pg.AnswerCache(), entrypoint=entrypoint, store=store, connector=connector, egress=egress,
                           audit=audit, config=config_service.load(), catalogue=catalogue, today=today)
