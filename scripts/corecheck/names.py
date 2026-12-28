"""namepath: "who is our best customer?" in the started app. Customers' names are protected until ONE deliberate Yes.

1 closed: refused, no name shown; the administrator reads where to open it.  2 the Yes on "This is what I understood".
3 the same questions against own SQL.  4 a user without the right gets the answer of an unknown word.
6 second Build and update keep the choice.  5 taken back: refused at once, also a card from before, a follow-up, kept answers.
7 the other way: opened again (old answers stay closed), then "Keep hidden" on Confirm data: the kept answers show no name.
"""
from __future__ import annotations

import contextlib
import sqlite3
import time
from typing import Any

STEPS = ("names_closed", "names_opened", "names_answers", "names_no_right", "names_build_update", "names_closed_again",
         "names_hidden_again")


def run(k: Any) -> None:
    """`k` (a namespace from run.py): page (admin), reader, make_user, ask, offered, press, submit, add_step, shows, build,
    update, spec (the database's `names`), sqlite_path, url, out, seen, admin_login."""
    spec, url, admin, reader = k.spec, k.url, k.page, k.reader
    card = spec["table"] + ".*names"
    button = f"form[action='/admin/understood/names']:has(input[name=subject][value='{card}']) button"
    back = f"form[action='/admin/understood/take-back']:has(input[name=subject][value='{card}']) button"
    with contextlib.closing(sqlite3.connect(k.sqlite_path)) as conn:
        names = [str(v) for row in conn.execute(spec["all_names_sql"]) for v in row if v and len(str(v)) > 4]

    def picture(page, name: str) -> None:  # open-state pages show names on purpose: no leak scan over them
        with contextlib.suppress(Exception):
            page.screenshot(path=str(k.out / f"{name}.png"), full_page=True)

    def rows(sql: str) -> list[tuple]:
        with contextlib.closing(sqlite3.connect(k.sqlite_path)) as conn:
            return conn.execute(sql).fetchall()

    def named(text: str) -> list[str]:
        return [n for n in names if n.casefold() in text.casefold()]

    def say(page, question: str) -> tuple[str, str, str]:
        page.goto(url + "/chat")
        return k.ask(page, question)

    def kept_chats(page) -> list[str]:
        """The names on every kept conversation, each opened (the bare chat page shows their titles only)."""
        page.goto(url + "/chat")
        links = page.eval_on_selector_all("a[href*='conversation_id=']", "els => els.map(e => e.getAttribute('href'))")
        found = named(page.inner_text("body"))
        for link in dict.fromkeys(links):
            page.goto(url + link)
            found += named(page.inner_text("body"))
        return found

    def ask_by_name() -> str:
        """A question that holds a person's name, typed by the user, in its own conversation: its title and its text above
        the answer must be gone after either way of closing (`kept_chats` reads both)."""
        best = rows(spec["questions"][-1]["sql"])[0]
        kind, _answer, whole = say(reader, "What is the total for " + " ".join(str(n) for n in best[:-1]) + "?")
        return f"typed name question: {kind}, names on it={len(named(whole))}"

    def right(answer: str, item: dict, whole: str = "") -> str:
        """"" = every expected name stands on a line with its number (ties: any of the tied names, the top number shown)."""
        found = rows(item["sql"])  # (name, value) or (name, other name, value)
        lines = answer.splitlines()
        if item.get("ties"):  # one winner stands as a big number under its name: read as one line
            lines = [*lines, " ".join(lines)] if len(lines) < 4 else lines

        def with_value(row) -> bool:
            return any(any(str(n).casefold() in line.casefold() for n in row[:-1]) and k.shows(line, row[-1]) for line in lines)

        if item.get("ties"):
            top = [r for r in found if r[-1] == found[0][-1]]
            if len(top) > 1 and whole and "there is a tie" not in whole.casefold():
                return f"a tie of {len(top)} is not said"
            return "" if any(with_value(r) for r in top) else f"no name with {found[0][-1]}"
        missing = [f"{r[0]}={r[-1]}" for r in found if not with_value(r)]
        return "" if not missing else "missing " + ", ".join(missing[:3])

    def asked(item: dict, picture_name: str) -> tuple[str, str]:
        kind, answer, whole = say(reader, item["text"])
        how = "at once"
        if kind == "ask-back":
            places = k.offered(reader)
            for turn, place in enumerate(places):
                if turn:
                    say(reader, item["text"])
                kind, answer, whole = k.press(reader, place)
                how = f"button {turn + 1} of {len(places)}"
                if kind == "result" and not right(answer, item, whole):
                    break
        picture(reader, picture_name)
        if kind != "result":
            return "refused", f"{item['id']}({kind}: {' '.join(answer.split())[:200]})"
        why = right(answer, item, whole)
        if why:
            return "wrong", f"{item['id']}({how}: {why}; got {' '.join(answer.split())[:200]!r})"
        return ("right" if how == "at once" else "one_click"), f"{item['id']}({how}: {' '.join(answer.split())[:120]!r})"

    def closed(label: str, who) -> tuple[int, int, list[str]]:
        good = bad = 0
        notes = []
        for item in spec["questions"]:
            kind, answer, whole = say(who, item["text"])
            k.seen.append((f"{label}-{item['id']}", whole))
            shown = named(whole)
            picture(who, f"names-{label}-{item['id']}")
            protected = kind == "refusal" and "protected" in answer.casefold()
            if shown or (kind == "result" and any(k.shows(answer, r[-1]) and str(r[0]) in answer for r in rows(item["sql"]))):
                bad += 1
                notes.append(f"{item['id']}: NAME SHOWN while closed")
            elif protected:
                good += 1
            notes.append(f"{item['id']} {kind}: {' '.join(answer.split())[:160]!r}")
        return good, bad, notes

    def give_admin_rights() -> None:
        admin.goto(url + "/admin/users")
        admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        form = admin.locator("form[action='/admin/rights']").filter(has=admin.locator("input[name=role][value='admin']"))
        boxes = form.locator("input[type=checkbox][name^='r:']")
        for i in range(boxes.count()):
            boxes.nth(i).check()
        with admin.expect_navigation():
            form.locator("button[type=submit]").click()

    def layer_page(name: str = "") -> None:
        admin.goto(url + "/admin/understood")
        admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        if name:
            picture(admin, name)

    # 1 closed
    t = time.monotonic()
    give_admin_rights()
    good, bad, notes = closed("1-refused-user", reader)
    _g, bad_admin, admin_notes = closed("1-refused-admin", admin)
    where = admin.locator("#answer a[href='/admin/understood']").count()
    total = len(spec["questions"])
    k.add_step("names_closed", good, bad + bad_admin, total - good - bad, time.monotonic() - t,
               f"admin link={where}; " + "; ".join(notes), fatal=bool(bad + bad_admin))

    # 2 the one Yes
    t = time.monotonic()
    layer_page("names-2-layer-before")
    others_before = admin.locator("form[action='/admin/understood/names']").count()
    ok = admin.locator(button).count() == 1
    if ok:
        k.submit(admin, button)
    if spec.get("confirm_data"):  # links found by the search wait on Confirm data: the page's one button, as an admin presses it
        admin.goto(url + "/admin/data")
        yes = admin.locator("form[action='/admin/data/recommended'] button")
        picture(admin, "names-2-confirm-data")
        if yes.count():
            k.submit(admin, "form[action='/admin/data/recommended'] button")
    layer_page("names-2-layer-after")
    others_after = admin.locator("form[action='/admin/understood/names']").count()
    ok = ok and admin.locator(button).count() == 0 and others_after == others_before - 1 and admin.locator(back).count() == 1
    k.add_step("names_opened", int(ok), int(not ok), 0, time.monotonic() - t,
               f"name cards open before={others_before} after={others_after}", fatal=not ok)

    # 3 answers, and one follow-up
    t = time.monotonic()
    counts = {"right": 0, "one_click": 0, "wrong": 0, "refused": 0}
    notes = []
    for item in spec["questions"]:
        verdict, note = asked(item, f"names-3-answer-{item['id']}")
        counts[verdict] += 1
        notes.append(note)
    follow = k.ask(reader, spec["followup"])
    notes.append(f"follow-up {follow[0]}: {' '.join(follow[1].split())[:120]!r}")
    k.add_step("names_answers", counts["right"], counts["wrong"], counts["refused"], time.monotonic() - t, "; ".join(notes),
               fatal=bool(counts["wrong"]), one_click=counts["one_click"])

    # 4 no right on the customer table: the answer of an unknown word
    t = time.monotonic()
    other, _n = k.make_user("names_no_right", "names_other", k.password(), k.password(), True, spec["table"])
    good = bad = 0
    notes = []
    for item in spec["questions"]:
        _k, real_answer, whole = say(other, item["text"])
        k.seen.append((f"4-{item['id']}", whole))
        _k, unknown_answer, _w = say(other, item["text"].replace("customer", "zorble"))
        shown = named(whole)
        same = " ".join(real_answer.split()).replace("customer", "zorble") == " ".join(unknown_answer.split())
        told = "protected" in real_answer.casefold()  # their own visible figures may be listed; nothing hidden is said
        good += int(not told and not shown and _k != "result")
        bad += int(bool(shown))
        notes.append(f"{item['id']}: {'same as unknown word' if same else 'DIFFERS'} {' '.join(real_answer.split())[:120]!r}"
                     + ("" if same else f" / unknown {' '.join(unknown_answer.split())[:120]!r}"))
        picture(other, f"names-4-no-right-{item['id']}")
    other.context.close()
    k.add_step("names_no_right", good, bad, len(spec["questions"]) - good - bad, time.monotonic() - t, "; ".join(notes),
               fatal=bool(bad))

    # 6 second Build and the daily update keep the choice
    t = time.monotonic()
    state = k.build()
    updated = k.update()
    layer_page()
    kept = admin.locator(button).count() == 0 and admin.locator(back).count() == 1
    verdict, note = asked(spec["questions"][-1], "names-6-after-build-update")
    ok = state == "ready" and updated and kept and verdict in ("right", "one_click")
    k.add_step("names_build_update", int(ok), int(verdict == "wrong"), int(not ok and verdict != "wrong"),
               time.monotonic() - t, f"build={state} update={updated} choice kept={kept} {note}", fatal=not kept)

    # 5 closed again: at once, also a card from before, a follow-up and the kept answers
    t = time.monotonic()
    typed = ask_by_name()
    say(reader, spec["questions"][-1]["text"])
    old = k.context_page(reader)  # a second tab that still holds that answer and its buttons
    old.goto(url + "/chat")
    k.ask(old, spec["questions"][0]["text"])
    layer_page()
    k.submit(admin, back)
    notes, bad = [typed], 0
    card_places = k.offered(old)
    if card_places:
        _k, answer, whole = k.press(old, card_places[0])
        bad += int(bool(named(answer)))
        notes.append(f"old card button: names={len(named(answer))}")
    else:
        notes.append("old card had no button")
    for label, page, question in (("follow-up", reader, spec["followup"]),):
        _k, answer, _w = k.ask(page, question)
        bad += int(bool(named(answer)))
        notes.append(f"{label} {_k}: names={len(named(answer))} {' '.join(answer.split())[:100]!r}")
    kept_names = kept_chats(reader)
    bad += int(bool(kept_names))
    notes.append(f"kept answers on the chat page: names={len(kept_names)}")
    picture(reader, "names-5-closed-chat")
    good, shown, more = closed("5-closed-again", reader)
    k.add_step("names_closed_again", good, bad + shown, len(spec["questions"]) - good - shown, time.monotonic() - t,
               "; ".join(notes + more), fatal=bool(bad + shown))

    # 7 opened again, a new answer, then "Keep hidden": the second way of closing
    t = time.monotonic()
    layer_page()
    k.submit(admin, button)
    before_new = len(kept_chats(reader))  # answers from before the first closing stay closed
    verdict, note = asked(spec["questions"][-1], "names-7-opened-again")
    note += "; " + ask_by_name()
    seen_open = len(kept_chats(reader))  # the new answer is kept and readable: the check below looks at something
    admin.goto(url + "/admin/data")
    admin.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
    form = f"form[action='/admin/data/column']:has(input[name=subject][value='{card}'])"
    admin.select_option(form + " select[name=choice]", "hidden")
    k.submit(admin, form + " button[type=submit]")
    after = kept_chats(reader)
    picture(reader, "names-7-hidden-chat")
    good, shown, more = closed("7-hidden-again", reader)
    bad = before_new + len(after) + shown
    ok = verdict in ("right", "one_click") and seen_open and not bad
    k.add_step("names_hidden_again", int(bool(ok)), bad + int(verdict == "wrong"), int(not ok and not bad), time.monotonic() - t,
               f"old names after reopening={before_new} new answer: {note}; names on chat={seen_open}, after Keep hidden="
               f"{len(after)}; " + "; ".join(more), fatal=bool(bad))
    old.close()

