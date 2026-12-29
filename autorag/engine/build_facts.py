"""What the app counts itself over every row, by plain SQL on whatever holds the rows: the copy, or source files.

A subclass only says where one table is (`locate`). Columns that are not public never give up a value."""
from __future__ import annotations

import datetime as dt
import sqlite3
from contextlib import closing
from pathlib import Path

from autorag.engine.build_connect import Repeats
from autorag.engine.mapped_relation import copy_layout

SAMPLE_NUMBERS = 500


class SqlFacts:
    """`locate(table_id)` -> (database file, FROM clause, {column id: SQL expression})."""

    private: frozenset[str] = frozenset()  # column ids whose values are never looked at
    coded: frozenset[str] = frozenset()  # of those, the ones held as one-way codes: they can be told apart and counted

    def countable(self, column_id: str) -> bool:
        return column_id not in self.private or column_id in self.coded

    def locate(self, table_id: str) -> tuple[Path, str, dict[str, str]]:
        raise NotImplementedError

    def _ask(self, table_id: str, make) -> list[tuple] | None:
        path, source, columns = self.locate(table_id)
        try:
            sql = make(columns)
        except KeyError:
            return None
        with closing(sqlite3.connect(path)) as db:
            return db.execute(sql.replace("{table}", source)).fetchall()

    def codes(self, table_id, column_id, limit):
        if column_id in self.private:
            return None
        found = self._ask(table_id, lambda c: f"SELECT DISTINCT {c[column_id]} FROM {{table}} WHERE {c[column_id]} IS NOT NULL "
                                              f"LIMIT {limit + 1}")
        return None if found is None or len(found) > limit else tuple(sorted(str(row[0]) for row in found))

    def value_counts(self, table_id, column_id, limit) -> dict[str, int] | None:
        if column_id in self.private:
            return None
        found = self._ask(table_id, lambda c: f"SELECT {c[column_id]},COUNT(*) FROM {{table}} WHERE {c[column_id]} IS NOT NULL "
                                              f"GROUP BY 1 LIMIT {limit + 1}")
        return None if found is None or len(found) > limit else {str(value): count for value, count in found}

    def common_values(self, table_id, column_id, limit) -> list[tuple[str, int]]:
        """The `limit` most frequent values with their counts, written as a person writes them."""
        if column_id in self.private:
            return []
        found = self._ask(table_id, lambda c: f"SELECT {c[column_id]},COUNT(*) FROM {{table}} WHERE {c[column_id]} IS NOT NULL "
                                              f"GROUP BY 1 ORDER BY 2 DESC,1 LIMIT {int(limit)}")
        return [(str(int(value)) if isinstance(value, float) and value.is_integer() else str(value), count)
                for value, count in found or ()]

    def numbers(self, table_id, column_id):
        if column_id in self.private:
            return ()
        found = self._ask(table_id, lambda c: f"SELECT {c[column_id]} FROM {{table}} WHERE {c[column_id]} IS NOT NULL "
                                              f"LIMIT {SAMPLE_NUMBERS}")
        try:
            return tuple(float(row[0]) for row in found or ())
        except (ValueError, TypeError):
            return ()

    def unique_share(self, table_id, column_id):
        if not self.countable(column_id):
            return None
        found = self._ask(table_id, lambda c: f"SELECT COUNT(DISTINCT {c[column_id]}),COUNT({c[column_id]}) FROM {{table}}")
        return found[0][0] / found[0][1] if found and found[0][1] > 1 else None

    def date_range(self, table_id, column_id) -> tuple[dt.date, dt.date] | None:
        """First and last day of a column whose every value is a day."""
        if column_id in self.private:
            return None
        found = self._ask(table_id, lambda c: f"SELECT DISTINCT {c[column_id]} FROM {{table}} WHERE {c[column_id]} IS NOT NULL")
        try:
            days = [dt.date.fromisoformat(str(row[0])[:10]) for row in found or ()]
        except ValueError:
            return None
        return (min(days), max(days)) if days else None

    def values(self, table_id, column_id) -> list[str] | None:
        """Every value, one per row, as text (to see which entries stand in another list too)."""
        if not self.countable(column_id):
            return None
        found = self._ask(table_id, lambda c: f"SELECT {c[column_id]} FROM {{table}}")
        return None if found is None else [None if row[0] is None else str(row[0]) for row in found]

    def rows(self, table_id, column_ids, limit) -> list[tuple] | None:
        """A small list as it stands (text); None when it is longer than `limit`."""
        if set(column_ids) & self.private:
            return None
        found = self._ask(table_id, lambda c: f"SELECT {','.join(c[i] for i in column_ids)} FROM {{table}} LIMIT {limit + 1}")
        if found is None or len(found) > limit:
            return None
        return [tuple(None if value is None else str(value) for value in row) for row in found]

    def repeats(self, table_id, column_id, ignore):
        _path, _source, columns = self.locate(table_id)
        if not self.countable(column_id) or column_id not in columns:
            return None
        names = [i for i in columns if i != column_id and i not in set(ignore)]
        found = self._ask(table_id, lambda c: f"SELECT {','.join(c[i] for i in (column_id, *names))} FROM {{table}}")
        grouped: dict[object, list[tuple]] = {}
        for row in found:
            grouped.setdefault(row[0], []).append(row[1:])
        identical = conflicting = 0
        markers = set()
        for rows in grouped.values():
            if len(rows) < 2:
                continue
            if len(set(rows)) == 1:
                identical += 1
                continue
            conflicting += 1
            for index, column in enumerate(names):
                values = {row[index] for row in rows}
                if None in values and len(values) == 2 and column not in self.private:
                    markers.add((column, str(next(v for v in values if v is not None))))
        return Repeats(identical, conflicting, tuple(sorted(markers)))


class CopyFacts(SqlFacts):
    """The same over the one copy file the Build keeps."""

    def __init__(self, copy_path: str | Path, private: frozenset[str] = frozenset()):
        self.path, self.private = Path(copy_path), private
        with closing(sqlite3.connect(self.path)) as db:
            self.layout = copy_layout(db)
        self.coded = frozenset(column_id for held in self.layout.values() for column_id, place in held.items()
                               if place[2] == "code")

    def common(self, column_id, limit) -> list[tuple[str, int]]:
        table_id = next((table for table, held in self.layout.items() if column_id in held), None)
        return [] if table_id is None else self.common_values(table_id, column_id, limit)

    def locate(self, table_id):
        held = self.layout.get(table_id)
        if not held:
            return self.path, "(SELECT 1 WHERE 0)", {}
        parts = sorted({place[0] for place in held.values()})
        alias = {name: f"p{number}" for number, name in enumerate(parts)}
        source = f"{parts[0]} p0" + "".join(f" JOIN {name} {alias[name]} USING(row_ordinal)" for name in parts[1:])
        columns = {}
        for column_id, (physical, short, storage, scale) in held.items():
            expression = f"{alias[physical]}.{short}"
            columns[column_id] = f"({expression}/{10 ** scale}.0)" if storage == "scaled_integer" and scale else expression
        return self.path, source, columns
