"""The product's own learning of everyday words (layer_learn) as a step of the bench, and the comparison of its runs.

  learn   : the app's `Learner.step()` until it publishes nothing more. What it published (the suggestion items, unchanged) is
            written to LAYER-<database>.json, what was learnt / thrown away (with the reason) to LEARN-<database>.md.
  apply   : those items into a fresh Build, by the call the learner itself publishes with (`knowledge_build.republish`).
  admin   : the admin's Yes for every doubtful learnt name: the decision the layer page stores for a typed name, after the
            page's own name check (`Learner.add_name` does the same, one by one).
  compare : the runs of one workflow side by side.
No word comes from us.
"""
from __future__ import annotations

import collections
import json
import time
import types
from pathlib import Path
from typing import Any


def _knowledge(bench: Any) -> Any:
    from autorag.engine import knowledge_layer as kl

    if bench.w.store.layer_sources.get(bench.src) is None:
        kl.attach(bench.w.store, bench.src, bench.w.svc, {})
    return types.SimpleNamespace(store=bench.w.store, source_id=bench.src, _pack={})


def _published(bench: Any) -> list[dict[str, Any]]:
    from autorag.engine import knowledge_layer as kl

    store = bench.w.store
    with store.reader_for(store.active_generation()) as reader:
        items = reader.read_items()
    return [{"subject": i.subject, **dict(i.content)} for i in items
            if i.kind == kl.SUGGESTION_KIND and i.owner == "system" and i.content.get("origin") == kl.AI]


def words(bench: Any) -> dict[str, Any]:
    """What the question reading gets: the names of the catalogue's entries that the AI or the admin said."""
    from autorag.engine import knowledge_layer as kl

    _catalogue, entries = bench.entries()
    found = [(e["id"], w, origin, state) for e in entries for w, origin, state in e.get("names", ())
             if origin in (kl.AI, kl.LEARNED, kl.ADMIN) and state != kl.REJECTED]
    return {"ai_doubtful": sum(o in (kl.AI, kl.LEARNED) for _, _, o, _ in found),
            "admin_confirmed": sum(o == kl.ADMIN for _, _, o, _ in found),
            "names": [list(x) for x in found]}


def apply(bench: Any, items: list[dict[str, Any]]) -> None:
    from autorag.engine import knowledge_build as kb, knowledge_layer as kl

    _knowledge(bench)
    store = bench.w.store
    generation = store.active_generation()
    made = kb.republish(store, generation, add_items=[kl.suggestion_item(**item) for item in items])
    store.note_words_only(generation, made.gen_id)


def admin_yes(bench: Any, runner: Any) -> dict[str, Any]:
    from autorag.engine import generated_measures as gm, knowledge_build as kb, knowledge_layer as kl, layer_learn as ll

    knowledge = _knowledge(bench)
    learner = ll.Learner(lambda: knowledge, runner, bench.w.svc)
    _k, generation, _snapshot, build, hidden = learner._source()  # noqa: SLF001
    checks = ll.Checks(build, config_service=bench.w.svc, hidden=hidden,
                       stored=ll.stored_values(knowledge.store, generation, knowledge.source_id))
    records, refused = [], []
    for entry in build.entries:
        if entry.role == gm.R_PERSONAL:
            continue
        for word, origin, state in entry.names:
            if origin not in (kl.AI, kl.LEARNED) or state != kl.DOUBTFUL:
                continue
            clean = checks.name(entry.id, word, drop_filler=False)
            if clean:
                records.append(kl.name_decision(entry.id, clean, kl.NAME_USE, by="admin"))
            else:
                refused.append([entry.id, word])
    if records:
        kb.save_confirmations(knowledge.store, records)
    return {"yes": len(records), "refused": refused}


