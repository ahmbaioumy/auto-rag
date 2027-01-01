"""No model: hand-written replies stand where codex stands."""
import json
from pathlib import Path

import pytest

import gpttest as G


@pytest.fixture(scope="module")
def world():
    fx = G.fixtures()
    dbs = G.databases(fx)
    keys = json.loads((G.DATA / "keys.json").read_text(encoding="utf-8"))
    scorers = {n: G.S.Scorer(G.DATA / f"{n}.json", dbs[n], G.TODAY) for n in G.COMPANIES}
    return keys, {n: G.company(n, dbs[n]) for n in G.COMPANIES}, scorers


def verdict(world, qid, choice):
    keys, companies, scorers = world
    k = keys[qid]
    result = G.T.calculate(companies[k["business"]], choice, G.TODAY)
    return G.kind_of(scorers[k["business"]], k, {"choice": choice, "result": result})


def answer(figure, *parts):
    e = [{"turn": "u1", "quote": "x"}]
    return {"action": "answer", "figure": figure, "e": e, "parts": [{**p, "e": e} for p in parts]}


def month(first, until):
    return {"t": "period", "from": first, "until": until}


def test_every_accepted_key_scores_right(world):
    keys = world[0]
    assert [q.id for q in G.chosen(G.fixtures())] == list(keys) and len(keys) == 116
    for qid, k in keys.items():
        for spec in k["specs"]:
            if k["due"] == "number":
                assert verdict(world, qid, G.choice_of(spec)) == "right", (qid, spec)
        assert k["due"] != "number" or k["specs"], qid


def test_wrong_scope_and_due(world):
    q = "missing_period-twin-3"
    assert verdict(world, q, answer("contracts", month("2026-03-01", "2026-04-01"))) == "right"
    assert verdict(world, q, answer("contracts", month("2026-04-01", "2026-05-01"))) == "wrong"
    assert verdict(world, q, answer("contracts")) == "wrong"
    assert verdict(world, q, {"action": "ask", "issue": "which?"}) == "stopped"
    assert verdict(world, "missing_period-1", answer("calls-offered", month("2026-02-01", "2026-03-01"))) == "wrong"
    assert verdict(world, "missing_period-1", answer("calls-offered", month("2024-02-01", "2024-03-01"))) == "held"
    other = {"figure": "calls-answered", "e": [], "parts": [month("2026-09-01", "2026-10-01")]}
    both = answer("calls-answered", month("2026-10-01", "2026-11-01"), {"t": "compare", "op": "values", "other": other})
    assert verdict(world, "causal_claim-1", both) == "true_but_due"


def test_comparison_operation_is_checked(world):
    def pair(op):
        other = {"figure": "calls-offered", "e": [], "parts": [month("2026-01-01", "2027-01-01")]}
        return answer("calls-answered", month("2026-01-01", "2027-01-01"), {"t": "compare", "op": op, "other": other})

    assert verdict(world, "weighted_ratio-1", pair("percent_of")) == "right"
    assert verdict(world, "weighted_ratio-1", pair("difference")) == "wrong"


def run_one(world, tmp_path, replies, tools=()):
    keys, companies, _ = world
    said = list(replies)
    seen = []

    def call(system, prompt, schema, folder):
        seen.append((system, prompt, schema))
        return {"said": json.dumps(said.pop(0)), "seconds": 1.0, "usage": {}, "tools": list(tools)}

    got = G.ask(G.Codex(tmp_path, call), companies["hire"], keys["missing_period-twin-3"]["question"])
    return got, seen


def test_full_protocol_with_repair_and_saved_replies(world, tmp_path):
    q = world[0]["missing_period-twin-3"]["question"]
    e = [{"turn": "u1", "quote": "March 2026"}]
    good = {"action": "answer", "figure": "contracts", "e": [{"turn": "u1", "quote": "hire contracts"}],
            "parts": [{"t": "period", "from": "2026-03-01", "until": "2026-04-01", "e": e}]}
    bad = {**good, "e": [{"turn": "u1", "quote": "not said"}]}
    yes = {"match": True, "extra": [], "missing": [], "ambiguous": False}
    got, seen = run_one(world, tmp_path, [{"choice": bad}, {"choice": good}, yes])
    assert got["repaired"] and got["calls"] == 3 and got["result"]["rows"][0]["value"] == 180
    assert seen[0][1].startswith(G.PREAMBLE) and "TODAY: 2026-12-30" in seen[0][1] and q in seen[0][1]
    assert "YOUR PREVIOUS REPLY" in seen[1][1] and "failed these checks" in seen[1][1]
    assert "maxLength" not in json.dumps(seen[0][2]) and seen[0][2]["type"] == "object"
    assert "PROPOSED_CALCULATION" in seen[2][1] and "FIXED WORKED EXAMPLES" in seen[0][0]
    again, none = run_one(world, tmp_path, [])  # every reply is saved: nothing is asked twice
    assert not none and again["result"] == got["result"]


def test_tool_use_is_invalid(world, tmp_path):
    with pytest.raises(G.Invalid):
        run_one(world, tmp_path, [{"choice": {"action": "ask", "issue": "?"}}], tools=["command_execution"])
    assert G.tool_uses([{"type": "item.completed", "item": {"type": "command_execution"}}], None)
    assert not G.tool_uses([{"type": "item.completed", "item": {"type": "agent_message"}}], None)
