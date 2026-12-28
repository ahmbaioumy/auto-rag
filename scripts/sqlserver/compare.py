"""The same questions on the SQLite file and on SQL Server: every card must read the same.

    python scripts/sqlserver/compare.py out/sqlite/cards.json out/sql_server/cards.json out/compare.txt"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path


def plain(text: str) -> str:
    """Without what differs by the clock or by the kind of database (clock times, the schema name)."""
    text = re.sub(r"\b\d{1,2}:\d{2}(:\d{2})?\b", "<time>", text)
    text = re.sub(r"\d{1,2}\s+[A-Z][a-z]{2}\s+\d{4},\s*<time>", "<day>, <time>", text)  # a run over midnight
    text = re.sub(rf"\b(dbo|main|{os.environ.get('SQLSERVER_SCHEMA') or 'dbo'})\.", "", text)
    return " ".join(text.split())


def main(first: str, second: str, out: str) -> int:
    a, b = (json.loads(Path(p).read_text(encoding="utf-8")) for p in (first, second))
    lines, wrong = [], 0
    by_second: dict[str, list[str]] = {}
    for question, card in b:
        by_second.setdefault(question, []).append(card)
    for question, card in a:
        other = by_second.get(question, []).pop(0) if by_second.get(question) else None
        if other is None:
            lines.append(f"ONLY ON SQLITE: {question}")
            wrong += 1
        elif plain(card) != plain(other):
            lines.append(f"DIFFERENT: {question}\n  sqlite    : {plain(card)[:900]}\n  sql server: {plain(other)[:900]}")
            wrong += 1
    lines.insert(0, f"cards on SQLite {len(a)}, on SQL Server {len(b)}, different {wrong}")
    Path(out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 1 if wrong or not a else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