def _why_refused(checks: Any, subject: str, word: str, drop_filler: bool) -> str:
    """Which rule of `layer_learn.Checks.name` refused the word (the same conditions, asked one by one)."""
    from autorag.engine import knowledge_model as km, layer_learn as ll

    parts = word.strip(ll._AROUND).split()  # noqa: SLF001
    if drop_filler:
        filler = {f.casefold() for f in checks.limits["filler_words"]}
        parts = [p for p in parts if p.casefold().strip(".,;:()") not in filler]
    clean = " ".join(parts).strip(ll._AROUND)  # noqa: SLF001
    tokens, folded = ll._WORD.findall(clean), clean.casefold()  # noqa: SLF001
    if not tokens:
        return "only filler words"
    if len(tokens) > int(checks.limits["max_words"]) or len(clean) > int(checks.limits["max_length"]):
        return "too long"
    if any(c.isdigit() for c in clean):
        return "has a digit"
    if folded in checks.own.get(subject, ()):
        return "the entry is called so already"
    if any(checks.one(clean) in names for other, names in checks.own_one.items() if other != subject):
        return "another entry's own name"
    if drop_filler and {w for w in checks._ones(clean) if w in checks.money} - checks.kinds.get(subject, frozenset()):  # noqa: SLF001
        return "another kind of money"
    bad = [b for b in checks.blocked if ll._contains(clean, b)]  # noqa: SLF001
    if bad:
        return f"has a condition/time/rank word ({bad[0]})"
    if any(ll._contains(clean, p) for p in checks.personal):  # noqa: SLF001
        return "has a personal column's name"
    if any(v in folded and ll._contains(folded, v) for v in checks.stored):  # noqa: SLF001
        return "has a stored value"
    if checks.hidden and km.redact_hidden(clean, checks.hidden) != clean:
        return "has a hidden name"
    return "refused"


