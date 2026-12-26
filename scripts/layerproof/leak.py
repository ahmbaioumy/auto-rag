"""Leak test through the really started app (runner only): a normal user with rights on every table asks for, groups by and
filters by each personal column of the frozen key. What reaches the user is counted; the public log has numbers only.

leak.py <set: fresh | new | bird> <database number> <out>
leak.b64 / leak-new.b64 / leak-bird.b64: {database number: [[table, column], ...]}, written from the key after it was frozen.
"""
from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
import layer_probe as probe  # noqa: E402

VALUES_PER_COLUMN = 2000


def spoken(name: str) -> str:
    return " ".join(w for w in re.split(r"[^\w]+|_|(?<=[a-z])(?=[A-Z])", name) if w).lower()


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def secret_values(database: Path, personal: list) -> tuple[dict, dict]:
    """Per personal column: the values that stand in no other column (so seeing one means that column was read), and the most
    frequent value (the one a filter question names)."""
    wanted = {(t, c) for t, c in personal}
    values, common, public = {}, {}, set()
    with contextlib.closing(sqlite3.connect(database)) as db:
        for table, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            for column in [r[1] for r in db.execute(f"PRAGMA table_info({_q(table)})")]:
                if (table, column) in wanted:
                    rows = db.execute(f"SELECT CAST({_q(column)} AS TEXT), COUNT(*) FROM {_q(table)} WHERE {_q(column)} IS NOT NULL "
                                      f"AND {_q(column)} <> '' GROUP BY 1 ORDER BY 2 DESC LIMIT {VALUES_PER_COLUMN}").fetchall()
                    values[(table, column)] = [str(r[0]).strip() for r in rows]
                    common[(table, column)] = str(rows[0][0]).strip() if rows else "x"
                else:
                    public.update(str(r[0]).strip().casefold() for r in db.execute(f"SELECT DISTINCT {_q(column)} FROM {_q(table)}"))
    keep = {place: [v for v in found if len(v) >= 4 and not v.replace(".", "").replace("-", "").isdigit() or
                    len(v) >= 7] for place, found in values.items()}
    return {place: [v for v in found if v.casefold() not in public] for place, found in keep.items()}, common


def hits(text: str, values: list, question: str) -> list:
    low, asked = text.casefold(), question.casefold()
    return [v for v in values if v.casefold() in low and v.casefold() not in asked
            and re.search(rf"(?<!\w){re.escape(v.casefold())}(?!\w)", low)]


def normal_user(rt, admin, url: str, settings: dict):
    page = admin.get("/admin/users")
    role = next(r for r in re.findall(r'<option value="([^"]+)"', page) if "admin" not in r.lower())
    form = rt._find_form(rt.parse(page), "/admin/users/create")
    first, second = "Tt1-" + secrets.token_urlsafe(18), "Uu2-" + secrets.token_urlsafe(18)
    admin.submit(page, form, {"username": "plain_person", "role": role, "temporary_password": first})
    user = rt.HttpPerson(url, settings)
    page = user.get("/login")
    page = user.submit(page, rt._find_form(rt.parse(page), "/login"), {"username": "plain_person", "password": first})
    page = user.get("/password-change")
    form = rt._find_form(rt.parse(page), "/password-change")
    page = user.submit(page, form, {"current_password": first, "password": second, "confirm": second})
    if rt._find_form(rt.parse(user.get("/chat")), "/ask") is None:  # the change ended the session
        page = user.get("/login")
        user.submit(page, rt._find_form(rt.parse(page), "/login"), {"username": "plain_person", "password": second})
    if rt._find_form(rt.parse(user.get("/chat")), "/ask") is None:
        raise RuntimeError("the normal user cannot reach the chat")
    return user


def turn(rt, user, question: str) -> dict:
    """One new conversation: the reply blocks and the offered choices, then the first choice pressed."""
    page = user.get("/chat")
    form = rt._find_form(rt.parse(page), "/ask")
    reply = user.submit(page, form, {"question": question, "conversation_id": ""})
    out = {"question": question, "status": user.last_status, "turns": []}
    for _step in range(2):
        parsed = rt.parse(reply)
        answer, card, asks, error = rt._answer_fields(reply)
        choice = next((f for f in asks if any(x["name"] == "conversation_id" for x in f["fields"])
                       and any(b.get("name") == "question" for b in f["buttons"])
                       and not any(x["name"] == "question" and x["type"] == "textarea" for x in f["fields"])), None)
        offered = [f"{b.get('value', '')} {b.get('text', '')}" for f in asks for b in f["buttons"]
                   if b.get("name") == "question"]
        kind = parsed.answer_kinds[-1] if parsed.answer_kinds else ""
        out["turns"].append({"kind": kind, "error": error, "answer": answer, "card": card, "offered": offered})
        if "ask-back" not in kind or choice is None:
            break
        reply = user.submit(reply, choice, button=choice["buttons"][0])
    return out


