"""Loop proof rows 13a/13b: a database that declares NO keys. Connect, Build, confirm the links on the page as an admin does,
ask over linked tables, compare with own SQL. Test tool only."""
from __future__ import annotations

import contextlib
import shutil
import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

import result_test as rt

SPEC = yaml.safe_load(Path(__file__).with_name("nokeys.yaml").read_text(encoding="utf-8"))


def strip_keys(source: Path, target: Path) -> None:
    """The same tables, declared types and rows; no primary key, foreign key, unique constraint or index."""
    with contextlib.closing(sqlite3.connect(target)) as conn:
        conn.execute("ATTACH DATABASE ? AS old", (str(source),))
        with conn:
            for (table,) in conn.execute("SELECT name FROM old.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
                columns = conn.execute(f'PRAGMA old.table_info("{table}")').fetchall()
                spec = ", ".join(f'"{c[1]}" {c[2]}' + (" NOT NULL" if c[3] else "") for c in columns)
                conn.execute(f'CREATE TABLE main."{table}" ({spec})')
                conn.execute(f'INSERT INTO main."{table}" SELECT * FROM old."{table}"')


def make_own(target: Path) -> None:
    """Invented: clients, orders, order lines, goods. Keys are named differently on both sides, types differ, none declared."""
    with contextlib.closing(sqlite3.connect(target)) as conn, conn:
        conn.execute("CREATE TABLE clients (client_no SMALLINT NOT NULL, client_label TEXT NOT NULL, town TEXT)")
        conn.execute("CREATE TABLE goods (goods_code TINYINT NOT NULL, goods_title TEXT NOT NULL)")
        conn.execute("CREATE TABLE orders (order_no INT NOT NULL, cust_ref INTEGER NOT NULL, order_date TEXT, amount DECIMAL(10,2))")
        conn.execute("CREATE TABLE order_lines (line_id BIGINT NOT NULL, ord_ref BIGINT NOT NULL, article_ref MEDIUMINT NOT NULL, "
                     "pieces INTEGER)")
        names = "Alder Birch Cedar Damson Elder Fir Gorse Hazel Ivy Juniper Larch Maple".split()
        things = "anvil bucket chisel drill easel funnel grater hammer inkpad jigsaw".split()
        conn.executemany("INSERT INTO clients VALUES (?,?,?)",
                         [(101 + i, f"{names[i % 12]} {('works', 'store')[i // 12]}", ("Easton", "Weston", "Norton")[i % 3])
                          for i in range(20)])
        conn.executemany("INSERT INTO goods VALUES (?,?)", [(11 + i, things[i]) for i in range(10)])
        conn.executemany("INSERT INTO orders VALUES (?,?,?,?)",
                         [(5001 + i, 101 + (i * i + 3 * i) % 20, f"2025-{1 + i % 12:02d}-{1 + i % 27:02d}", 20 + (i * 37) % 400 + 0.5)
                          for i in range(60)])
        conn.executemany("INSERT INTO order_lines VALUES (?,?,?,?)",
                         [(90001 + i, 5001 + (i * 7) % 60, 11 + (i * i) % 10, 1 + i % 9) for i in range(110)])


def grade_list(loop: Any, got: dict[str, Any], key: list[tuple[Any, ...]]) -> str:
    """A two-column list is shown cell by cell (header, name, value, ...): every name with exactly its value and no other line."""
    lines = [line.strip() for line in got["answer"].splitlines() if line.strip()]
    wanted = {str(name): Decimal(str(value)) for name, value in key}
    shown = {lines[i]: number(lines[i + 1]) for i in range(len(lines) - 1) if lines[i] in wanted}
    if shown == wanted and sum(number(line) is not None for line in lines) == len(wanted):
        return rt.STRINGS["verdict_right"]
    return loop.verdict(got, key)


def make_bakery(target: Path) -> None:
    """Invented, nothing declared: 2000 sales and a parent table of only 5 rows."""
    kinds = ("plain loaf", "rye loaf", "seed loaf", "sour loaf", "milk loaf")
    staff = "Alder Birch Cedar Damson Elder Fir Gorse Hazel Ivy Juniper Larch Maple".split()
    with contextlib.closing(sqlite3.connect(target)) as conn, conn:
        conn.execute("CREATE TABLE loaf_kind (loaf_kind_id INTEGER, kind_label TEXT)")
        conn.execute("CREATE TABLE crumb_sale (crumb_sale_id INTEGER, crumb_sale_date DATE, loaf_kind_id INTEGER, "
                     "oven_branch_id INTEGER, loaves INTEGER, sale_amount DECIMAL(10,2), paid_date DATE, rating INTEGER, "
                     "batch_code TEXT, served_by TEXT)")
        conn.executemany("INSERT INTO loaf_kind VALUES (?,?)", list(enumerate(kinds, 1)))
        conn.executemany("INSERT INTO crumb_sale VALUES (?,?,?,?,?,?,?,?,?,?)", [
            (i, f"{2024 + i % 2}-{1 + i % 12:02d}-{1 + i % 27:02d}", 1 + (i * i + i // 3) % 5, 1 + i % 7, 1 + i % 9,
             5 + (i * 37) % 90 + 0.25, f"{2024 + i % 2}-{1 + i % 12:02d}-28", 1 + i % 5, f"B{i % 40}", staff[i % 12])
            for i in range(1, 2001)])


def number(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(",", ""))
    except ArithmeticError:
        return None


def run(loop: Any, part: str) -> None:
    """One database, one row. `loop` is loop_proof.Loop with the admin's browser and the app already started."""
    spec = SPEC[part]
    row = {"chinook": "13a", "own": "13b", "bakery": "13c"}[part.split("-", 1)[1]]
    facts: dict[str, Any] = {}

    def links() -> list[list[str]]:
        loop.page.goto(loop.url + "/admin/data")
        return loop.page.locator("li[data-state]").evaluate_all(
            "els => els.map(e => { const p = e.querySelectorAll('p'); return [p[0].textContent, e.dataset.state,"
            " p[1] ? p[1].textContent : '']; })")

    def work() -> str:
        loop.first_admin()
        loop.connect()
        loop.choose_tables()
        loop.build()
        loop.go("/admin/data")
        offered = links()
        for text, state, why in offered:
            loop.say(f"LINK offered {state} | {text} | {why}")
        review = "form[action='/admin/data/confirm'] button"  # the source review, confirmed as an admin does
        if loop.has(review):
            loop.click(review)
        recommended = "form[action='/admin/data/recommended'] button"
        if loop.has(recommended):
            loop.click(recommended)
        yes = []
        for pair in spec["true_links"]:  # the admin says Yes to the real links that still wait
            child, parent = pair.split(">")
            found = None
            for item in loop.page.locator("li[data-state]").all():
                line = item.locator("p").first.text_content() or ""
                left, _, right = line.partition("\u2192")
                if left.strip().casefold().endswith(" " + child.casefold()) and right.strip().casefold() == parent.casefold():
                    found = item
                    break
            if found is None:
                yes.append(f"{pair} NOT OFFERED")
                continue
            state = found.get_attribute("data-state")
            if state != "confirmed":
                button = found.locator("form:has(input[name=choice][value=accept]) button")
                if not button.count():
                    yes.append(f"{pair} {state}, no Yes button")
                    continue
                reference = found.get_attribute("data-reference")
                folded = loop.page.locator(f"details:has(li[data-reference='{reference}'])")
                if folded.count() and not button.is_visible():
                    folded.locator("summary").click()
                    loop.clicks += 1
                loop.clicks += 1
                with loop.page.expect_navigation():
                    button.click()
                yes.append(f"{pair} confirmed by Yes")
            else:
                yes.append(f"{pair} confirmed already")
        after = links()
        for text, state, why in after:
            loop.say(f"LINK after {state} | {text} | {why}")
        real_links = [a for a in after if any(a[0].strip().casefold().endswith(p.split('>')[1].casefold()) and
                                              (" " + p.split('>')[0].casefold() + " ") in a[0].casefold() for p in spec["true_links"])]
        facts.update(offered=len(offered), confirmed=sum(a[1] == "confirmed" for a in after),
                     usable=sum(a[1] in ("confirmed", "unconfirmed") for a in after), true=yes)
        for _text, state, why in real_links:
            loop.say(f"TRUE-LINK {state} | {_text} | {why}")
        loop.rights_step()
        loop.asker = loop.person(loop.settings_admin, loop.passwords["admin"])
        right, answers = 0, []
        for number in range(1, len(loop.questions) + 1):
            got = loop.ask(loop.asker, number)
            key = loop.key(number)
            verdict = grade_list(loop, got, key)
            loop.say(f"ANSWER {part} Q{number} {verdict} {got['seconds']} s | {got['question']} | {got['answer'][:400]!r} | "
                     f"id={got['message_id']} | key={str(sorted(key, key=lambda r: -r[1])[:5])[:300]}")
            loop.picture_of(loop.asker, f"{part}-q{number}")
            loop.stop_on_wrong(got, verdict, key)
            right += loop.is_right(verdict)
            answers.append(f"Q{number} {verdict}" + ("" if loop.is_right(verdict) else f" ({got['message_id']}: {got['answer'][:160]})"))
        note = (f"links offered {facts['offered']}, confirmed {facts['confirmed']}, in use {facts['usable']}; real links: "
                f"{'; '.join(yes)} | {right} of {len(loop.questions)} right: {'; '.join(answers)}")
        if right != len(loop.questions):
            raise loop.Fails(note)
        return note

    loop.step(row, work)
    loop.take_question_pictures()


def prepare(loop: Any, part: str) -> None:
    """The database and the questions of this part (before the app starts)."""
    spec = SPEC[part]
    if "own" in part:
        make_own(loop.database)
    elif "bakery" in part:
        make_bakery(loop.database)
    else:
        source = loop.database.with_name("declared.sqlite")
        data = rt._read_yaml(rt.ROOT / spec["source"])
        rt._download_source(data, source, loop.settings)
        strip_keys(source, loop.database)
    with contextlib.closing(sqlite3.connect(loop.database)) as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        assert not any(conn.execute(f'PRAGMA foreign_key_list("{t}")').fetchall() or
                       any(c[5] for c in conn.execute(f'PRAGMA table_info("{t}")')) for t in tables), "a key is still declared"
    loop.questions = [{"question": q["question"], "sql": q["sql"], "kind": "list", "answerable": "yes",
                       "allowed_period_wording": [], "required_terms": []} for q in spec["questions"]]
