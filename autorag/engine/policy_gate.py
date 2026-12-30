"""G4 pre-retrieval PolicyGate and epoch-bound answer cache (ACCESS_CONTRACT sections 2-3, REUSE_MAP component 3).

Default deny; a DENY on any ancestor beats every child ALLOW; row predicates are ALLOW EXCEPT DENY with fail-safe NULL handling;
D26 `secret` columns are never readable and `contact_data` columns only in a code-rendered result table. Every answer is checked
before retrieval or cache access and again before release. The policy itself is read from a `PolicySource`; this module stores none.
"""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import json
from dataclasses import dataclass
from typing import Any, Callable, Collection, Mapping, Protocol, Sequence

from sqlglot import exp

from autorag.engine import knowledge_model as km
from autorag.engine import formula_ast
from autorag.engine import refresh_contract as rc
from autorag.engine.config import ConfigError, get_message
from autorag.engine.sensitive import SensitivePolicy

MSG_DENIED = "MSG-ACC-01"
MSG_CHANGED = "MSG-ACC-02"  # permissions changed in flight
_HIDDEN_LABEL = "MSG-KRP-HIDDEN-FIELD"
_SEPARATOR = "/"
_ACTIVE = "active"
_SECRET = "secret"
_KNOWN_TAGS = frozenset({"public", "restricted", _SECRET})


class Effect(enum.Enum):
    ALLOW = "allow"
    DENY = "deny"


class Surface(enum.Enum):
    """Where a value is going. Only the code-rendered result table may carry contact data."""

    RESULT_TABLE = "result_table"
    CONTEXT = "context"
    CARD = "card"
    INDEX = "index"


@dataclass(frozen=True)
class Principal:
    principal_id: str
    roles: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    status: str = _ACTIVE

    @property
    def scope(self) -> tuple[str, ...]:
        return tuple(sorted({*self.roles, *self.groups}))


@dataclass(frozen=True)
class Rule:
    """A resource grant or denial. `resource` is a path: source/schema/table/column or folder/document."""

    role: str
    resource: str
    effect: Effect


@dataclass(frozen=True)
class Condition:
    column: str
    values: tuple[object, ...]


@dataclass(frozen=True)
class RowRule:
    """Rows of `table` matching all `conditions`; no condition means every row."""

    role: str
    table: str
    effect: Effect
    conditions: tuple[Condition, ...] = ()


@dataclass(frozen=True)
class PolicyState:
    acl_epoch: int
    principals: Mapping[str, Principal]
    rules: tuple[Rule, ...]
    row_rules: tuple[RowRule, ...]
    sensitivity: Mapping[str, str]  # column path -> D26 tag


class PolicySource(Protocol):
    def snapshot(self) -> PolicyState: ...


def _lineage(resource: str) -> tuple[str, ...]:
    """The resource and every ancestor; empty for a malformed path (which therefore matches no grant)."""
    parts = resource.split(_SEPARATOR)
    if not all(parts):
        return ()
    return tuple(_SEPARATOR.join(parts[: n + 1]) for n in range(len(parts)))


