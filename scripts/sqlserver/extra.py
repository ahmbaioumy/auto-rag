"""What the core check does not ask, run on the SQLite file and on the same data in SQL Server: lists, dates, empty values,
capital letters, rounding; a role without a table; a new column with a new row; the row limit; and, on the server only, the
switch off and on again, and no password anywhere."""
from __future__ import annotations

import contextlib
import sqlite3
import traceback
from pathlib import Path
from typing import Any

import real_start as real
import sqlsrv
import yaml

QUESTIONS = Path(__file__).resolve().parent / "extra.yaml"
NEW_COLUMN = "Channel"


def run(k: Any) -> Any:
    """`k` from the core check. Returns the right answer of the update question after the row added here."""
    spec = yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))[k.database]
    server = k.dialect == "sql_server"
    new_value = k.new_val

    def step(name: str, ok: bool, note: str) -> None:
        k.add_step(name, int(ok), int(not ok), 0, 0.0, note, fatal=not ok)

    def guarded(name: str, call: Any) -> None:
        try:
            call()
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            with contextlib.suppress(Exception):
                k.reader.screenshot(path=str(k.out / f"crash-{name}.png"), full_page=True)
            step(name, False, f"{type(exc).__name__}: {str(exc)[:300]}")

    def say(page: Any, question: str) -> tuple[str, str, str]:
        page.goto(k.url + "/chat")
        kind, answer, whole = k.ask(page, question)
        k.seen.append(("extra", whole))
        return kind, answer, whole

    def lists() -> None:
        kinds = [say(k.reader, question)[0] for question in spec["lists"]]
        step("extra_lists", "error" not in kinds, f"{len(kinds)} questions, answered {kinds.count('result')}, "
             f"error cards {kinds.count('error')}")

    def without_table() -> None:
        rule = spec["without"]
        person, _ticked = k.make_user("less", "less_one", k.password(), k.password(), True, without=rule["table"])
        denied, _answer, whole = say(person, rule["denied"])
        allowed, answer, _whole = say(person, rule["allowed"])
        with contextlib.closing(sqlite3.connect(k.sqlite_path)) as conn:
            want = conn.execute(rule["allowed_sql"]).fetchone()[0]
        person.context.close()
        step("extra_role_without_table", denied == "refusal" and allowed == "result" and real.shows(answer, want),
             f"denied={denied} allowed={allowed} want={want} got={answer[:60]!r} {whole[:80]!r}")

    def new_column() -> None:
        nonlocal new_value
        rule = spec["new_column"]
        for statement in (f'ALTER TABLE "{rule["table"]}" ADD COLUMN {NEW_COLUMN} TEXT',
                          f"UPDATE \"{rule['table']}\" SET {NEW_COLUMN} = 'online' WHERE {rule['where']}", rule["new_row"]):
            with contextlib.closing(sqlite3.connect(k.sqlite_path)) as conn, conn:
                conn.execute(statement)
        if server:
            sqlsrv.execute(k.database, f'ALTER TABLE {sqlsrv.SCHEMA}."{rule["table"]}" ADD {NEW_COLUMN} nvarchar(50) NULL')
            sqlsrv.execute(k.database, f"UPDATE {sqlsrv.SCHEMA}.\"{rule['table']}\" SET {NEW_COLUMN} = 'online' WHERE {rule['where']}")
            sqlsrv.execute(k.database, rule["new_row"])
        done = k.update()
        after = say(k.reader, spec["lists"][0])[0]  # recorded: what an update does to a question that was answered
        with contextlib.closing(sqlite3.connect(k.sqlite_path)) as conn:
            new_value = conn.execute(rule["count_sql"]).fetchone()[0]
        kind, answer, _whole = say(k.reader, rule["count_question"])
        say(k.reader, rule["column_question"])  # recorded only: a new column may first need the admin's yes
        if rule["count_question"] != k.update_question:  # the caller's later question counts another table
            with contextlib.closing(sqlite3.connect(k.sqlite_path)) as conn:
                kept = conn.execute(k.update_sql).fetchone()[0]
        else:
            kept = new_value
        step("extra_new_column_and_row", done and kind == "result" and real.shows(answer, new_value),
             f"update completed={done} want={new_value} got={kind} {answer[:60]!r}; first list question then: {after}")
        new_value = kept

    def row_limit() -> None:
        from autorag import app_main
        from autorag.engine.config import ConfigService

        svc = ConfigService(user_config_path=app_main.settings_path(None, ConfigService()))
        before = svc.load().get("sources.max_rows_per_query")
        for limit, label in ((100, "low"), (before, "back")):
            svc.save({"sources": {"max_rows_per_query": limit}})
            k.restart()
            if label == "low":
                kinds = [say(k.reader, question)[0] for question in spec["many_groups"]]
                step("extra_row_limit", "error" not in kinds, f"limit {limit}: {kinds}")

    def many_shops() -> None:
        """More groups than the row limit lets through: 150 more shops with one sale each."""
        nonlocal new_value
        rule = spec["cut"]
        statements = []
        for i in range(1, rule["rows"] + 1):
            key = 1000000 + i
            statements += [f"INSERT INTO shops (shop_id, shop_name, town) VALUES ({100 + i}, 'Depot {i:03d}', 'Northby')",
                           f"INSERT INTO orders (order_id, shop_id, order_date) VALUES ({key}, {100 + i}, '2026-05-01')",
                           "INSERT INTO order_lines (line_id, order_id, product_id, sale_date, quantity, sales_amount) "
                           f"VALUES ({key}, {key}, 1, '2026-05-01', 1, {i})"]
        with contextlib.closing(sqlite3.connect(k.sqlite_path)) as conn, conn:
            for statement in statements:
                conn.execute(statement)
            new_value = conn.execute(k.update_sql).fetchone()[0]
            groups = conn.execute(rule["count_sql"]).fetchone()[0]
        if server:
            for statement in statements:
                sqlsrv.execute(k.database, statement)
        uncut, _answer, _whole = say(k.reader, rule["question"])  # the control: all groups, before the limit
        svc, before = settings("sources.max_rows_per_query")
        svc.save({"sources": {"max_rows_per_query": rule["limit"]}})
        k.restart()
        kind, _answer, whole = say(k.reader, rule["question"])
        svc.save({"sources": {"max_rows_per_query": before}})
        k.restart()
        told = "There are too many groups or periods" in whole  # no number, and never all rows as one unknown group
        step("extra_more_than_100_groups", uncut == "result" and kind == "refusal" and told,
             f"groups={groups} uncut={uncut} kind={kind} told={told} {whole[:200]!r}")

    def slow_query() -> None:
        """A table another session holds locked: the statement waits past the time limit; then it is released."""
        rule = spec["slow"]
        svc, before = settings("sources.query_timeout_sec")
        svc.save({"sources": {"query_timeout_sec": rule["timeout_sec"]}})
        k.restart()
        with contextlib.closing(sqlite3.connect(k.sqlite_path)) as conn:
            want = conn.execute(rule["sql"]).fetchone()[0]
        holder = sqlsrv.connect(k.database)
        try:
            holder.autocommit = False
            with holder.cursor() as cur:
                cur.execute(f"SELECT TOP 1 * FROM {sqlsrv.SCHEMA}.{rule['table']} WITH (TABLOCKX, HOLDLOCK)")
                cur.fetchall()
            kind, _answer, whole = say(k.reader, rule["question"])
        finally:
            holder.rollback()
            holder.close()
        again_kind, again, _whole = say(k.reader, rule["question"])
        svc.save({"sources": {"query_timeout_sec": before}})
        k.restart()
        told = "took too long to answer" in whole
        step("extra_slow_query", kind == "refusal" and told and again_kind == "result" and real.shows(again, want),
             f"locked: {kind} true reason={told} {whole[:200]!r}; released: {again_kind} want={want} got={again[:60]!r}")

    def settings(key: str) -> tuple[Any, Any]:
        from autorag import app_main
        from autorag.engine.config import ConfigService

        svc = ConfigService(user_config_path=app_main.settings_path(None, ConfigService()))
        return svc, svc.load().get(key)

    def switch(on: bool) -> None:
        k.page.goto(k.url + "/admin/model")
        k.page.select_option("select[name=sql_server_enabled]", "on" if on else "off")
        k.submit(k.page, "form[action='/admin/model/sql-server'] button")

    def switched_off() -> None:
        locked = "Reading a SQL Server database is switched off"
        question = spec["lists"][0]
        before = say(k.reader, question)  # after every change above: "on again" must read exactly the same
        switch(False)
        said: dict[str, bool] = {}
        kind, _answer, whole = say(k.reader, question)
        said["chat"] = kind == "refusal" and locked in whole
        k.page.goto(k.url + "/admin/sources?add=1&kind=sql_server")
        said["connect form gone"] = k.page.locator("#sql-source-form").count() == 0
        k.page.goto(k.url + "/admin/sources")
        k.submit(k.page, "form[action='/admin/sources/test-saved'] button")
        said["test"] = locked in k.page.inner_text("body")
        k.page.goto(k.url + "/admin/sources")
        k.submit(k.page, "form[action='/admin/sources/build'] button")
        state = k.wait_build()
        said["build"] = state == "failed" and real.build_state().get("reason") == "MSG-REP-CLI-locked"
        said["update"] = not k.update()
        k.page.goto(k.url + "/admin/update")
        said["update says why"] = real.text("UI-SOURCE-SQL-LOCKED") in k.page.inner_text("body")
        for path in ("/admin", "/admin/data", "/admin/understood", "/admin/users", "/admin/sources", "/chat"):
            response = k.page.goto(k.url + path)
            said["page " + path] = response is not None and response.status == 200
        k.restart()  # started while off
        kind, _answer, whole = say(k.reader, question)
        said["chat after a restart"] = kind == "refusal" and locked in whole
        for path in ("/admin", "/admin/data", "/admin/sources"):
            response = k.page.goto(k.url + path)
            said["restarted " + path] = response is not None and response.status == 200
        switch(True)
        kind, answer, whole = say(k.reader, question)
        said["on again"] = (kind, answer) == before[:2]
        wrong = [name for name, ok in said.items() if not ok]
        step("switch_off_and_on", not wrong, "all refused with the reason, on again answers" if not wrong else f"failed: {wrong}")

    def no_password() -> None:
        secrets_ = [sqlsrv.PASSWORDS[sqlsrv.READER], sqlsrv.PASSWORDS[sqlsrv.WRITER]]
        needles = [text.encode(codec) for text in secrets_ for codec in ("utf-8", "utf-16-le")]
        found, looked = [], 0
        for path in k.work.rglob("*"):
            if path.is_file() and path.suffix.lower() not in (".gguf", ".exe", ".dll", ".zip"):
                with contextlib.suppress(OSError):
                    raw = path.read_bytes()
                    looked += 1
                    if any(n in raw for n in needles):
                        found.append(path.name)
        if any(secret in text for secret in secrets_ for _where, text in k.seen):
            found.append("a page")
        step("no_password_anywhere", not found, f"{looked} files and {len(k.seen)} pages; found in {found[:5]}")

    guarded("extra_lists", lists)
    if "cut" in spec:
        guarded("extra_more_than_100_groups", many_shops)
    guarded("extra_role_without_table", without_table)
    guarded("extra_new_column_and_row", new_column)
    guarded("extra_row_limit", row_limit)
    if server:
        if "slow" in spec:
            guarded("extra_slow_query", slow_query)
        guarded("switch_off_and_on", switched_off)
        guarded("no_password_anywhere", no_password)
    return new_value
