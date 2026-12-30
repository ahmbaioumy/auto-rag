"""Durable staging and atomic confirmation for one metadata upload."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Sequence

from autorag.engine.metadata_compare import ComparedRow, compare_rows, validate_decision
from autorag.engine.metadata_contract import MetadataEntry, MetadataField, MetadataRowDecision
from autorag.engine.metadata_exchange import ImportedRow, _message


class MetadataReviewService:
    def __init__(self, path: str | Path, *, busy_timeout_seconds: float):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS upload_state (upload_id INTEGER PRIMARY KEY CHECK(upload_id=1), rows_json TEXT NOT NULL, uploaded_by TEXT NOT NULL, uploaded_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending');
                CREATE TABLE IF NOT EXISTS metadata_choices (item_id TEXT NOT NULL, field_name TEXT NOT NULL, old_value TEXT, value TEXT, approved INTEGER NOT NULL, actor_id TEXT NOT NULL, decided_at TEXT NOT NULL, row_hash TEXT NOT NULL, decision_state TEXT NOT NULL, content_revision TEXT, PRIMARY KEY(item_id, field_name));
                CREATE TABLE IF NOT EXISTS upload_decisions (row_number INTEGER NOT NULL, field_name TEXT NOT NULL, item_id TEXT NOT NULL, row_hash TEXT NOT NULL, decision_state TEXT NOT NULL, value TEXT, actor_id TEXT NOT NULL, decided_at TEXT NOT NULL, PRIMARY KEY(row_number, field_name));
            """)
            upload_columns = {row[1] for row in db.execute("PRAGMA table_info(upload_state)")}
            if "status" not in upload_columns:
                db.execute("ALTER TABLE upload_state ADD COLUMN status TEXT NOT NULL DEFAULT 'pending'")
            columns = {row[1] for row in db.execute("PRAGMA table_info(metadata_choices)")}
            if "old_value" not in columns:
                db.execute("ALTER TABLE metadata_choices ADD COLUMN old_value TEXT")
            if "decision_state" not in columns:
                db.execute("ALTER TABLE metadata_choices ADD COLUMN decision_state TEXT NOT NULL DEFAULT 'taken'")
            if "content_revision" not in columns:
                db.execute("ALTER TABLE metadata_choices ADD COLUMN content_revision TEXT")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=busy_timeout_seconds, isolation_level="IMMEDIATE")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _now():
        from datetime import datetime, timezone
        return datetime.now(timezone.utc).isoformat()

    def has_pending_upload(self) -> bool:
        with self._connect() as db:
            return db.execute("SELECT 1 FROM upload_state WHERE upload_id=1 AND status='pending'").fetchone() is not None

    def _rows(self) -> tuple[ImportedRow, ...]:
        with self._connect() as db:
            found = db.execute("SELECT rows_json FROM upload_state WHERE upload_id=1").fetchone()
        if found is None:
            return ()
        return tuple(ImportedRow(values=row["values"], private=row["private"], left_out=row["left_out"],
                                 changed_by_excel=tuple(row["changed_by_excel"])) for row in json.loads(found[0]))

    def stage_upload(self, rows: Sequence[ImportedRow], entries: Sequence[MetadataEntry], *, actor_id: str,
                     replace: bool = False) -> str:
        # Ensure the submitted snapshot can be compared before replacing the existing upload.
        compare_rows(rows, entries)
        serial = [{"values": dict(row.values), "private": row.private, "left_out": row.left_out,
                   "changed_by_excel": list(row.changed_by_excel)} for row in rows]
        payload = json.dumps(serial, ensure_ascii=False, sort_keys=True)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT status FROM upload_state WHERE upload_id=1").fetchone()
            if existing and existing["status"] == "pending" and not replace:
                return "replace_required"
            db.execute("INSERT OR REPLACE INTO upload_state (upload_id,rows_json,uploaded_by,uploaded_at,status) VALUES (1,?,?,?,'pending')",
                       (payload, actor_id, self._now()))
            db.execute("DELETE FROM upload_decisions")
        return "staged"

    def pending_upload_rows(self) -> tuple[ImportedRow, ...]:
        return self._rows()

    def pending_rows(self, entries: Sequence[MetadataEntry]) -> tuple[ComparedRow, ...]:
        return compare_rows(self._rows(), entries).rows

    def submit_decisions(self, decisions: Sequence[MetadataRowDecision], entries: Sequence[MetadataEntry], *, actor_id: str) -> int:
        current_rows = self.pending_rows(entries)
        current = {row.item_id: row for row in current_rows if row.item_id}
        entry_by_id = {entry.item_id: entry for entry in entries}
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            upload = db.execute("SELECT status FROM upload_state WHERE upload_id=1").fetchone()
            if upload is None:
                raise ValueError(_message("stale_comparison"))
            prepared = []
            for decision in decisions:
                prior_receipts = [db.execute("SELECT row_hash,decision_state,value FROM upload_decisions WHERE item_id=? AND field_name=? ORDER BY row_number DESC LIMIT 1",
                                             (decision.item_id, field_decision.field_name)).fetchone()
                                  for field_decision in decision.fields]
                if decision.fields and all(receipt is not None and receipt[0] == decision.comparison_hash
                                           and receipt[1] == field_decision.state and receipt[2] == field_decision.value
                                           for receipt, field_decision in zip(prior_receipts, decision.fields)):
                    continue
                row = current.get(decision.item_id)
                if row is None or (not row.tick_all_eligible and row.group not in {"changed_by_excel", "contradicting", "outdated"}):
                    raise ValueError(_message("decision_mismatch"))
                validate_decision(decision, row)
                prepared.append((decision, row))
            changed = 0
            for decision, row in prepared:
                for field_decision in decision.fields:
                    if field_decision.state == "undecided":
                        continue
                    entry = entry_by_id[decision.item_id]
                    prior = getattr(entry, field_decision.field_name)
                    if field_decision.state == "kept_old":
                        value, approved = prior.value, prior.approved
                    elif field_decision.state == "cleared":
                        value, approved = None, True
                    else:
                        value, approved = field_decision.value, True
                    existing = db.execute("SELECT value,approved,actor_id,row_hash,decision_state FROM metadata_choices WHERE item_id=? AND field_name=?",
                                          (decision.item_id, field_decision.field_name)).fetchone()
                    record = (value, int(approved), field_decision.state, row.comparison_hash)
                    if existing and existing[3] == row.comparison_hash and (existing[0], existing[1], existing[4]) != (value, int(approved), field_decision.state):
                        raise ValueError(_message("stale_comparison"))
                    if existing and (existing[0], existing[1], existing[4]) == (value, int(approved), field_decision.state):
                        pass
                    else:
                        db.execute("INSERT OR REPLACE INTO metadata_choices (item_id,field_name,old_value,value,approved,actor_id,decided_at,row_hash,decision_state,content_revision) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                   (decision.item_id, field_decision.field_name, prior.value, value, int(approved), actor_id,
                                    self._now(), row.comparison_hash, field_decision.state, entry.content_revision))
                        changed += 1
                    db.execute("INSERT OR REPLACE INTO upload_decisions (row_number,field_name,item_id,row_hash,decision_state,value,actor_id,decided_at) VALUES (?,?,?,?,?,?,?,?)",
                               (row.row_number, field_decision.field_name, decision.item_id, row.comparison_hash,
                                field_decision.state, field_decision.value, actor_id, self._now()))
            saved_choices = db.execute("SELECT item_id,field_name,value,approved,content_revision FROM metadata_choices").fetchall()
            refreshed = compare_rows(self._rows(), self._apply_choices(entries, saved_choices)).rows
            actionable = {"changed", "unchanged", "changed_by_excel", "contradicting", "outdated"}
            pending = any(row.changes and row.group in actionable and any(
                (receipt := db.execute("SELECT 1 FROM upload_decisions WHERE row_number=? AND field_name=? AND item_id=? AND row_hash=?",
                                       (row.row_number, change.field, row.item_id, row.comparison_hash)).fetchone()) is None
                for change in row.changes) for row in refreshed)
            if not pending:
                db.execute("UPDATE upload_state SET status='complete' WHERE upload_id=1")
        return changed

    def confirmed_entries(self, entries: Sequence[MetadataEntry]) -> tuple[MetadataEntry, ...]:
        with self._connect() as db:
            rows = db.execute("SELECT item_id,field_name,value,approved,content_revision FROM metadata_choices").fetchall()
        return self._apply_choices(entries, rows)

    @staticmethod
    def _apply_choices(entries: Sequence[MetadataEntry], rows: Sequence[sqlite3.Row]) -> tuple[MetadataEntry, ...]:
        choices = {(row[0], row[1]): MetadataField(value=row[2], approved=bool(row[3])) for row in rows}
        revisions = {(row[0], row[1]): row[4] for row in rows}
        return tuple(entry.model_copy(update={name: choices[(entry.item_id, name)] for name in
                      ("description", "example", "unit", "code_meanings", "other_names") if
                      (entry.item_id, name) in choices and revisions[(entry.item_id, name)] == entry.content_revision})
                     for entry in entries)