def _literal(value: object) -> exp.Expression | None:
    if isinstance(value, str):
        # a plain string for every dialect: the SQL Server plan turns a non-ASCII literal into N'...' (metric_guards._for_tsql);
        # an N'...' here would be a syntax error on SQLite (deep-read 30)
        return exp.Literal.string(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return exp.Literal.number(value)
    return None


def _never() -> exp.Expression:
    return exp.EQ(this=exp.Literal.number(1), expression=exp.Literal.number(0))


def _always() -> exp.Expression:
    return exp.EQ(this=exp.Literal.number(1), expression=exp.Literal.number(1))


def lets_every_row(row_filter: exp.Expression | None) -> bool:
    """True when the table has no row rule, or the principal's rule is "every row" (`1 = 1`)."""
    return row_filter is None or row_filter == _always()


def lets_no_row(row_filter: exp.Expression | None) -> bool:
    """True for the row filter of a principal who may see no row of the table at all (`1 = 0`)."""
    return row_filter is not None and row_filter == _never()


def _predicate(rule: RowRule) -> exp.Expression | None:
    """The rule's condition; None means every row."""
    parts: list[exp.Expression] = []
    for condition in rule.conditions:
        values = [_literal(v) for v in condition.values]
        if not values or any(v is None for v in values):
            return _never() if rule.effect is Effect.ALLOW else None
        parts.append(exp.In(this=exp.column(condition.column), expressions=values))
    return exp.and_(*parts) if parts else None


def _branch_predicate(condition: exp.Expression, branches: tuple[tuple[exp.Expression, int], ...], default: int, expected: int) -> exp.Expression:
    ifs = [exp.If(this=when, true=exp.Literal.number(then)) for when, then in ((condition, branches[0][1]), *branches[1:])]
    node = exp.Case(ifs=ifs, default=exp.Literal.number(default))
    return exp.EQ(this=node, expression=exp.Literal.number(expected))


class PolicyGate:
    """Implements the G5 `AccessChecker`."""

    def __init__(self, source: PolicySource, *, sensitive: SensitivePolicy, mask_enabled: bool | Callable[[], bool],
                 masked_tags: Collection[str] | None = None) -> None:
        """`mask_enabled` may be a function, so a saved change applies to the next answer."""
        self._source = source
        self._sensitive = sensitive
        self._mask_setting = mask_enabled
        if masked_tags is None:
            from autorag.engine.config import ConfigService
            try:
                masked_tags = ConfigService().engine_setting("policy_gate", "masked_tags")
            except ConfigError:
                masked_tags = ()
        self._masked_tags = frozenset(str(tag) for tag in masked_tags if str(tag))

    def masking(self) -> bool:
        setting = self._mask_setting
        return bool(setting() if callable(setting) else setting)

    @property
    def _mask(self) -> bool:
        return self.masking()

    def epoch(self) -> str:
        return str(self._source.snapshot().acl_epoch)

    @staticmethod
    def _principal(state: PolicyState, principal_id: str) -> Principal | None:
        found = state.principals.get(principal_id)
        return found if found is not None and found.status == _ACTIVE else None

    @staticmethod
    def _tags(state: PolicyState, resource: str) -> set[str]:
        """D26 tags on the resource and on every ancestor (a table or schema tag covers its columns)."""
        lineage = _lineage(resource) or (resource,)
        return {state.sensitivity[path] for path in lineage if path in state.sensitivity}

    def _allowed(self, state: PolicyState, principal: Principal, resource: str, surface: Surface) -> bool:
        lineage = _lineage(resource)
        tags = self._tags(state, resource)
        if any((tag not in _KNOWN_TAGS and tag not in self._masked_tags) or tag == _SECRET for tag in tags) or (tags & self._masked_tags and surface is not Surface.RESULT_TABLE):
            return False
        matching = [r for r in state.rules if r.role in principal.scope and r.resource in lineage]
        return any(r.effect is Effect.ALLOW for r in matching) and not any(r.effect is Effect.DENY for r in matching)

    def check(self, principal_id: str, resource_ids: Sequence[str], *, surface: Surface = Surface.CONTEXT) -> rc.AuthorizationSnapshot:
        state = self._source.snapshot()
        principal = self._principal(state, principal_id)
        allowed = principal is not None and bool(resource_ids) and all(self._allowed(state, principal, r, surface) for r in resource_ids)
        return rc.AuthorizationSnapshot(principal_id, principal.scope if principal else (), str(state.acl_epoch), allowed)

    def rights_mark(self, principal_id: str) -> str:
        """Changes when this person's roles, their roles' table and column rules, any row rule or a column tag changes; ""
        for nobody. Kept with what a person confirmed, never used to decide a right."""
        state = self._source.snapshot()
        principal = self._principal(state, principal_id)
        if principal is None:
            return ""
        seen = (sorted(principal.scope),
                sorted((r.role, r.resource, r.effect.value) for r in state.rules if r.role in principal.scope),
                sorted(repr(r) for r in state.row_rules), sorted(state.sensitivity.items()))
        return hashlib.sha256(repr(seen).encode("utf-8")).hexdigest()

    def reach(self, principal_id: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """(paths allowed, paths denied) by the table and column rules of this person's roles: compared, to see whether
        something was taken from them since an answer was made."""
        state = self._source.snapshot()
        principal = self._principal(state, principal_id)
        scope = principal.scope if principal is not None else ()
        mine = [r for r in state.rules if r.role in scope]
        return (tuple(sorted({r.resource for r in mine if r.effect is Effect.ALLOW})),
                tuple(sorted({r.resource for r in mine if r.effect is Effect.DENY})))

    def has_any_grant(self, principal_id: str) -> bool:
        """Whether this person may read anything at all (one allow rule of one of their roles)."""
        state = self._source.snapshot()
        principal = self._principal(state, principal_id)
        return principal is not None and any(r.effect is Effect.ALLOW and r.role in principal.scope for r in state.rules)

    def permitted(self, principal_id: str, resource_ids: Sequence[str], *, surface: Surface) -> tuple[str, ...]:
        """The subset a principal may read; used to choose what is indexed at all."""
        return tuple(r for r in resource_ids if self.check(principal_id, (r,), surface=surface).allowed)

    def row_filter(self, principal_id: str, table: str) -> exp.Expression | None:
        """None when the table has no row rules; otherwise ALLOW EXCEPT DENY (a principal with no ALLOW row rule gets no rows)."""
        state = self._source.snapshot()
        principal = self._principal(state, principal_id)
        lineage = _lineage(table)
        all_rules = [r for r in state.row_rules if r.table in lineage]
        if principal is None or not lineage:
            return _never()
        if not all_rules:
            return None
        mine = [r for r in all_rules if r.role in principal.scope]
        allows = [r for r in mine if r.effect is Effect.ALLOW]
        denies = [r for r in mine if r.effect is Effect.DENY]
        if not allows:
            return _never()
        clauses: list[exp.Expression] = []
        allow_parts = [_predicate(r) for r in allows]
        if all(p is not None for p in allow_parts):
            either = exp.paren(exp.or_(*[exp.paren(p) for p in allow_parts]))
            clauses.append(_branch_predicate(either, ((either, 1),), 0, 1))
        if denies:
            deny_parts = [_predicate(r) for r in denies]
            if any(p is None for p in deny_parts):
                return _never()
            either = exp.paren(exp.or_(*[exp.paren(p) for p in deny_parts]))
            clauses.append(_branch_predicate(either, ((either, 1), (exp.Not(this=either.copy()), 0)), 1, 0))
        return exp.and_(*clauses) if clauses else _always()

    def mask_output(self, text: str, *, hidden_names: Collection[str] = ()) -> str:
        """Text for any surface (answer, passage, label, filename, link): contact values and hidden names are replaced."""
        return self._text(text, self._mask, hidden_names)

    def _text(self, text: str, mask: bool, hidden_names: Collection[str]) -> str:
        """Contact values are masked only while `privacy.mask_customer_data` is on; hidden names are ALWAYS removed, in any letter case
        and in their joined forms (`_`, `.`, `-` or no separator), whatever the mask setting (top PM ruling, major 2)."""
        return self.redact_names(self._sensitive.mask_text(text) if mask else text, hidden_names)

    @staticmethod
    def redact_names(text: str, hidden_names: Collection[str]) -> str:
        """Hidden names replaced in any spelling (Unicode compatibility forms, invisible characters, any letter case), also joined by
        `_`, `-`, `.` or nothing in file names and links; independent of the mask setting. The ONE shared finder
        (`knowledge_model.find_restricted`) is also the answer verifier's, so both always see the same names."""
        if not hidden_names:
            return text
        return km.redact_restricted(text, hidden_names, get_message(_HIDDEN_LABEL))

    @staticmethod
    def redactor(hidden_names: Collection[str]) -> Callable[[str], str]:
        """`redact_names` for many texts under the same names."""
        if not hidden_names:
            return lambda text: text
        return km.restricted_redactor(hidden_names, get_message(_HIDDEN_LABEL))

    def result_table(self, principal_id: str, table: str, rows: Sequence[Mapping[str, Any]],
                     *, hidden_names: Collection[str] = ()) -> list[dict[str, Any]]:
        """Rows as a code-rendered table may show them: unreadable columns dropped, customer data masked unless switched off,
        hidden names removed always."""
        state = self._source.snapshot()
        principal = self._principal(state, principal_id)
        if principal is None or not self._allowed(state, principal, table, Surface.RESULT_TABLE):
            return []
        mask = self.masking()  # one reading of the setting for the whole table
        shown: list[dict[str, Any]] = []
        for row in rows:
            out: dict[str, Any] = {}
            for column, value in row.items():
                path = table + _SEPARATOR + column
                if not self._allowed(state, principal, path, Surface.RESULT_TABLE):
                    continue
                if isinstance(value, str):
                    if mask and self._tags(state, path) & self._masked_tags:
                        value = self._sensitive.mask_value(value, whole=True)
                    else:
                        value = self._text(value, mask, hidden_names)
                elif mask and value is not None and self._tags(state, path) & self._masked_tags:
                    value = self._sensitive.mask_value(value, whole=True)
                out[column] = value
            shown.append(out)
        return shown


def cache_key(identity: rc.CacheIdentity) -> str:
    payload = json.dumps(dataclasses.asdict(identity), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class AnswerCache:
    """In-process cache; an entry from another ACL epoch is evicted, never served. `max_entries` (None = no limit; the app passes an
    admin setting) keeps the oldest entries out first, so the cache can not grow without end."""

    def __init__(self, max_entries: int | None = None) -> None:
        self._max = max_entries
        self._entries: dict[str, tuple[str, Any]] = {}

    def __len__(self) -> int:
        return len(self._entries)

    def evict_stale(self, epoch: str) -> None:
        """Drop entries of any other ACL epoch; reads no value."""
        for key in [k for k, (seen, _) in self._entries.items() if seen != epoch]:
            del self._entries[key]

    def get(self, identity: rc.CacheIdentity, epoch: str) -> Any:
        self.evict_stale(epoch)
        entry = self._entries.get(cache_key(identity))
        return entry[1] if entry else None

    def put(self, identity: rc.CacheIdentity, value: Any) -> None:
        self._entries[cache_key(identity)] = (identity.acl_version, value)
        while self._max is not None and len(self._entries) > max(self._max, 0):
            del self._entries[next(iter(self._entries))]  # oldest first


@dataclass(frozen=True)
class Released:
    response: Any
    message_id: str | None = None


CurrentIdentity = Callable[[rc.AnswerHandoff], "rc.CacheIdentity | str"]
# the entrypoint's fresh recomputation of a handoff's cache identity at release time (a message id when it refuses now)

MSG_PRIVACY_CHANGED = "MSG-PRV-04"  # mask setting or hide list changed since the answer was prepared (item_gate.MSG_HIDE_CHANGED)


def _refusal(gate: PolicyGate, handoff: rc.AnswerHandoff, resource_ids: Sequence[str], surface: Surface,
             used_sources: Collection[str] | None, current: CurrentIdentity | None = None) -> Released | None:
    """None when the handoff may still be used now; otherwise the refusal.

    The WHOLE cache identity is compared, every field. With `current` (the entrypoint's fresh recomputation) rights, generation,
    watermarks, mask setting and hide list are recomputed now, and mode and approved sources are what is allowed now; a changed
    mask setting or hide list refuses with MSG-PRV-04, any other change with MSG-ACC-02. Without `current` the identity is
    rebuilt from the fresh rights and the handoff's pin and watermarks with the contract defaults for the other fields, and must
    equal the handoff's identity exactly (a handoff that carries more than that is refused, never released on a shorter check)."""
    now = gate.check(handoff.principal_id, resource_ids, surface=surface)
    before = handoff.authorization
    expected = handoff.cache_identity
    if before.acl_version != now.acl_version or before.effective_role_scope != now.effective_role_scope:
        return Released(None, MSG_CHANGED)
    if not (now.allowed and before.principal_id == handoff.principal_id and expected.principal_id == handoff.principal_id
            and expected.question == handoff.question):
        return Released(None, MSG_DENIED)
    if current is None:
        rebuilt = rc.CacheIdentity(
            handoff.question, handoff.principal_id, now.effective_role_scope, handoff.pin.generation, now.acl_version,
            handoff.source_watermarks,
        )
        if expected != rebuilt:
            return Released(None, MSG_DENIED)
    else:
        fresh = current(handoff)
        if isinstance(fresh, str):
            return Released(None, fresh or MSG_DENIED)
        if (fresh.effective_role_scope, fresh.acl_version) != (now.effective_role_scope, now.acl_version):
            return Released(None, MSG_CHANGED)  # the two rights reads disagree: something changed in between
        if fresh != expected:
            privacy = (fresh.mask_enabled, fresh.hidden_names_key) != (expected.mask_enabled, expected.hidden_names_key)
            return Released(None, MSG_PRIVACY_CHANGED if privacy else MSG_CHANGED)
        if (expected.knowledge_generation, expected.source_watermarks) != (handoff.pin.generation, handoff.source_watermarks):
            return Released(None, MSG_DENIED)  # the identity does not describe this handoff
    freshness = dict(handoff.freshness)
    needed = set(used_sources) if used_sources is not None else {s for s, _ in handoff.source_watermarks} | set(freshness)
    if not needed:
        return Released(None, MSG_DENIED)
    for source_id in sorted(needed):
        result = freshness.get(source_id)
        if result is None or result.decision is rc.FreshnessDecision.REFUSE:
            return Released(None, (result.message_id if result else None) or MSG_DENIED)
    return None


def _is_live(handoff: rc.AnswerHandoff) -> bool:
    return any(result.decision is rc.FreshnessDecision.LIVE for _, result in handoff.freshness)


def _bypass(handoff: rc.AnswerHandoff, latest: bool, latest_bypasses: bool) -> bool:
    """Q26b (`conversation.latest_bypasses_cache`): latest / current questions and live-confirmed data skip the cache."""
    return latest_bypasses and (latest or _is_live(handoff))


def cached(gate: PolicyGate, cache: AnswerCache, handoff: rc.AnswerHandoff, resource_ids: Sequence[str], *,
           surface: Surface = Surface.CONTEXT, used_sources: Collection[str] | None = None, latest: bool = False,
           latest_bypasses: bool = True, current: CurrentIdentity | None = None) -> Any:
    """Authorise first, then read (ACCESS_CONTRACT section 3). `current`: see `_refusal`."""
    refused = _refusal(gate, handoff, resource_ids, surface, used_sources, current)
    cache.evict_stale(gate.epoch())
    if refused is not None or _bypass(handoff, latest, latest_bypasses):
        return None
    return cache.get(handoff.cache_identity, gate.epoch())


def release(gate: PolicyGate, cache: AnswerCache, handoff: rc.AnswerHandoff, resource_ids: Sequence[str], response: Any, *,
            surface: Surface = Surface.CONTEXT, used_sources: Collection[str] | None = None, latest: bool = False,
            latest_bypasses: bool = True, cache_response: bool = True, current: CurrentIdentity | None = None) -> Released:
    """The recheck before release: a changed permission, epoch, generation, watermark, mask setting, hide list or freshness
    discards the response and writes no cache entry. `current`: see `_refusal`."""
    refused = _refusal(gate, handoff, resource_ids, surface, used_sources, current)
    if refused is not None:
        return refused
    if cache_response and not _bypass(handoff, latest, latest_bypasses):
        cache.put(handoff.cache_identity, response)
    return Released(response)
