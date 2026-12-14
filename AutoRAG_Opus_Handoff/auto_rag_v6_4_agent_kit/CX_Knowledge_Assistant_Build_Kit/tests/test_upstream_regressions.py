"""Deterministic standard-library regression controls; synthetic SQLite only.

These tests validate the documented protocol, not a product connector or search engine.
Run: python tests/test_upstream_regressions.py   (or: python -m unittest discover -s tests)
"""
import sqlite3
import unittest


def _poll_db():
    # isolation_level=None: autocommit, so the explicit BEGIN/COMMIT below is the only transaction.
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.executescript("""
        CREATE TABLE active(id TEXT PRIMARY KEY, body TEXT);
        INSERT INTO active VALUES ('keep-1','approved old');
        CREATE TABLE state(k TEXT PRIMARY KEY,v INTEGER);
        INSERT INTO state VALUES ('generation',4),('watermark',10);
        CREATE TABLE stage(id TEXT PRIMARY KEY,body TEXT);
    """)
    return db


def _publish_if_complete(db, expected_rows):
    """Publish stage -> active and advance generation/watermark only when the poll is complete."""
    if db.execute("SELECT count(*) FROM stage").fetchone()[0] != expected_rows:
        return False
    db.execute("BEGIN")
    db.execute("DELETE FROM active")
    db.execute("INSERT INTO active SELECT * FROM stage")
    db.execute("UPDATE state SET v=5 WHERE k='generation'")
    db.execute("UPDATE state SET v=11 WHERE k='watermark'")
    db.execute("COMMIT")
    return True


class UpstreamRegressions(unittest.TestCase):
    def test_failed_poll_preserves_active_generation_and_watermark(self):
        db = _poll_db()
        db.execute("INSERT INTO stage VALUES (?,?)", ("keep-1", "approved new"))
        # Poll was truncated; the source promised two rows.
        self.assertFalse(_publish_if_complete(db, expected_rows=2))
        self.assertEqual(db.execute("SELECT * FROM active").fetchall(), [("keep-1", "approved old")])
        self.assertEqual(db.execute("SELECT * FROM state ORDER BY k").fetchall(), [("generation", 4), ("watermark", 10)])

    def test_complete_poll_publishes_generation_and_watermark(self):
        db = _poll_db()
        db.execute("INSERT INTO stage VALUES (?,?)", ("keep-1", "approved new"))
        db.execute("INSERT INTO stage VALUES (?,?)", ("keep-2", "approved added"))
        self.assertTrue(_publish_if_complete(db, expected_rows=2))
        self.assertEqual(db.execute("SELECT * FROM active ORDER BY id").fetchall(),
                         [("keep-1", "approved new"), ("keep-2", "approved added")])
        self.assertEqual(db.execute("SELECT * FROM state ORDER BY k").fetchall(), [("generation", 5), ("watermark", 11)])

    def test_acl_filters_each_candidate_list_before_rrf(self):
        allowed = {"ok"}
        lexical = [("secret", 1), ("ok", 2)]
        dense = [("secret", 1), ("ok", 2)]
        filtered = [[hit for hit in results if hit[0] in allowed] for results in (lexical, dense)]
        scores = {}
        for results in filtered:
            for rank, (doc_id, _) in enumerate(results, 1):
                scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (60 + rank)
        self.assertEqual(sorted(scores.items(), key=lambda item: -item[1]), [("ok", 2.0 / 61)])
        self.assertTrue(all(doc_id in allowed for doc_id in scores))

    def test_external_content_fts_update_delete_and_rollback(self):
        db = sqlite3.connect(":memory:", isolation_level=None)
        db.executescript("""
            CREATE TABLE docs(id INTEGER PRIMARY KEY, body TEXT NOT NULL);
            CREATE VIRTUAL TABLE docs_fts USING fts5(body, content='docs', content_rowid='id');
            CREATE TRIGGER docs_ai AFTER INSERT ON docs BEGIN
              INSERT INTO docs_fts(rowid,body) VALUES(new.id,new.body);
            END;
            CREATE TRIGGER docs_ad AFTER DELETE ON docs BEGIN
              INSERT INTO docs_fts(docs_fts,rowid,body) VALUES('delete',old.id,old.body);
            END;
            CREATE TRIGGER docs_au AFTER UPDATE ON docs BEGIN
              INSERT INTO docs_fts(docs_fts,rowid,body) VALUES('delete',old.id,old.body);
              INSERT INTO docs_fts(rowid,body) VALUES(new.id,new.body);
            END;
            INSERT INTO docs VALUES(1,'refund policy');
        """)
        match = lambda term: db.execute("SELECT rowid FROM docs_fts WHERE docs_fts MATCH ?", (term,)).fetchall()
        self.assertEqual(match("refund"), [(1,)])
        db.execute("UPDATE docs SET body='billing policy' WHERE id=1")
        self.assertEqual(match("refund"), [])
        self.assertEqual(match("billing"), [(1,)])
        db.execute("BEGIN")
        db.execute("DELETE FROM docs WHERE id=1")
        db.execute("ROLLBACK")
        self.assertEqual(match("billing"), [(1,)])
        db.execute("DELETE FROM docs WHERE id=1")
        self.assertEqual(match("billing"), [])
        db.execute("INSERT INTO docs_fts(docs_fts,rank) VALUES('integrity-check',1)")


if __name__ == "__main__":
    unittest.main()