def learn(bench: Any, runner: Any, database: str, out: Path) -> dict[str, Any]:
    from autorag.engine import generated_measures as gm, layer_learn as ll

    said: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)  # entry id -> (word of the model, refusal or "")
    offered: dict[str, set[str]] = collections.defaultdict(set)  # entry id -> words the choice call was given
    picked: dict[str, set[str]] = collections.defaultdict(set)
    holder: list[Any] = []
    calls: list[dict[str, Any]] = []
    name, choose, ask = ll.Checks.name, ll.Learner._choose, runner.learn_form  # noqa: SLF001

    def watched_name(self: Any, subject: str, word: Any, *, drop_filler: bool = True) -> str:
        clean = name(self, subject, word, drop_filler=drop_filler)
        holder[:] = [self]
        if isinstance(word, str):
            said[subject].append((word, "" if clean else _why_refused(self, subject, word, drop_filler)))
        return clean

    def watched_choose(self: Any, checks: Any, subject: str, what: str, meaning: str, columns: Any, candidates: Any) -> Any:
        going, chosen = choose(self, checks, subject, what, meaning, columns, candidates)
        offered[subject].update(checks.one(w) for w in candidates)
        picked[subject].update(checks.one(w) for w in chosen)
        return going, chosen

    def timed(text: str, **options: Any) -> Any:
        began = time.monotonic()
        reply = ask(text, **options)
        calls.append({"seconds": round(time.monotonic() - began, 1), "ok": reply is not None})
        print(f"LEARN CALL {database} {len(calls)} seconds={calls[-1]['seconds']} ok={calls[-1]['ok']}", flush=True)
        return reply

    ll.Checks.name, ll.Learner._choose, runner.learn_form = watched_name, watched_choose, timed  # noqa: SLF001
    knowledge = _knowledge(bench)
    learner = ll.Learner(lambda: knowledge, runner, bench.w.svc)
    began = time.monotonic()
    try:
        published = []
        for _ in range(20):  # one step publishes all; further steps ask again what failed to publish
            published.append(learner.step())
            if not published[-1]:
                break
    finally:
        ll.Checks.name, ll.Learner._choose, runner.learn_form = name, choose, ask  # noqa: SLF001
    minutes = round((time.monotonic() - began) / 60, 1)
    status = learner.status()
    bench.reload()
    items = _published(bench)
    got = words(bench)
    result = {"database": database, "items": items, "status": status, "minutes": minutes, "calls": len(calls),
              "published": published, "words": got["ai_doubtful"]}
    (out / f"LAYER-{database}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    if not calls or not got["ai_doubtful"]:
        raise RuntimeError(f"the learner was not called or learnt nothing: calls={len(calls)} words={got['ai_doubtful']}")

    build = gm.current_build(bench.w.store, bench.src, config_service=bench.w.svc, pack={})
    kept: dict[str, list[str]] = collections.defaultdict(list)
    for subject, word, origin, state in got["names"]:
        if origin in ("ai", "learned"):
            kept[subject].append(f"{word} [{state}]")
    checks = holder[0]
    lines = [f"# {database}: {status['text']}; {minutes} minutes, {len(calls)} calls, {got['ai_doubtful']} words kept "
             "(all doubtful: an AI word is never more)", ""]
    reasons: collections.Counter[str] = collections.Counter()
    tables: dict[str, list[Any]] = collections.defaultdict(list)
    for e in build.entries:
        if e.id in said or e.id in kept:
            tables[e.table].append(e)
    for table, entries in sorted(tables.items()):
        lines += [f"## {table}", ""]
        for e in sorted(entries, key=lambda x: (x.kind != gm.TABLE, x.id)):
            holds = {checks.one(w.rsplit(" [", 1)[0]) for w in kept[e.id]}
            thrown: dict[str, str] = {}
            for word, why in said[e.id]:
                one = checks.one(word)
                if not why and one in holds:
                    continue
                if not why:
                    if e.role == gm.R_PERSONAL:
                        why = "personal column: nothing an AI said is used"
                    elif one in offered[e.id] and one not in picked[e.id]:
                        why = "the model did not choose it"
                    elif one in picked[e.id]:
                        why = "another entry got the same word"
                    else:
                        why = "over the number per entry, another spelling, or another entry got the same word"
                thrown.setdefault(word, why)
            reasons.update(why.split(" (")[0] for why in thrown.values())
            lines.append(f"- {e.id} ({e.role or e.kind}): learnt: {', '.join(kept[e.id]) or '-'}")
            if thrown:
                lines.append("  thrown away: " + "; ".join(f"{w} = {r}" for w, r in thrown.items()))
        lines.append("")
    lines += ["Thrown away, by reason: " + ", ".join(f"{r} {n}" for r, n in reasons.most_common()), ""]
    (out / f"LEARN-{database}.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines), flush=True)
    return result


# ------------------------------------------------------------------------------------------------ the runs side by side

_ORDER = ("right at once", "right after one click", "wrong", "refused rightly", "refused although answerable", "fault")


def category(record: dict[str, Any], strings: dict[str, str]) -> str:
    verdict = record.get("verdict", "")
    if verdict in (strings["right_first"], strings["right_later"], strings["right"], strings["right_not_named"]):
        return "right after one click" if (record.get("card") or {}).get("choices") else "right at once"
    if verdict in (strings["wrong"], strings["wrong_first"]):
        return "wrong"
    if verdict in (strings["refused_correct"], strings["asked_correctly"]):
        return "refused rightly"
    if verdict == strings["refused"]:
        return "refused although answerable" if record.get("expected_kind") == "answer" else "refused rightly"
    return "fault"


def _said(record: dict[str, Any]) -> str:
    card = record.get("card") or {}
    replies = " | ".join((r.get("text") or f"{r.get('message_id')} {r.get('message')}").replace("\n", " / ")[:160]
                         for r in record.get("replies", [])[:4])
    unknown = f" unknown={record['unknown']}" if record.get("unknown") else ""
    return (f"card={card['choices']} " if card.get("choices") else "") + replies + unknown


def compare(shards: list[dict[str, Any]], runs: list[dict[str, Any]], strings: dict[str, str]) -> str:
    names = [r["name"] for r in runs]
    by: dict[str, dict[str, dict[str, Any]]] = {n: {} for n in names}
    for s in shards:
        for record in s["records"]:
            by[s["variant"]][record["id"]] = record
    ids = sorted({i for n in names for i in by[n]}, key=lambda i: (len(i), i))
    kinds = {n: {i: category(r, strings) for i, r in by[n].items()} for n in names}
    lines = ["| run | words in layer (AI / admin) | " + " | ".join(_ORDER) + " | not run | median s | slowest s "
             "| model calls (all / median per question / most) |", "|" + "---|" * (len(_ORDER) + 6)]
    for n in names:
        mine = [s for s in shards if s["variant"] == n]
        ai = sum(s.get("layer", {}).get("ai_doubtful", 0) for s in mine)
        admin = sum(s.get("layer", {}).get("admin_confirmed", 0) for s in mine)
        count = collections.Counter(kinds[n].values())
        seconds = sorted(r["seconds"] for r in by[n].values() if r.get("replies"))
        calls = sorted(r.get("calls", 0) for r in by[n].values())
        lines.append(f"| {n} | {ai} / {admin} | " + " | ".join(str(count[k]) for k in _ORDER)
                     + f" | {len(ids) - len(by[n])} | {seconds[len(seconds) // 2] if seconds else 0} "
                     f"| {seconds[-1] if seconds else 0} | {sum(calls)} / {calls[len(calls) // 2] if calls else 0} "
                     f"/ {calls[-1] if calls else 0} |")
    lines += ["", "## WRONG, every one", ""]
    for i in ids:
        bad = [n for n in names if kinds[n].get(i) == "wrong"]
        if not bad:
            continue
        first = by[bad[0]][i]
        lines.append(f"{i} {first['database']} '{first['sentence']}' expected={first['expected_kind']} "
                     f"key={first.get('key', [])[:4]} wrong in: {', '.join(bad)}")
        for n in names:
            if i in by[n]:
                lines.append(f"    {n}: [{kinds[n][i]}] {_said(by[n][i])}")
    lines += ["", "## Every sentence that changes between runs", ""]
    for i in ids:
        if len({kinds[n].get(i) for n in names}) < 2:
            continue
        first = next(by[n][i] for n in names if i in by[n])
        lines.append(f"{i} {first['database']} '{first['sentence']}'")
        for n in names:
            if i in by[n]:
                lines.append(f"    {n}: [{kinds[n][i]}] {_said(by[n][i])}")
    lines += ["", "## Unknown words in sentences that are answerable and still refused", ""]
    for n in names:
        lost = [r for i, r in sorted(by[n].items()) if kinds[n][i] == "refused although answerable"]
        found: collections.Counter[str] = collections.Counter(w.casefold() for r in lost for w in r.get("unknown") or ())
        why = collections.Counter((r.get("card") or {}).get("message_id") or ("card" if (r.get("card") or {}).get("choices")
                                                                              else "?") for r in lost)
        lines.append(f"{n}: lost={len(lost)} with an unknown word={sum(bool(r.get('unknown')) for r in lost)} "
                     f"first reply={dict(why.most_common())}")
        lines.append("    words: " + ", ".join(f"{w} {c}" for w, c in found.most_common()))
        lines += [f"    {r['id']} '{r['sentence']}' unknown={r['unknown']}" for r in lost if r.get("unknown")]
    lines += ["", "## Rights (user without one table)", ""]
    for n in names:
        asked = [x for s in shards if s["variant"] == n for x in s.get("rights", [])]
        lines.append(f"{n}: asked={len(asked)} number_shown={sum(bool(x['shown']) for x in asked)} "
                     f"forbidden_value_shown={sum(x['leak'] for x in asked)}")
    lines += ["", "## Admin's Yes", ""]
    for s in shards:
        if s.get("admin"):
            lines.append(f"{s['variant']} {s['database']}: yes={s['admin']['yes']} "
                         f"refused_by_the_page_check={s['admin']['refused']}")
    return "\n".join(lines) + "\n"
