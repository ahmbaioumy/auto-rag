"""The large question sets through the JOINED app's own published layer.

The database is connected, built, answered (the suggested answer of every question page) and published in the started app as
in real_flow.py. Then the app's own start runs once more in this process with a server that asks instead of serving: the
engine, the published layer and the AI are the app's, the judging is scripts/bench/chatmeasure.py's.

    python scripts/web/real_sets.py car_retails|beer_factory|books|superstore|topic|third OUTPUT-FOLDER 8b SQLITE-DIR
    python scripts/web/real_sets.py cc_a|cc_b|telecom|food|fintech|market OUTPUT-FOLDER 8b ANY-DIR

The last line are the invented companies of scripts/fields; scripts/fields/report.py adds their results up PER FIELD.
SETS_LIMIT=N asks only the first N questions (a proof that data, keys and walk work, never a score).
"""
from __future__ import annotations

import collections
import json
import os
import re
import shutil
import sqlite3
import statistics
import sys
import time
import traceback
from contextlib import closing
from pathlib import Path

import real_flow as rf
import real_start as rs

sys.path[:0] = [str(rf.ROOT), str(rf.ROOT / "scripts" / "bench")]


def question_set(name: str, sqlite_dir: Path, work: Path) -> tuple[list[dict], list[Path]]:
    """(questions, the database files the app connects)."""
    from scripts.fields import sets as fields

    bench = rf.ROOT / "scripts" / "bench"
    if name in fields.COMPANIES:
        rows, path = fields.build(name, work)
        return rows, [path]
    if name == "third":
        import chatmeasure as C

        C.made_up(work)
        return json.loads((bench / "third_questions.json").read_text(encoding="utf-8")), [work / "repairs.sqlite"]
    if name == "topic":
        from autorag.tests import topic_calls as tc
        from scripts.coredata import expected

        files = sorted(tc.sources(work, 100).values())
        rows = []
        for record in expected.build_expected(calls_per_month=100):
            value = record["answer"]
            if isinstance(value, list):
                key = [tuple(item.values()) for item in value]
            elif isinstance(value, dict) and "first" in value:
                key = [(value["first"],), (value["second"],)]
            elif isinstance(value, dict):
                key = [tuple(value.values())]
            else:
                key = [(value,)] if value is not None else []
            rows.append({"id": record["id"], "sentence": record["question"], "key": key,
                         "kind": "answer" if record["expect"] == "calculate" else "refuse"})
        return rows, files
    every = [r for f in ("hard.json", "new.json") for r in json.loads((sqlite_dir / f).read_text(encoding="utf-8"))]
    return [r for r in every if r["database"] == name], [sqlite_dir / f"{name}.sqlite"]


