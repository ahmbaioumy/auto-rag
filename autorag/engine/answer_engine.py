"""G4 answer engine: authorize, retrieve / query, verify, recheck, release. Every outcome is audited.

G5 SEAM: the `AnswerEntrypoint` (generation pin, watermarks, freshness) is consumed through the G5 types only; its
implementation is wired after the G5 merge. Refusals carry catalogue ids; admin records name things and types, never values.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Collection, Mapping, Sequence

from autorag.engine import answer_router as ar
from autorag.engine import answer_verifier as av
from autorag.engine import knowledge_resolve as kr
from autorag.engine import language
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine import refresh_contract as rc
from autorag.engine import text_route as tr
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService, EngineConfig, get_message
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore
from autorag.engine.sensitive import build_policy
from autorag.engine.sql_connector import ReadOnlySqlConnector

MSG_NOTHING_FOUND = "MSG-KNW-01"
MSG_UNKNOWN_WORD = "MSG-SEM-09"  # {words}
MSG_BREAKDOWN = "MSG-SEM-10"
_SCOPE, _NO_FILTERS, _ALL_DATES, _DEFAULT_PERIOD = "MSG-SEM-11", "MSG-SEM-12", "MSG-SEM-13", "MSG-SEM-14"
_ADMIN_PARAMETER = "MSG-SEM-07-ADMIN"
_ADMIN_TYPE = "MSG-SEM-08-ADMIN"
# refusal ids whose catalogue text takes no field
_PLAIN = frozenset({"MSG-ACC-01", "MSG-ACC-02", "MSG-SEM-01", "MSG-SEM-02", "MSG-SEM-05", "MSG-SEM-07", "MSG-SEM-08", MSG_BREAKDOWN})
_RELEASED, _REFUSED, _FAILED = "answer_released", "answer_refused", "answer_failed"
_AUDIT_RULE = "CORE-MIX-01"
# Q26b: the words that ask for the newest data, and the grouping words, come from the one language file (language.py).


@dataclass(frozen=True)
class Catalogue:
    metrics: tuple[mb.MetricSpec, ...]
    model: mg.Model
    parameters: Mapping[str, object]
    pack_id: str
    pack_version: str
    source_id: str
    dimension_values: tuple[str, ...] = ()  # known member names, so an unapplied filter in a question is noticed
    glossary_terms: tuple[str, ...] = ()  # pack glossary terms and their English synonyms: words the question may use
    hidden_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class Answer:
    kind: str
    text: str = ""
    message_id: str | None = None
    message: str = ""  # the catalogue text shown to the user
    evidence: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    admin_record: Mapping[str, str] = field(default_factory=dict)
    admin_message: str = ""  # the catalogue text of the admin record
    filters: tuple[tuple[str, str], ...] | None = None  # set on every released data answer: the filters the query applied
    period: tuple[str, str] | None = None  # the half-open period the query applied (None = all dates)
    period_default: bool = False  # the app chose that period itself (a default), the user did not ask for it
    scope: str = ""  # the catalogue sentence that states them
    refused_words: tuple[str, ...] = ()  # the words MSG-SEM-09 names (masked in the audit record)


def _scope(out: Answer) -> str:
    """Every data answer states the filters and the period it used."""
    filters = ", ".join(f"{k} = {v}" for k, v in (out.filters or ())) or get_message(_NO_FILTERS)
    if out.period:
        start, end = (_dt.date.fromisoformat(d) for d in out.period)
        period = f"{start.isoformat()} - {(end - _dt.timedelta(days=1)).isoformat()}"
        if out.period_default:  # never say "all dates" or hide that the app chose the period
            period = get_message(_DEFAULT_PERIOD, period=period)
    else:
        period = get_message(_ALL_DATES)
    return get_message(_SCOPE, filters=filters, period=period)


class _Stop(Exception):
    def __init__(self, answer: Answer) -> None:
        super().__init__(answer.message_id)
        self.answer = answer


class _Items:
    def __init__(self, items: Sequence[Any]) -> None:
        self._items = list(items)

    def read_items(self) -> list[Any]:
        return list(self._items)


Draft = Callable[[str, Sequence[av.ClaimRecord], Sequence[tr.Passage]], str]


class AnswerEngine:
    def __init__(self, *, gate: pg.PolicyGate, cache: pg.AnswerCache, entrypoint: rc.AnswerEntrypoint, store: KnowledgeStore,
                 connector: ReadOnlySqlConnector, egress: EgressGuard, audit: AuditStore, config: EngineConfig,
                 catalogue: Catalogue, router: ar.RouterSettings | None = None, search_ignore_words: Collection[str] | None = None,
                 today: Callable[[], _dt.date] = _dt.date.today, clock: Callable[[], float] = time.monotonic) -> None:
        self._gate, self._cache, self._entry = gate, cache, entrypoint
        self._store, self._connector, self._egress, self._audit = store, connector, egress, audit
        self._config, self._catalogue = config, catalogue
        self._router = router or ar.RouterSettings.from_config(config)
        self._ignore = tuple(config.get("answer.search_ignore_words") if search_ignore_words is None else search_ignore_words)
        self._today, self._clock = today, clock
        service = ConfigService()
        self._sensitive = build_policy(config, service)
        self._resolve = kr.ResolveSettings.from_config(service)
        self._port = int(service.engine_setting("audit", "sentinel_no_port"))
        language.load()  # start check: a missing or broken language file stops here with a clear message, never an empty list

    def answer(self, question: str, principal_id: str, *, period: tuple[_dt.date, _dt.date] | None = None,
               filters: tuple[mg.Filter, ...] = (), draft: Draft | None = None, default_period: bool = False) -> Answer:
        """`default_period`: the period was chosen by the app, not asked for; the answer says so."""
        try:
            self._egress.ensure_healthy()
            out = self._answer(question, principal_id, period, filters, draft, default_period and period is not None)
        except _Stop as stop:
            out = stop.answer
        except Exception as error:
            self._record_failure(principal_id, error)  # a connector, egress or store failure is written down, then still raised
            raise
        out = self._worded(out)
        self._record(principal_id, out)
        return out

    @staticmethod
    def _worded(out: Answer) -> Answer:
        if not out.message and out.message_id in _PLAIN:
            out = replace(out, message=get_message(out.message_id))
        if out.filters is not None:
            out = replace(out, scope=_scope(out))
        if out.admin_record:
            fields = {k: v for k, v in out.admin_record.items() if k != "message_id"}
            out = replace(out, admin_message=get_message(out.admin_record["message_id"], **fields))
        return out

    # ---- steps -------------------------------------------------------------------

    def _route(self, question: str, identifiers: Sequence[str]) -> ar.Route:
        cat = self._catalogue
        route = ar.route(question, metrics=cat.metrics, parameters=cat.parameters, identifiers=identifiers, settings=self._router)
        if route.kind != ar.REFUSAL:
            return route
        record: dict[str, str] = {}
        if route.refused_name is not None:
            record = {"message_id": _ADMIN_PARAMETER, "parameter_name": route.refused_name, "pack_id": cat.pack_id,
                      "pack_version": cat.pack_version}
        raise _Stop(Answer(ar.REFUSAL, message_id=route.message_id, admin_record=record))

    def _answer(self, question: str, principal_id: str, period: tuple[_dt.date, _dt.date] | None,
                filters: tuple[mg.Filter, ...], draft: Draft | None, default_period: bool) -> Answer:
        self._route(question, ())  # language and parameter refusals need no read at all
        span = (period[0].isoformat(), period[1].isoformat()) if period else None
        applied = {f.dimension: f.value for f in filters}
        # G5 SEAM: authorize first; the handoff carries the principal, the pinned generation and the cache identity. The key also
        # holds period, filters and today's date (a definition can expire overnight).
        keyed = json.dumps([question, span, applied, default_period, self._today().isoformat()], ensure_ascii=False, sort_keys=True)
        handoff = self._entry.prepare(keyed, principal_id)
        with self._store.reader_for(handoff.pin.generation) as reader:
            items = reader.read_items()
        passages, items = self._permitted_passages(items, principal_id)
        route = self._route(question, [p.passage_id for p in passages])
        builds = self._plans(route, question, principal_id, period, span, filters, applied)
        found = self._passages(route, question, principal_id, passages, items)
        resources = tuple(dict.fromkeys([r for _, built in builds for r in built.resources] + [p.resource for p in found]))
        if not resources or not self._gate.check(principal_id, resources).allowed:
            raise _Stop(Answer(route.kind, message_id=pg.MSG_DENIED if builds else MSG_NOTHING_FOUND))
        latest = language.load().asks_for_latest(question)
        bypasses = self._config.get("conversation.latest_bypasses_cache")
        if draft is None:
            hit = pg.cached(self._gate, self._cache, handoff, resources, latest=latest, latest_bypasses=bypasses)
            if hit is not None:
                self._recheck(route, handoff)
                return hit
        stale = self._stale(handoff)
        if stale is not None:
            raise _Stop(Answer(route.kind, message_id=stale))
        claims = self._claims(builds, span, applied)
        out = self._verified(route, claims, builds, found, draft)
        if builds:  # a data answer always states the filters and the period the query used
            out = replace(out, filters=tuple(sorted((k, str(v)) for k, v in applied.items())), period=span, period_default=default_period)
        self._recheck(route, handoff)
        if draft is not None:  # a model-worded answer is never stored
            latest, bypasses = True, True
        # G5 SEAM: masking. Before release, the shared G5 check refuses (MSG-PRV-01) when any hidden or masked column VALUE is in the
        # text, labels, evidence ids, citations or filenames. Not wired yet.
        released = pg.release(self._gate, self._cache, handoff, resources, out, latest=latest, latest_bypasses=bypasses)
        self._egress.ensure_healthy()
        if released.message_id is not None:
            raise _Stop(Answer(route.kind, message_id=released.message_id))
        return released.response

    def _recheck(self, route: ar.Route, handoff: rc.AnswerHandoff) -> None:
        """G5 SEAM: the entrypoint's pre-release recheck. Any change since authorization releases nothing."""
        now, before = self._entry.recheck_before_release(handoff), handoff.authorization
        if not now.allowed or (now.acl_version, now.effective_role_scope) != (before.acl_version, before.effective_role_scope):
            raise _Stop(Answer(route.kind, message_id=pg.MSG_CHANGED))

    @staticmethod
    def _stale(handoff: rc.AnswerHandoff) -> str | None:
        """Freshness decisions are G5's; a refused or missing one stops before any data is read."""
        if not handoff.freshness or any(r.decision is rc.FreshnessDecision.REFUSE for _, r in handoff.freshness):
            return next((r.message_id for _, r in handoff.freshness if r.message_id), pg.MSG_DENIED)
        return None

    def _permitted_passages(self, items: Sequence[Any], principal_id: str) -> tuple[list[tr.Passage], list[Any]]:
        """Saved items with text and an access path, permission filtered before anything looks at their words."""
        usable = [i for i in items if i.content.get("text") and i.content.get("resource")]
        allowed = set(self._gate.permitted(principal_id, [str(i.content["resource"]) for i in usable], surface=pg.Surface.INDEX))
        kept = [i for i in usable if i.content["resource"] in allowed]
        return [tr.Passage(i.item_id, str(i.content["resource"]), str(i.content["text"])) for i in kept], kept

    def _passages(self, route: ar.Route, question: str, principal_id: str, passages: Sequence[tr.Passage],
                  items: Sequence[Any]) -> list[tr.Passage]:
        if route.kind == ar.METRIC:
            return []
        hidden = self._catalogue.hidden_names
        reader, winners = _Items(items), set()
        for item in items:
            out = kr.resolve(item.subject, dict(item.scope), self._today(), reader, self._resolve)
            if out.status == kr.STATUS_RESOLVED:
                winners.update(out.winner_ids)
            elif re.search(rf"(?<!\w){re.escape(item.subject)}(?!\w)", question, re.IGNORECASE):
                # G5 SEAM: masking. This cleans the resolver wording afterwards; replace with the shared build-from-allowed-fields function.
                words = self._gate.mask_output(kr.render_message(out, hidden_names=hidden), hidden_names=hidden)
                raise _Stop(Answer(route.kind, message_id=out.message_id, message=words))
        current = [p for p in passages if p.passage_id in winners]
        if route.identifiers:
            found = tr.lookup(route.identifiers, current, self._gate, principal_id, hidden_names=hidden)
        else:
            found = tr.search(question, current, self._gate, principal_id, ignore_words=self._ignore,
                              limit=self._config.get("retrieval.final_top_k"), hidden_names=hidden)
        if not found:
            raise _Stop(Answer(route.kind, message_id=MSG_NOTHING_FOUND))
        return found

    def _plans(self, route: ar.Route, question: str, principal_id: str, period: tuple[_dt.date, _dt.date] | None,
               span: tuple[str, str] | None, filters: tuple[mg.Filter, ...],
               applied: Mapping[str, str]) -> list[tuple[mb.MetricSpec, mb.Built]]:
        """Plan every asked measure before any data is read. A period or filter the question states but the plan would not
        apply is refused, never silently dropped."""
        if not route.metrics:
            return []
        cat = self._catalogue
        specs = [m for m in cat.metrics if m.metric_id in route.metrics]
        names = [alias for m in specs for alias in m.aliases]
        if language.load().asks_for_breakdown(question):
            raise _Stop(Answer(route.kind, message_id=MSG_BREAKDOWN))  # grouped answers are not built in G4
        if not av.qualifiers_ok(
            question, period=span, filters=tuple(applied.items()), known_values=cat.dimension_values, names=names,
        ):
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
        left = self._unexplained(question, route)
        if left:  # a word nothing accounts for may be a filter: never answer as if it were not there
            shown = language.load().show_words(left, self._sensitive.mask_text)
            raise _Stop(Answer(route.kind, message_id=MSG_UNKNOWN_WORD, message=get_message(MSG_UNKNOWN_WORD, words=shown),
                               refused_words=tuple(left)))
        if any(str(f.value) not in cat.dimension_values for f in filters):
            # a filter on a value the catalogue does not list exactly (or a catalogue that lists none) can not be confirmed: refuse,
            # never answer without it
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
        source = cat.source_id
        builds = []
        for spec in sorted(specs, key=lambda m: route.metrics.index(m.metric_id)):
            built = mb.build(
                spec, cat.model, declared=cat.parameters, overrides=route.parameters, period=period, filters=filters,
                source_id=source, row_filter=lambda table: self._gate.row_filter(principal_id, f"{source}/{table.replace('.', '/')}"),
            )
            if not built.decision.allowed:
                details = dict(built.decision.details)
                if built.decision.message_id == mg.MSG_UNKNOWN_TYPE:
                    details = {"message_id": _ADMIN_TYPE, **details}
                raise _Stop(Answer(route.kind, message_id=built.decision.message_id, message=built.decision.message,
                                   admin_record=details))
            builds.append((spec, built))
        return builds

    def _unexplained(self, question: str, route: ar.Route) -> list[str]:
        """Words of the question that are no metric name, glossary term/synonym, listed filter value, dimension, parameter, document
        word, period word or filler word."""
        cat, lang = self._catalogue, language.load()
        phrases = [alias for m in cat.metrics for alias in m.aliases] + list(cat.glossary_terms) + list(cat.dimension_values)
        phrases += [d.id for d in cat.model.dimensions] + [m.id for m in cat.model.measures] + list(cat.parameters) + list(route.identifiers)
        words = (*lang.filler_words, *lang.document_words, *lang.latest_words, *self._router.text_cue_words, *self._router.exclusion_words, *self._ignore)
        return language.unexplained_words(question, phrases=phrases, words=words, explained=av.is_period_word)

    def _claims(self, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], span: tuple[str, str] | None,
                applied: Mapping[str, str]) -> list[av.ClaimRecord]:
        claims: list[av.ClaimRecord] = []
        for spec, built in builds:
            rows = self._connector.execute_query(built.decision.sql(self._connector.dialect))
            claims += av.bind(rows, metric_id=spec.metric_id, unit=spec.unit, filters=applied, period=span,
                              certificate_id=built.certificate["certificate_id"])
        return claims

    def _verified(self, route: ar.Route, claims: list[av.ClaimRecord], builds: Sequence[tuple[mb.MetricSpec, mb.Built]],
                  found: Sequence[tr.Passage], draft: Draft | None) -> Answer:
        # G5 SEAM: masking. Text, labels, ids and citations must be built field by field from allowed columns (shared G5 function).
        settings = av.VerifierSettings.from_config(self._config)
        parts = [av.render(claims, settings)] if claims else []
        parts += [f"{p.text} [{p.passage_id}]" for p in found]
        rendered = "\n".join(parts)
        text = draft(rendered, claims, found) if draft else rendered
        outcome = av.verify(
            text, claims, settings=settings, sensitive=self._sensitive, clock=self._clock,
            citations=[av.Citation(p.passage_id, p.text) for p in found], sources={p.passage_id: p.text for p in found},
            restricted_values=self._catalogue.hidden_names, known_values=self._catalogue.dimension_values,
        )
        if not outcome.ok:
            raise _Stop(Answer(route.kind, message_id=outcome.message_id))
        labels = tuple(dict.fromkeys(note for _, built in builds for note in built.decision.notes))
        evidence = tuple(p.passage_id for p in found) + tuple(c.plan_certificate_id for c in claims)
        return replace(Answer(route.kind), text=text, evidence=evidence, labels=labels)

    def _record(self, principal_id: str, out: Answer) -> None:
        """An audit failure raises, so nothing is returned unrecorded."""
        self._write(_REFUSED if out.message_id else _RELEASED,
                    {"principal": principal_id, "route": out.kind, "message_id": out.message_id,
                     "admin_record": dict(out.admin_record), "evidence_count": len(out.evidence),
                     "refused_words": [self._sensitive.mask_text(w) for w in out.refused_words[: language.load().max_shown]]})

    def _record_failure(self, principal_id: str, error: Exception) -> None:
        """The error TYPE only: its text can carry SQL or values. Nothing was released."""
        self._write(_FAILED, {"principal": principal_id, "error_type": type(error).__name__, "released": False})

    def _write(self, kind: str, details: dict[str, object]) -> None:
        self._audit.record_event(
            kind=kind, rule_id=_AUDIT_RULE, pid=os.getpid(), protocol="SQLITE" if self._connector.dialect == "sqlite" else "TDS",
            remote_ip=str(self._config.get("network.engine_host")), remote_port=self._port, details=details,
        )