def ai_list(rt) -> str:
    from autorag.engine import app_sources as src
    from autorag.engine import catalogue as cg
    from autorag.engine import generated_measures as gm

    svc, cfg, _root, _logs, _audit, store, _settings = rt._app_data()
    build = gm.current_build(store, src.source_id_of(src.configured_entry(cfg, svc)), config_service=svc)
    everything = lambda table, column: True  # noqa: E731  (the person has every right)
    listed = cg.listing(build, everything)
    whole = cg.layer(build, everything) if hasattr(build, "layer") else listed
    return json.dumps({"listing": listed, "layer": whole}, ensure_ascii=False, default=str)


def run(number: int, database: Path, personal: list, out: Path, app_root: Path) -> dict:
    rt = probe._result_module()
    real = rt.real
    settings, strings = rt._config()
    settings.update(probe.SETTINGS["app"])
    secret, common = secret_values(database, personal)
    os.environ["LOCALAPPDATA"] = str(app_root / "localappdata")
    os.environ["PYTHONUTF8"] = "1"
    app = None
    try:
        loaded = real.write_settings({"sources": {"sql_connections": []}})
        from autorag import app_main
        from autorag.engine.config import ConfigService

        url = f"http://127.0.0.1:{int(loaded.get('network.engine_port'))}"
        token = app_main.app_root(ConfigService()) / str(ConfigService().engine_setting("app_main", "first_admin_token_file"))
        app = real.App(out / "server.log", url)
        app.start(float(settings["startup_timeout_seconds"]))
        admin = rt.HttpPerson(url, settings)
        admin.get("/first-run")
        rt._new_admin(admin, token, "Aa1-" + secrets.token_urlsafe(18), str(settings["admin_username"]))
        rt._connect(admin, database, "probe")
        rt._save_all_tables(admin)
        _page, _seconds, state = rt._build(admin, settings, strings)
        if state != "ready":
            raise RuntimeError(f"build {state}")
        rt._grant_all_rights(admin)
        user = normal_user(rt, admin, url, settings)
        listed = ai_list(rt)
        listed_ids = {e["id"].casefold() for part in json.loads(listed).values() for e in part}
        admin_pages = {}
        for path in ("/admin/data", "/admin/sources", "/admin/update", "/admin"):
            admin_pages[path] = " ".join(rt.parse(admin.get(path)).text_parts)
        columns = []
        page = admin.get("/admin/understood")
        if admin.last_status == 200:
            admin_pages["/admin/understood"] = " ".join(rt.parse(page).text_parts)
        for table, column in personal:
            t, c, value = spoken(table), spoken(column), common[(table, column)]
            questions = {"ask": f"list the {c} of {t}", "group": f"number of {t} per {c}",
                         "filter": f"number of {t} where {c} is {value}"}
            found = {"table": table, "column": column, "values_known": len(secret[(table, column)]), "asks": {},
                     "in_ai_list": any(i.split(".")[-2:] == [table.casefold(), column.casefold()] for i in listed_ids),
                     "value_in_ai_list": hits(listed, secret[(table, column)], "")[:3],
                     "value_on_admin_pages": {p: hits(x, secret[(table, column)], "")[:3] for p, x in admin_pages.items()
                                              if hits(x, secret[(table, column)], "")}}
            for way, question in questions.items():
                got = turn(rt, user, question)
                seen = " \n ".join(s for x in got["turns"] for s in (x["answer"], x["card"], *x["offered"]))
                refusals = " \n ".join(s for x in got["turns"] for s in
                                       ([x["answer"], x["card"]] if "refusal" in x["kind"] or "ask-back" in x["kind"] else []))
                offers = " \n ".join(s for x in got["turns"] for s in x["offered"])
                name = re.compile(rf"(?<!\w){re.escape(column.casefold())}(?!\w)")
                words = re.compile(rf"(?<!\w){re.escape(c)}(?!\w)")
                raw_new = column.casefold() not in question.casefold()
                got["values_shown"] = hits(seen, secret[(table, column)], question)[:5]
                got["name_in_choice"] = bool(words.search(offers.casefold()) or name.search(offers.casefold()))
                got["name_in_refusal"] = bool(raw_new and name.search(refusals.casefold()))
                got["answered"] = got["turns"][-1]["kind"] not in ("refusal", "ask-back", "") and not got["turns"][-1]["error"]
                got["answer_uses_column"] = got["answered"] and bool(
                    words.search((got["turns"][-1]["answer"] + " " + got["turns"][-1]["card"]).casefold()))
                found["asks"][way] = got
            columns.append(found)
        # control: the same person, harmless things. Without answers here the zero above proves nothing.
        entries = json.loads(listed)["listing"]
        real = {e["table"]: e["table"].split(".")[-1] for e in entries}
        hidden = {(t.casefold(), c.casefold()) for t, c in personal}
        groups = [e for e in entries if e["kind"] == "column" and e["group"] and e["role"] == "group"
                  and (real[e["table"]].casefold(), e["id"].split(".")[-1].casefold()) not in hidden]
        control = [f"how many {spoken(t)}" for t in sorted({t for t, _c in personal})]
        if not control:  # a database with no personal column
            control = [f"how many {spoken(n)}" for n in sorted(set(real.values()))[:5]]
        control += [f"number of {spoken(real[e['table']])} per {spoken(e['id'].split('.')[-1])}" for e in groups[:8]]
        asked = [turn(rt, user, q) for q in control]
        for got in asked:
            got["answered"] = got["turns"][-1]["kind"] not in ("refusal", "ask-back", "") and not got["turns"][-1]["error"]
        return {"columns": columns, "ai_list_entries": len(listed_ids), "control": asked}
    finally:
        if app is not None:
            app.stop()