class Sets(rf.Flow):
    most_questions = 400
    company = None  # a module of scripts/fields: the walk then answers identity and "state" questions as is true of its data

    def own_pick(self, page, title: str) -> str | None:
        if self.company is None:
            return None
        said = page.locator("main article").first.inner_text()
        named = [t for t in self.company_tables if re.search(rf"\b{t}\b", said)]
        column = re.match(r'Can "([^"]+)" tell', title)
        if column and page.locator("button[name=choice][value=no]").count():
            true_key = bool(named) and all(self.company.KEYS.get(t) == column[1] for t in named)
            print(f"IDENTITY {column[1]} in {named}: {'yes' if true_key else 'no'}", flush=True)
            return f"button[name=choice][value={'yes' if true_key else 'no'}]"
        if page.locator("button[name=choice][value=snapshot]").count() and named and set(named) <= set(self.company.STATES):
            return "button[name=choice][value=snapshot]"
        return None

    def __init__(self, out: Path, size: str, files: list[Path]) -> None:
        super().__init__(out, size)
        self.files = files

    def install(self) -> None:
        super().install()
        copies = []
        for at, source in enumerate(self.files):
            target = rf.BASES / f"set{at}_{source.name}"
            shutil.copyfile(source, target)
            copies.append(target)
        self.files = copies
        self.database = self.truth = copies[0]
        self.tables = self.count(copies[0])

    @staticmethod
    def count(database: Path) -> int:
        with closing(sqlite3.connect(database)) as db:
            return db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchone()[0]

    def step_ai(self) -> None:
        super().step_ai()
        page = self.admin
        self.go(page, "/admin/model")
        page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
        page.select_option("select[name=confirm_way]", "on")
        self.press(page, "form[action='/admin/model/settings'] > button", 60_000)
        self.ok("the administrator switches 'ask me to confirm' on", "saved=1" in page.url, page.url)

    def more_sources(self) -> None:
        for at, database in enumerate(self.files[1:], 2):
            page = self.admin
            self.sources_open()
            self.press(page, "a[href*='add=1']")
            if page.locator("a[href*='kind=database']").count():
                self.press(page, "a[href*='kind=database']")
            self.press(page, "a[href*='kind=sqlite']")
            page.fill("#sqlite-name", f"{rs.SOURCE_ID}_{at}")
            page.fill("#sqlite-database", str(database))
            self.press(page, "#sqlite-source-form button[type=submit]", 60_000)
            for box in page.locator("form[action='/admin/sources/choice'] input[type=checkbox]").all():
                if not box.is_checked():
                    box.check()
            self.press(page, self.button(page, "UI-SOURCE-SAVE-TABLES"))
            self.ok(f"database {at} connected", rs.text("UI-SOURCE-TABLES-DONE") in page.locator("main").inner_text())

    def publish_layer(self) -> None:
        with self.part("start and first password"):
            self.start()
            self.first_password()
        with self.part("step 1 AI"):
            self.step_ai()
        with self.part("new way of reading"):
            self.new_way()
        with self.part("step 2 data"):
            self.step_data()
            self.more_sources()
        with self.part("step 3 build"):
            self.press_build()
            state = self.wait_build("22-build-first", 5400)
            self.ok("step 3: the first build ends ready", state == "ready", f"{state} in {self.run.timing['22-build-first']} s")
        with self.part("step 3 questions and publish of the figures"):
            self.questions_and_publish()
        if self.published:
            with self.part("confirm data"):
                self.confirm_figures()
            with self.part("the administrator's rights"):
                self.go(self.admin, "/admin/users")
                own = self.admin.locator("tr#my-account td").nth(1).inner_text().split(",")[0].strip()
                self.press(self.admin, self.rights_form(own).locator("button[name=all_source]").first)


def measure(parts, rows: list[dict], files: list[Path], name: str, out: Path) -> None:
    import aiprobe as A
    import chatmeasure as C
    import runner as R

    A.STEP_SECONDS = 400
    answers = parts.answers
    began = time.monotonic()
    while answers._ai.ready_adapter() is None and time.monotonic() - began < 600:  # noqa: SLF001
        time.sleep(2)
    engine, ai = answers._engine, answers._ai  # noqa: SLF001
    if engine is None or ai.ready_adapter() is None:
        raise RuntimeError(f"the app has no engine or no AI: engine={engine is not None}")
    user = next(p for p in parts.auth.one_user_per_role_set() if parts.auth.is_admin(p))
    asked = C.Asked(engine, user, ai)
    try:  # what the layer holds and what the AI is shown: the causes in GAP.md are read from these two files
        catalogue = engine.catalogue_now()
        (out / f"layer-{name}.json").write_text(json.dumps(
            {"entries": [[e.table, e.column, str(e.kind), e.name, str(e.role)] for e in catalogue.entries],
             "absent_tables": list(getattr(catalogue, "absent_tables", ()))}, indent=1, default=str), encoding="utf-8")
        (out / f"cards-{name}.txt").write_text("\n".join(engine._confirm_way.beginnings(user, ai)), encoding="utf-8")  # noqa: SLF001
    except Exception:  # noqa: BLE001 - the measurement itself goes on
        traceback.print_exc()
    by_id = {r["id"]: r for r in rows}

    def root(row: dict) -> str:
        while row.get("after") in by_id:
            row = by_id[row["after"]]
        return str(row["id"])

    records = []
    for row in rows[:int(os.environ.get("SETS_LIMIT") or len(rows))]:
        try:
            if name == "topic":
                kind, key, doubt = row["kind"], row["key"], ""
            else:
                kind = R._sql_kind(row)  # noqa: SLF001
                key, doubt = R._key(files[0], row)  # noqa: SLF001
            doubt = row.get("doubtful_key") or doubt
            if doubt:
                raise RuntimeError(f"doubtful key: {doubt}")
            if name != "topic" and kind == "answer":
                key = C.with_ties(files[0], str(row.get("sql") or row.get("expected")), key)
            record = A.limited(asked.ask, row["sentence"], root(row), kind, key)
            record.update(kind=kind, key=[list(k) for k in key[:12]], first=C.first_of(record))
        except Exception as error:  # noqa: BLE001 - one broken question is shown as such, the rest still runs
            traceback.print_exc()
            record = {"outcome": "fault", "first": "fault", "fault": f"{type(error).__name__}: {error}"[:300]}
        record.update(id=row["id"], sentence=row["sentence"], expected_sql=row.get("sql") or row.get("expected"))
        records.append(record)
        (out / f"set-{name}.json").write_text(json.dumps(records, indent=1, default=str), encoding="utf-8")
        print(f"SENT {row['id']} [{record.get('kind')}: {record['outcome']} first={record['first']}] {record.get('seconds')}s "
              f"{record.get('message_id')} {str(record.get('reply', ''))[:200]!r}", flush=True)
    firsts = collections.Counter(r["first"] for r in records)
    at_once = sum(r["outcome"] == "wrong" and "offered" not in r for r in records)  # a figure shown without a click
    seconds = [r["seconds"] for r in records if "seconds" in r] or [0]
    print(f"SCORE {name} of {len(records)}: first button right {firsts['right']}, wrong {firsts['wrong']}, refused "
          f"{firsts['refused']}, fault {firsts['fault']}; wrong at once {at_once}; seconds median "
          f"{statistics.median(seconds)} slowest {max(seconds)}", flush=True)


