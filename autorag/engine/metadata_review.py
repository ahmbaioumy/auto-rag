"""One upload held apart until the admin decides; what was taken, and a history that is only added to."""
from __future__ import annotations

import contextlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping, Sequence

from autorag.engine.metadata_compare import TAKABLE, Comparison, compare_rows
from autorag.engine.metadata_contract import MetadataEntry, MetadataField
from autorag.engine.metadata_exchange import ImportedRow, _message

CHOSEN_FIELDS = ("description", "example", "unit", "code_meanings", "other_names")
ACTIONS = ("take", "keep", "clear", "own")


class MetadataReviewService:
    """`busy_timeout_seconds`: how long a second writer waits. Every method that takes `entries` takes them as the
    sources give them; what the admin has taken is laid over them here, inside the same transaction."""

    def __init__(self, path: str | Path, *, busy_timeout_seconds: float):
        self.path = Path(path)
        self.timeout = float(busy_timeout_seconds)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            for statement in (
                    "CREATE TABLE IF NOT EXISTS upload (id INTEGER PRIMARY KEY AUTOINCREMENT, rows_json TEXT NOT NULL,"
                    " uploaded_by TEXT NOT NULL, uploaded_at TEXT NOT NULL, status TEXT NOT NULL)",
                    "CREATE TABLE IF NOT EXISTS chosen (item_id TEXT NOT NULL, field_name TEXT NOT NULL, value TEXT,"
                    " content_revision TEXT NOT NULL, PRIMARY KEY(item_id, field_name))",
                    "CREATE TABLE IF NOT EXISTS history (id INTEGER PRIMARY KEY AUTOINCREMENT, upload_id INTEGER NOT NULL,"
                    " row_number INTEGER NOT NULL, row_hash TEXT NOT NULL, action TEXT NOT NULL, item_id TEXT NOT NULL,"
                    " field_name TEXT NOT NULL, old_value TEXT, new_value TEXT, actor_id TEXT NOT NULL,"
                    " decided_at TEXT NOT NULL)"):
                db.execute(statement)

    @contextlib.contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=self.timeout, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _upload(db) -> tuple[int, tuple[ImportedRow, ...], str] | None:
        found = db.execute("SELECT id,rows_json,status FROM upload ORDER BY id DESC LIMIT 1").fetchone()
        if found is None:
            return None
        rows = tuple(ImportedRow(values=row["values"], changed_by_excel=tuple(row["changed_by_excel"]))
                     for row in json.loads(found[1]))
        return found[0], rows, found[2]

    def has_pending_upload(self) -> bool:
        with self._connect() as db:
            found = self._upload(db)
        return found is not None and found[2] == "pending"

    def pending_upload_rows(self) -> tuple[ImportedRow, ...]:
        with self._connect() as db:
            found = self._upload(db)
        return found[1] if found else ()

    def stage_upload(self, rows: Sequence[ImportedRow], entries: Sequence[MetadataEntry], *, actor_id: str,
                     replace: bool = False) -> str:
        """"staged", or "replace_required" while an undecided upload waits. An example of a private column is not kept."""
        with self._connect() as db:
            found = self._upload(db)
            if found is not None and found[2] == "pending" and not replace:
                return "replace_required"
            current = self._lay_over(db, entries)
            private = {e.item_id for e in current if e.private}
            private_rows = {row.row_number for row in compare_rows(rows, current).rows if row.item_id in private}
            private_names = {(e.item.value or "").casefold() for e in current if e.private}
            serial = []
            for number, row in enumerate(rows, 1):
                values = dict(row.values)
                if values.get("example") and (number in private_rows or values.get("item", "").casefold() in private_names):
                    values["example"] = ""
                serial.append({"values": values, "changed_by_excel": list(row.changed_by_excel)})
            db.execute("UPDATE upload SET status='replaced', rows_json='[]' WHERE status='pending'")
            db.execute("INSERT INTO upload (rows_json,uploaded_by,uploaded_at,status) VALUES (?,?,?,'pending')",
                       (json.dumps(serial, ensure_ascii=False), actor_id, self._now()))
        return "staged"

    def review(self, entries: Sequence[MetadataEntry]) -> tuple[tuple[MetadataEntry, ...], Comparison, dict[int, str]]:
        """(entries as they are now, the waiting file against them, row number -> what was last chosen for it)."""
        with self._connect() as db:
            current = self._lay_over(db, entries)
            found = self._upload(db)
            if found is None:
                return current, compare_rows((), current), {}
            chosen = dict(db.execute("SELECT row_number,action FROM history WHERE upload_id=? ORDER BY id", (found[0],)))
        return current, compare_rows(found[1], current), chosen

    def submit(self, choices: Mapping[int, tuple[str, ...]], entries: Sequence[MetadataEntry], *, actor_id: str,
               former: Mapping[int, str] | None = None) -> int:
        """row number -> (take | keep | clear | own, the hash the admin saw, the own text). `former`: what had been
        chosen for each row when it was shown. All or nothing; returns the rows taken."""
        with self._connect() as db:
            found = self._upload(db)
            if found is None:
                raise ValueError(_message("stale_comparison"))
            upload_id = found[0]
            current = self._lay_over(db, entries)
            by_id = {e.item_id: e for e in current}
            compared = {row.row_number: row for row in compare_rows(found[1], current).rows}
            taken = 0
            for number, (action, seen, *typed) in sorted(choices.items()):
                if action not in ACTIONS:
                    raise ValueError(_message("stale_comparison"))
                if db.execute("SELECT 1 FROM history WHERE upload_id=? AND row_number=? AND row_hash=? AND action=? AND"
                              " id=(SELECT MAX(id) FROM history WHERE upload_id=? AND row_number=?)",
                              (upload_id, number, seen, action, upload_id, number)).fetchone():
                    continue  # the same click again
                if former is not None:
                    last = db.execute("SELECT action FROM history WHERE upload_id=? AND row_number=? ORDER BY id DESC LIMIT 1",
                                      (upload_id, number)).fetchone()
                    if (last[0] if last else "") != former.get(number, ""):
                        raise ValueError(_message("stale_comparison"))  # another admin chose meanwhile
                row = compared.get(number)
                if row is None or row.comparison_hash != seen or row.item_id is None or row.group == "double":
                    raise ValueError(_message("stale_comparison"))
                entry = by_id[row.item_id]
                if action == "clear":
                    written = [(name, getattr(entry, name).value, None) for name in CHOSEN_FIELDS
                               if getattr(entry, name).approved]
                    db.execute("DELETE FROM chosen WHERE item_id=?", (entry.item_id,))
                elif action == "own":
                    text = typed[0].strip() if typed else ""
                    if not text:
                        raise ValueError(_message("stale_comparison"))
                    written = [("description", entry.description.value, text)]
                    db.execute("INSERT OR REPLACE INTO chosen VALUES (?,?,?,?)",
                               (entry.item_id, "description", text, entry.content_revision))
                    taken += 1
                else:
                    if row.group not in TAKABLE:
                        raise ValueError(_message("stale_comparison"))
                    written = [(c.field, c.old, c.new) for c in row.changes]
                    if action == "take":
                        for name, _old, new in written:
                            db.execute("INSERT OR REPLACE INTO chosen VALUES (?,?,?,?)",
                                       (entry.item_id, name, new, entry.content_revision))
                        taken += bool(written)
                for name, old, new in written:
                    db.execute("INSERT INTO history (upload_id,row_number,row_hash,action,item_id,field_name,old_value,"
                               "new_value,actor_id,decided_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                               (upload_id, number, seen, action, entry.item_id, name, old, new, actor_id, self._now()))
            decided = {row[0] for row in db.execute("SELECT row_number FROM history WHERE upload_id=?", (upload_id,))}
            open_rows = [r for r in compare_rows(found[1], self._lay_over(db, entries)).rows
                         if r.group in TAKABLE and r.changes and r.row_number not in decided]
            if decided and not open_rows:
                db.execute("UPDATE upload SET status='complete' WHERE id=?", (upload_id,))
        return taken

    def confirmed_entries(self, entries: Sequence[MetadataEntry]) -> tuple[MetadataEntry, ...]:
        with self._connect() as db:
            return self._lay_over(db, entries)

    @staticmethod
    def _lay_over(db, entries: Sequence[MetadataEntry]) -> tuple[MetadataEntry, ...]:
        chosen = {(row[0], row[1]): (row[2], row[3])
                  for row in db.execute("SELECT item_id,field_name,value,content_revision FROM chosen")}
        result = []
        for entry in entries:
            update = {}
            for name in CHOSEN_FIELDS:
                value, revision = chosen.get((entry.item_id, name), (None, None))
                if revision == entry.content_revision and not (name == "example" and entry.private):
                    update[name] = MetadataField(value=value, approved=True)
            if "description" in update:
                update.update(state="confirmed", origin="admin")
            result.append(entry.model_copy(update=update) if update else entry)
        return tuple(result)
