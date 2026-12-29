"""Transactional SQLite journal for resumable Build units and decisions."""
from __future__ import annotations
import contextlib
import datetime as dt
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Iterable

_STATES = {"pending", "running", "succeeded", "blocked", "failed", "cancelled"}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, inventory_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS units(unit_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id), kind TEXT NOT NULL, input_hash TEXT NOT NULL, output TEXT, output_hash TEXT, state TEXT NOT NULL, dependencies TEXT NOT NULL, error_code TEXT);
CREATE TABLE IF NOT EXISTS claims(claim_id TEXT PRIMARY KEY, unit_id TEXT NOT NULL REFERENCES units(unit_id), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS questions(question_id TEXT PRIMARY KEY, proposal_hash TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS answers(answer_id TEXT PRIMARY KEY, question_id TEXT NOT NULL, proposal_hash TEXT NOT NULL, actor_id TEXT NOT NULL, verbatim TEXT NOT NULL, choice_id TEXT, answered_at TEXT NOT NULL, suspended INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS unit_changes(change_id INTEGER PRIMARY KEY, unit_id TEXT NOT NULL, old_state TEXT, new_state TEXT NOT NULL, input_hash TEXT NOT NULL, output_hash TEXT, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS answer_dependencies(answer_id TEXT NOT NULL, unit_id TEXT NOT NULL, evidence_hash TEXT NOT NULL, PRIMARY KEY(answer_id,unit_id));
"""


class BuildJournal:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(_SCHEMA)

    @contextlib.contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:  # one transaction; sqlite3 alone would leave the file open
                yield db
        finally:
            db.close()

    @staticmethod
    def _change(db, unit_id, old, new, input_hash, output_hash, reason):
        db.execute("INSERT INTO unit_changes(unit_id,old_state,new_state,input_hash,output_hash,reason) VALUES (?,?,?,?,?,?)",
                   (unit_id, old, new, input_hash, output_hash, reason))

    def create_run(self, run_id: str, inventory_hash: str) -> None:
        with self._connect() as db:
            db.execute("INSERT OR IGNORE INTO runs VALUES (?,?)", (run_id, inventory_hash))

    def add_unit(self, unit_id: str, run_id: str, kind: str, input_hash: str, dependencies: Iterable[str] = ()) -> str:
        """Plans a unit (pending). A unit with other input than before is invalidated with everything that depends on it."""
        with self._connect() as db:
            row = db.execute("SELECT state,input_hash FROM units WHERE unit_id=?", (unit_id,)).fetchone()
            if row is None:
                db.execute("INSERT INTO units VALUES (?,?,?,?,NULL,NULL,'pending',?,NULL)",
                           (unit_id, run_id, kind, input_hash, json.dumps(tuple(dependencies))))
                self._change(db, unit_id, None, "pending", input_hash, None, "planned")
                return "pending"
        if row[1] != input_hash:
            self.invalidate_evidence(unit_id, input_hash)
            return "pending"
        return row[0]

    def checkpoint_unit(self, unit_id: str, run_id: str, kind: str, input_hash: str, output: str,
                        dependencies: Iterable[str] = (), claims: Iterable[tuple[str, str]] = ()) -> str:
        """Input hash, checked output and its claims in one transaction."""
        output_hash = hashlib.sha256(output.encode("utf-8")).hexdigest()
        with self._connect() as db:
            prior = db.execute("SELECT state FROM units WHERE unit_id=?", (unit_id,)).fetchone()
            db.execute("INSERT INTO units VALUES (?,?,?,?,?,?,'succeeded',?,NULL) ON CONFLICT(unit_id) DO UPDATE SET kind=excluded.kind,input_hash=excluded.input_hash,output=excluded.output,output_hash=excluded.output_hash,state='succeeded',dependencies=excluded.dependencies,error_code=NULL",
                       (unit_id, run_id, kind, input_hash, output, output_hash, json.dumps(tuple(dependencies))))
            db.execute("DELETE FROM claims WHERE unit_id=?", (unit_id,))
            db.executemany("INSERT OR REPLACE INTO claims VALUES (?,?,?)", [(claim_id, unit_id, payload) for claim_id, payload in claims])
            self._change(db, unit_id, prior[0] if prior else None, "succeeded", input_hash, output_hash, "checkpoint")
        return output_hash

    def unit_output(self, unit_id: str, input_hash: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT output FROM units WHERE unit_id=? AND input_hash=? AND state='succeeded'", (unit_id, input_hash)).fetchone()
            return row[0] if row else None

    def claims(self, run_id: str) -> tuple[str, ...]:
        with self._connect() as db:
            rows = db.execute("SELECT c.payload FROM claims c JOIN units u ON u.unit_id=c.unit_id WHERE u.run_id=? ORDER BY c.claim_id", (run_id,)).fetchall()
            return tuple(row[0] for row in rows)

    def unit_states(self, run_id: str) -> tuple[tuple[str, str, str, str | None], ...]:
        with self._connect() as db:
            return tuple(db.execute("SELECT unit_id,kind,state,error_code FROM units WHERE run_id=? ORDER BY unit_id", (run_id,)).fetchall())

    def submit_answer(self, question_id: str, proposal_hash: str, actor_id: str, verbatim: str, choice_id: str | None = None) -> str:
        with self._connect() as db:
            question = db.execute("SELECT proposal_hash,state FROM questions WHERE question_id=?", (question_id,)).fetchone()
            if question is None or question[0] != proposal_hash or question[1] == "superseded":
                raise ValueError("stale_or_unknown_question")
            found = db.execute("SELECT answer_id FROM answers WHERE question_id=? AND proposal_hash=? AND actor_id=? AND verbatim=? AND choice_id IS ? AND suspended=0",
                               (question_id, proposal_hash, actor_id, verbatim, choice_id)).fetchone()
            if found: return found[0]
            if question[1] == "answered": raise ValueError("already_answered")
            answer_id = f"answer-{db.execute('SELECT COUNT(*) FROM answers').fetchone()[0] + 1}"
            db.execute("INSERT INTO answers VALUES (?,?,?,?,?,?,?,0)",
                       (answer_id, question_id, proposal_hash, actor_id, verbatim, choice_id, dt.datetime.now(dt.timezone.utc).isoformat()))
            db.execute("UPDATE questions SET state=? WHERE question_id=?", ("deferred" if choice_id == "dont_know" else "answered", question_id))
            return answer_id

    def answers(self) -> dict[str, str]:
        """question id -> chosen choice, latest first answer that still holds."""
        with self._connect() as db:
            rows = db.execute("SELECT question_id,choice_id,verbatim FROM answers WHERE suspended=0 ORDER BY rowid").fetchall()
            return {row[0]: row[1] or row[2] for row in rows}

    def answer_count(self, question_id: str) -> int:
        with self._connect() as db:
            return db.execute("SELECT COUNT(*) FROM answers WHERE question_id=?", (question_id,)).fetchone()[0]

    def mark_running(self, unit_id: str) -> None:
        self.transition_unit(unit_id, "running", "started")

    def transition_unit(self, unit_id: str, state: str, reason: str) -> None:
        if state not in _STATES: raise ValueError("invalid_unit_state")
        with self._connect() as db:
            row = db.execute("SELECT state,input_hash,output_hash FROM units WHERE unit_id=?", (unit_id,)).fetchone()
            if row is None: raise ValueError("unknown_unit")
            db.execute("UPDATE units SET state=?, error_code=? WHERE unit_id=?",
                       (state, reason if state in ("failed", "blocked") else None, unit_id))
            self._change(db, unit_id, row[0], state, row[1], row[2], reason)

    def recover_running(self) -> None:
        with self._connect() as db:
            rows = db.execute("SELECT unit_id,input_hash,output_hash FROM units WHERE state='running'").fetchall()
            db.execute("UPDATE units SET state='pending' WHERE state='running'")
            for row in rows:
                self._change(db, row[0], "running", "pending", row[1], row[2], "recovered_after_stop")

    def unit_state(self, unit_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT state FROM units WHERE unit_id=?", (unit_id,)).fetchone()
            return row[0] if row else None

    def invalidate_evidence(self, unit_id: str, new_hash: str) -> tuple[str, ...]:
        with self._connect() as db:
            rows = db.execute("SELECT unit_id,dependencies FROM units").fetchall()
            dependents = {key: set(json.loads(value)) for key, value in rows}
            if unit_id not in dependents: raise ValueError("unknown_unit")
            affected, changed = {unit_id}, True
            while changed:
                changed = False
                for key, deps in dependents.items():
                    if key not in affected and deps & affected: affected.add(key); changed = True
            marks = ",".join("?" for _ in affected)
            prior = db.execute(f"SELECT unit_id,state,input_hash,output_hash FROM units WHERE unit_id IN ({marks})", tuple(affected)).fetchall()
            db.execute(f"UPDATE units SET state='pending', output=NULL, output_hash=NULL WHERE unit_id IN ({marks})", tuple(affected))
            db.execute(f"DELETE FROM claims WHERE unit_id IN ({marks})", tuple(affected))
            db.execute("UPDATE units SET input_hash=? WHERE unit_id=?", (new_hash, unit_id))
            for row in prior:
                self._change(db, row[0], row[1], "pending", new_hash if row[0] == unit_id else row[2], row[3], "evidence_changed")
            stale = db.execute(f"SELECT answer_id FROM answer_dependencies WHERE unit_id IN ({marks})", tuple(affected)).fetchall()
            for (answer_id,) in stale:
                db.execute("UPDATE answers SET suspended=1 WHERE answer_id=?", (answer_id,))
                db.execute("UPDATE questions SET state='open' WHERE question_id=(SELECT question_id FROM answers WHERE answer_id=?)", (answer_id,))
            return tuple(sorted(affected))

    def store_claim(self, claim_id: str, unit_id: str, payload: str) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO claims VALUES (?,?,?)", (claim_id, unit_id, payload))

    def store_question(self, question_id: str, proposal_hash: str, payload: str, state: str = "open") -> None:
        """The same proposal again keeps its state and answer; another proposal under this id opens it anew."""
        with self._connect() as db:
            row = db.execute("SELECT proposal_hash FROM questions WHERE question_id=?", (question_id,)).fetchone()
            if row is None:
                db.execute("INSERT INTO questions VALUES (?,?,?,?)", (question_id, proposal_hash, payload, state))
            elif row[0] != proposal_hash:
                db.execute("UPDATE questions SET proposal_hash=?,payload=?,state=? WHERE question_id=?", (proposal_hash, payload, state, question_id))
                db.execute("UPDATE answers SET suspended=1 WHERE question_id=?", (question_id,))

    def bind_answer_dependency(self, answer_id: str, unit_id: str, evidence_hash: str) -> None:
        with self._connect() as db:
            db.execute("INSERT OR REPLACE INTO answer_dependencies VALUES (?,?,?)", (answer_id, unit_id, evidence_hash))

    def answer_suspended(self, answer_id: str) -> bool:
        with self._connect() as db:
            row = db.execute("SELECT suspended FROM answers WHERE answer_id=?", (answer_id,)).fetchone()
            return bool(row and row[0])