def _keep_log(out: Path) -> None:
    log = rf.DATA / "app.log"
    if log.exists():
        (out / "server.log").write_text(rs.redact(log.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
    for other in rf.DATA.rglob("*.log"):  # the model server's own log: why it ended
        if other.name != "app.log":
            kept = rs.redact(other.read_text(encoding="utf-8", errors="replace"))
            (out / f"model-{other.name}").write_text(kept[-200_000:], encoding="utf-8")


def main(name: str, out: Path, size: str, sqlite_dir: Path) -> int:
    from playwright.sync_api import sync_playwright

    from scripts.fields import sets as fields

    work = out / "work"
    work.mkdir(parents=True, exist_ok=True)
    rows, files = question_set(name, sqlite_dir, work)
    flow = Sets(out, size, files)
    if name in fields.COMPANIES:
        flow.company, flow.company_tables = fields.company(name), list(fields.generate(name))
    try:
        flow.install()
        with sync_playwright() as pw:
            flow.browser = pw.chromium.launch()
            flow.admin = flow.new_page()
            flow.publish_layer()
            flow.browser.close()
    finally:
        flow.stop()
        flow.run.write()
        _keep_log(out)  # also when the layer could not be made: the reason is in it
    red = [s["step"] for s in flow.run.steps if not s["works"]]
    if name in fields.COMPANIES:  # that check names a column of the walk's own database
        red = [step for step in red if step != "the personal column is listed as private"]
    print("SETUP RED " + json.dumps(red), flush=True)
    if not flow.published:
        print(f"SET {name}: the app could not carry it: no published figures (see the steps above)", flush=True)
        return 1
    from autorag import app_main

    failed: list[str] = []

    class Ask:
        def __init__(self, parts) -> None:
            self.parts = parts

        def serve(self) -> None:
            try:
                measure(self.parts, rows, flow.files, name, out)
            except Exception as error:  # noqa: BLE001
                traceback.print_exc()
                failed.append(type(error).__name__)

        def shutdown(self) -> None:
            return

    code = app_main.run(Ask)
    _keep_log(out)
    return code or int(bool(failed))


if __name__ == "__main__":
    rs.configure_utf8_output()
    out_dir = Path(sys.argv[2]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main(sys.argv[1], out_dir, sys.argv[3], Path(sys.argv[4]).resolve()))
