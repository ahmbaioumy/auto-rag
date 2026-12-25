"""App join step B: the AuthStore is the ONE store of users, roles, resource grants and the ACL epoch.

- `AuthPolicySource` gives the PolicyGate its state from the AuthStore (users, trusted roles, role rules, epoch) in one read.
- `AuthAcl` is the thin adapter with the AclStore interface the G5 coordinator uses (`check`, `current_version`,
  `coordination_lock`, `grant`, `revoke`): it decides with the same PolicyGate rules, so G4 and G5 can never disagree.
Deny by default: no store, an unknown or disabled user, a resource without an ALLOW rule of a trusted role, a DENY rule on the
resource or one of its parents, or an empty resource list are all refused.
"""

from __future__ import annotations

import threading
from typing import Callable, Mapping, Sequence

from autorag.engine import policy_gate as pg
from autorag.engine import refresh_contract as rc
from autorag.engine.auth_store import AuthStore
from autorag.engine.config import SETTINGS_LOCK

_NO_STORE_REASON = "no_rights_store"  # internal reason code
_NO_STORE_EPOCH = -1  # the epoch of "no rights store": never equal to a real store's epoch (those start at 0)
_DISABLED = "disabled"
_VERSION_PREFIX = "e"  # current_version text: "e<epoch>" (G5 compares versions as opaque strings)


class AuthPolicySource:
    """PolicySource over the AuthStore. `row_rules` and `sensitivity` are not stored in the AuthStore yet (named seam): they are
    passed in (empty = no row rule, no column tag); the column tags come from knowledge, not from the rights store."""

    def __init__(self, auth: AuthStore | None, *, row_rules: Sequence[pg.RowRule] = (),
                 sensitivity: Callable[[], Mapping[str, str]] | None = None) -> None:
        self._auth = auth
        self._row_rules = tuple(row_rules)
        self._sensitivity = sensitivity

    def snapshot(self) -> pg.PolicyState:
        tags = dict(self._sensitivity()) if self._sensitivity is not None else {}
        if self._auth is None:
            return pg.PolicyState(_NO_STORE_EPOCH, {}, (), (), tags)  # no store: nobody is known, nothing is allowed
        epoch, users, rules = self._auth.policy_snapshot()
        principals = {pid: pg.Principal(pid, roles=roles) if active else pg.Principal(pid, roles=(), status=_DISABLED)
                      for pid, active, roles in users}
        effects = {e.value: e for e in pg.Effect}
        # an unknown effect text is read as DENY: a damaged rule can only take rights away
        parsed = tuple(pg.Rule(role, resource, effects.get(effect, pg.Effect.DENY)) for role, resource, effect in rules)
        return pg.PolicyState(epoch, principals, parsed, self._row_rules, tags)


class AuthAcl:
    """The AclStore interface over the AuthStore (thin adapter; no table of its own)."""

    def __init__(self, auth: AuthStore | None, gate: pg.PolicyGate) -> None:
        self._auth = auth
        self._gate = gate

    def coordination_lock(self) -> threading.RLock:
        """The same lock ConfigService.save and the G5 release take (config.SETTINGS_LOCK)."""
        return SETTINGS_LOCK

    def current_version(self) -> str:
        return f"{_VERSION_PREFIX}{self._auth.acl_epoch() if self._auth is not None else _NO_STORE_EPOCH}"

    def check(self, principal_id: str, resource_ids: Sequence[str]) -> rc.AuthorizationSnapshot:
        """Allowed only for a non-empty list of which EVERY resource is allowed (G5 F1 rule)."""
        if self._auth is None:
            return rc.AuthorizationSnapshot(principal_id, (), self.current_version(), False)
        found = self._gate.check(principal_id, tuple(resource_ids))
        return rc.AuthorizationSnapshot(principal_id, found.effective_role_scope, found.acl_version,
                                        bool(resource_ids) and found.allowed)

    def grant(self, principal_id: str, roles: Sequence[str], resource_ids: Sequence[str]) -> str:
        """AclStore.grant shape: the rights go to the ROLES (the user must already hold them; this adapter never adds a user or a
        role membership)."""
        auth = self._require()
        held = set(auth.trusted_roles(principal_id))
        if not roles or not set(roles) <= held:
            raise PermissionError(principal_id)
        for role in roles:
            auth.grant_resource(role, resource_ids)
        return self.current_version()

    def revoke(self, principal_id: str, resource_ids: Sequence[str]) -> str:
        """AclStore.revoke shape: removes the resources from every trusted role of the user (ledgered revocation)."""
        auth = self._require()
        for role in auth.trusted_roles(principal_id):
            auth.revoke_resource(role, resource_ids)
        return self.current_version()

    def _require(self) -> AuthStore:
        if self._auth is None:
            raise PermissionError(_NO_STORE_REASON)
        return self._auth
