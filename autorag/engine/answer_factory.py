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

_MASK_KEY = "privacy.mask_customer_data"
_METRICS_KEY = "answer.metric_ids"
_KPI_KIND = "kpi"
_MEMBER_ALIAS = "member_value"


def make_gate(config_service: ConfigService, policy_source: pg.PolicySource) -> pg.PolicyGate:
    """The policy gate; the mask setting is a reader, so a saved change applies to the next answer without a restart."""
    config = config_service.load()
    return pg.PolicyGate(policy_source, sensitive=build_policy(config, config_service),
                         mask_customer_data=lambda: bool(config_service.load().get(_MASK_KEY)))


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


def list_members(connector: ReadOnlySqlConnector, model: mg.Model) -> tuple[tuple[str, str], ...]:
    """(dimension id, member value) for every distinct non-empty value, read through the read-only connector (its guard,
    audit and egress apply)."""
    found: list[tuple[str, str]] = []
    for dim in model.dimensions:
        query = exp.select(exp.alias_(exp.column(dim.column), _MEMBER_ALIAS)).distinct().from_(dim.table)
        rows = connector.execute_query(query.sql(dialect=connector.dialect))
        values = sorted({str(row[_MEMBER_ALIAS]).strip() for row in rows if row.get(_MEMBER_ALIAS) is not None} - {""})
        found += [(dim.id, value) for value in values]
    return tuple(found)


def build_catalogue(*, config_service: ConfigService, pack: Mapping[str, Any], model: mg.Model, source_id: str,
                    connector: ReadOnlySqlConnector, hidden_names: Sequence[str] = (),
                    members: Sequence[tuple[str, str]] | None = None) -> ae.Catalogue:
    metric_ids = tuple(config_service.load().get(_METRICS_KEY) or ())
    metrics = mb.load_metrics(pack, metric_ids)
    known = tuple(members) if members is not None else list_members(connector, model)
    head = pack.get("pack", {}) or {}
    return ae.Catalogue(
        metrics=metrics, model=model, parameters=mb.load_parameters(pack), pack_id=str(head.get("id", "")),
        pack_version=str(head.get("version", "")), source_id=source_id,
        dimension_values=tuple(dict.fromkeys(value for _, value in known)),
        glossary_terms=glossary_terms(pack, metric_ids), hidden_names=tuple(hidden_names), members=known,
    )


def build_engine(*, config_service: ConfigService, pack: Mapping[str, Any], model: mg.Model, source_id: str, store: KnowledgeStore,
                 connector: ReadOnlySqlConnector, egress: EgressGuard, audit: AuditStore, gate: pg.PolicyGate,
                 entrypoint: rc.AnswerEntrypoint, hidden_names: Sequence[str] = (),
                 members: Sequence[tuple[str, str]] | None = None,
                 today: Callable[[], _dt.date] = _dt.date.today) -> ae.AnswerEngine:
    catalogue = build_catalogue(config_service=config_service, pack=pack, model=model, source_id=source_id, connector=connector,
                                hidden_names=hidden_names, members=members)
    return ae.AnswerEngine(gate=gate, cache=pg.AnswerCache(), entrypoint=entrypoint, store=store, connector=connector, egress=egress,
                           audit=audit, config=config_service.load(), catalogue=catalogue, today=today)
