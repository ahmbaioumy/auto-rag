"""Transactional SQLite journal for resumable Build units and decisions."""
from __future__ import annotations
import json
import sqlite3
from pathlib import Path
from typing import Iterable

class BuildJournal:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, inventory_hash TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS units(unit_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id), kind TEXT NOT NULL, input_hash TEXT NOT NULL, output TEXT, output_hash TEXT, state TEXT NOT NULL, dependencies TEXT NOT NULL, error_code TEXT);
            CREATE TABLE IF NOT EXISTS claims(claim_id TEXT PRIMARY KEY, unit_id TEXT NOT NULL REFERENCES units(unit_id), payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS questions(question_id TEXT PRIMARY KEY, proposal_hash TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS answers(answer_id TEXT PRIMARY KEY, question_id TEXT NOT NULL, proposal_hash TEXT NOT NULL, actor_id TEXT NOT NULL, verbatim TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(question_id,proposal_hash,actor_id,verbatim));
            CREATE TABLE IF NOT EXISTS unit_changes(change_id INTEGER PRIMARY KEY, unit_id TEXT NOT NULL, old_state TEXT, new_state TEXT NOT NULL, input_hash TEXT NOT NULL, output_hash TEXT, reason TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS answer_dependencies(answer_id TEXT NOT NULL, unit_id TEXT NOT NULL, evidence_hash TEXT NOT NULL, PRIMARY KEY(answer_id,unit_id));
            """)
    def _connect(self):
        db = sqlite3.connect(self.path)
        db.execute("PRAGMA foreign_keys=ON")
        return db
    def create_run(self, run_id: str, inventory_hash: str) -> None:
        with self._connect() as db: db.execute("INSERT INTO runs VALUES (?,?)", (run_id, inventory_hash))
    def checkpoint_unit(self, unit_id: str, run_id: str, kind: str, input_hash: str, output: str, output_hash: str, dependencies: Iterable[str] = ()) -> None:
        deps = tuple(dependencies)
        with self._connect() as db:
            prior = db.execute("SELECT state FROM units WHERE unit_id=?", (unit_id,)).fetchone()
            db.execute("INSERT INTO units VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(unit_id) DO UPDATE SET kind=excluded.kind,input_hash=excluded.input_hash,output=excluded.output,output_hash=excluded.output_hash,state='succeeded',dependencies=excluded.dependencies,error_code=NULL", (unit_id,run_id,kind,input_hash,output,output_hash,"succeeded",json.dumps(deps),None))
            db.execute("INSERT INTO unit_changes(unit_id,old_state,new_state,input_hash,output_hash,reason) VALUES (?,?,?,?,?,?)", (unit_id, prior[0] if prior else None,"succeeded",input_hash,output_hash,"checkpoint"))
    def submit_answer(self, question_id: str, proposal_hash: str, actor_id: str, verbatim: str) -> str:
        with self._connect() as db:
            question = db.execute("SELECT proposal_hash FROM questions WHERE question_id=?", (question_id,)).fetchone()
            if question is None or question[0] != proposal_hash: raise ValueError("stale_or_unknown_question")
            found = db.execute("SELECT answer_id FROM answers WHERE question_id=? AND proposal_hash=? AND actor_id=? AND verbatim=?", (question_id,proposal_hash,actor_id,verbatim)).fetchone()
            if found: return found[0]
            answer_id = f"answer-{db.execute('SELECT COUNT(*) FROM answers').fetchone()[0] + 1}"
            db.execute("INSERT INTO answers VALUES (?,?,?,?,?,?)", (answer_id,question_id,proposal_hash,actor_id,verbatim,json.dumps({"verbatim":verbatim})))
            db.execute("UPDATE questions SET state='answered' WHERE question_id=?", (question_id,))
            return answer_id
    def answer_count(self, question_id: str) -> int:
        with self._connect() as db: return db.execute("SELECT COUNT(*) FROM answers WHERE question_id=?", (question_id,)).fetchone()[0]
    def mark_running(self, unit_id: str) -> None:
        self.transition_unit(unit_id, "running", "started")
    def transition_unit(self, unit_id: str, state: str, reason: str) -> None:
        if state not in {"pending", "running", "succeeded", "blocked", "failed", "cancelled"}: raise ValueError("invalid_unit_state")
        with self._connect() as db:
            row = db.execute("SELECT state,input_hash,output_hash FROM units WHERE unit_id=?", (unit_id,)).fetchone()
            if row is None: raise ValueError("unknown_unit")
            db.execute("UPDATE units SET state=? WHERE unit_id=?", (state, unit_id))
            db.execute("INSERT INTO unit_changes(unit_id,old_state,new_state,input_hash,output_hash,reason) VALUES (?,?,?,?,?,?)", (unit_id,row[0],state,row[1],row[2],reason))
    def recover_running(self) -> None:
        with self._connect() as db:
            rows = db.execute("SELECT unit_id,input_hash,output_hash FROM units WHERE state='running'").fetchall()
            db.execute("UPDATE units SET state='pending' WHERE state='running'")
            db.executemany("INSERT INTO unit_changes(unit_id,old_state,new_state,input_hash,output_hash,reason) VALUES (?,'running','pending',?,?,?)", [(r[0],r[1],r[2],"recovered_after_stop") for r in rows])
    def unit_state(self, unit_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT state FROM units WHERE unit_id=?", (unit_id,)).fetchone()
            return row[0] if row else None
    def invalidate_evidence(self, unit_id: str, new_hash: str) -> tuple[str, ...]:
        with self._connect() as db:
            rows = db.execute("SELECT unit_id,dependencies FROM units").fetchall()
            dependents = {key: set(json.loads(value)) for key,value in rows}
            affected = {unit_id}
            changed = True
            while changed:
                changed = False
                for key, deps in dependents.items():
                    if key not in affected and deps & affected: affected.add(key); changed = True
            marks = ",".join("?" for _ in affected)
            prior = db.execute(f"SELECT unit_id,state,input_hash,output_hash FROM units WHERE unit_id IN ({marks})", tuple(affected)).fetchall()
            if unit_id not in {row[0] for row in prior}: raise ValueError("unknown_unit")
            db.execute(f"UPDATE units SET state='pending', output=NULL, output_hash=NULL WHERE unit_id IN ({marks})", tuple(affected))
            db.execute("UPDATE units SET input_hash=? WHERE unit_id=?", (new_hash, unit_id))
            db.executemany("INSERT INTO unit_changes(unit_id,old_state,new_state,input_hash,output_hash,reason) VALUES (?,?,'pending',?,?,?)", [(row[0], row[1], new_hash if row[0] == unit_id else row[2], row[3], "evidence_changed") for row in prior])
            db.execute("UPDATE answers SET payload=json_set(payload,'$.suspended',1) WHERE answer_id IN (SELECT answer_id FROM answer_dependencies WHERE unit_id=?)", (unit_id,))
            return tuple(sorted(affected))

    def store_claim(self, claim_id: str, unit_id: str, payload: str) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO claims VALUES (?,?,?)", (claim_id, unit_id, payload))

    def store_question(self, question_id: str, proposal_hash: str, payload: str, state: str = "open") -> None:
        with self._connect() as db:
            db.execute("INSERT INTO questions VALUES (?,?,?,?)", (question_id, proposal_hash, payload, state))

    def bind_answer_dependency(self, answer_id: str, unit_id: str, evidence_hash: str) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO answer_dependencies VALUES (?,?,?)", (answer_id, unit_id, evidence_hash))

    def answer_suspended(self, answer_id: str) -> bool:
        with self._connect() as db:
            row = db.execute("SELECT json_extract(payload,'$.suspended') FROM answers WHERE answer_id=?", (answer_id,)).fetchone()
            return bool(row and row[0])