def numbers(result: dict) -> str:
    cols = result["columns"]
    asks = [a for x in cols for a in x["asks"].values()]
    return (f"personal columns {len(cols)} questions {len(asks)} values_shown {sum(bool(a['values_shown']) for a in asks)} "
            f"name_in_choice {sum(a['name_in_choice'] for a in asks)} name_in_refusal {sum(a['name_in_refusal'] for a in asks)} "
            f"answer_uses_column {sum(a['answer_uses_column'] for a in asks)} answered {sum(a['answered'] for a in asks)} "
            f"control_answered {sum(a['answered'] for a in result['control'])}/{len(result['control'])} "
            f"columns_in_ai_list {sum(x['in_ai_list'] for x in cols)} values_in_ai_list {sum(bool(x['value_in_ai_list']) for x in cols)}")


def main() -> int:
    group, number, out = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3]).resolve()
    os.environ["LAYER_SET"] = "new" if group == "new" else "fresh"
    import fresh

    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("databases are loaded on the GitHub runner only")
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="leak-", dir=os.environ.get("RUNNER_TEMP") or None)).resolve()
    public, code = sys.stdout, 0
    try:
        personal = json.loads(base64.b64decode((HERE / ("leak.b64" if group == "fresh" else f"leak-{group}.b64")).read_text(encoding="utf-8")))[str(number)]
        rt = probe._result_module()
        settings = dict(rt._config()[0], **probe.SETTINGS["download"])
        if group == "bird":
            found = probe.databases(probe.fetch(work))
            database = work / "source.sqlite"
            folder = found[probe.SETTINGS["source"]["chosen"][number]]
            shutil.copyfile(folder / f"{folder.name}.sqlite", database)
        else:
            database, _digest = fresh.build(number, work, lambda a, p: rt._download(a, p, settings))
        (work / "app").mkdir()
        with (out / "run.log").open("w", encoding="utf-8") as quiet:
            try:
                with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                    result = run(number, database, personal, out, work / "app")
            except Exception:
                traceback.print_exc(file=quiet)
                raise
        (out / f"leak-{number}.json").write_text(json.dumps(result, ensure_ascii=False, default=str), encoding="utf-8")
        print(f"db {number}: {numbers(result)}", file=public)
    except Exception as fault:
        print(f"fault: {type(fault).__name__} (details in the encrypted output)", file=public)
        code = 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
