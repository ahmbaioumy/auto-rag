"""G5 seam: the AnswerEntrypoint protocol matches the real AnswerOrchestrator, and prepare without source_ids is refused."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from autorag.engine import knowledge_refresh as kr
from autorag.engine import knowledge_store as ks
from autorag.engine import refresh_contract as rc
from autorag.engine.config import get_message


def _params(fn) -> dict[str, inspect.Parameter]:
    params = dict(inspect.signature(fn, eval_str=True).parameters)
    params.pop("self", None)
    return params


@pytest.mark.parametrize("name", ["prepare", "recheck_before_release"])
def test_protocol_and_orchestrator_have_the_same_signature(name: str) -> None:
    proto = _params(getattr(rc.AnswerEntrypoint, name))
    impl = _params(getattr(kr.AnswerOrchestrator, name))
    for pname, p in proto.items():
        assert pname in impl, f"{name}: orchestrator lacks {pname}"
        q = impl[pname]
        assert q.kind == p.kind, f"{name}.{pname}: kind {q.kind} != {p.kind}"
        assert q.annotation == p.annotation, f"{name}.{pname}: annotation differs"
        if p.default is not inspect.Parameter.empty:
            assert q.default == p.default, f"{name}.{pname}: default differs"
    assert list(impl)[: len(proto)] == list(proto), f"{name}: parameter order differs"
    # Extra orchestrator parameters are keyword-only with defaults, so any protocol call works unchanged.
    for pname in set(impl) - set(proto):
        assert impl[pname].kind is inspect.Parameter.KEYWORD_ONLY and impl[pname].default is not inspect.Parameter.empty
    ret_p = inspect.signature(getattr(rc.AnswerEntrypoint, name), eval_str=True).return_annotation
    ret_i = inspect.signature(getattr(kr.AnswerOrchestrator, name), eval_str=True).return_annotation
    assert ret_p == ret_i


def test_protocol_requires_source_ids() -> None:
    p = _params(rc.AnswerEntrypoint.prepare)["source_ids"]
    assert p.kind is inspect.Parameter.KEYWORD_ONLY and p.default is inspect.Parameter.empty


def test_prepare_without_source_ids_is_refused(tmp_path: Path) -> None:
    store = ks.KnowledgeStore(ks.StoreSettings(str(tmp_path / "store"), 2, 2, 10, 5, 3, 1))
    acl = kr.AclStore(tmp_path / "acl.sqlite")
    acl.grant("alice", ["reader"], ["src_a"])
    orch = kr.AnswerOrchestrator(store, acl)
    entry: rc.AnswerEntrypoint = orch
    with pytest.raises(RuntimeError) as err:
        entry.prepare("How many rows are there?", "alice", source_ids=())
    assert str(err.value) == get_message("MSG-ACL-01")
