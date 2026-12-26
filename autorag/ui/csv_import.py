"""Read-only CSV import preview for user records."""
from __future__ import annotations

import csv
import io
from typing import Any


def _unsafe_cell(value: str) -> bool:
    return value.lstrip(" \t\r\n").startswith(("=", "+", "-", "@"))


def preview_users_csv(
    text: str, *, max_bytes: int, max_rows: int, min_password_length: int,
    allowed_roles: list[str], existing_usernames: list[str], catalog: dict[str, str],
) -> dict[str, Any]:
    def message(key: str) -> str:
        if key not in catalog:
            raise KeyError("Missing UI catalogue entry: " + key)
        return catalog[key]

    if len(text.encode("utf-8")) > max_bytes:
        return {"accepted": [], "rejected": [{"line": 0, "reason": message("UI-CSV-SIZE")}]}
    try:
        reader = csv.reader(io.StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
        header = next(reader, None)
        if header != ["username", "role", "temporary_password"]:
            return {"accepted": [], "rejected": [{"line": 1, "reason": message("UI-CSV-HEADER")}]}
        records = []
        for row in reader:
            records.append((reader.line_num, row))
    except csv.Error:
        return {"accepted": [], "rejected": [{"line": 0, "reason": message("UI-CSV-MALFORMED")}]}

    rejected: list[dict[str, Any]] = []
    if len(records) > max_rows:
        rejected.append({"line": records[max_rows][0] if max_rows < len(records) else reader.line_num,
                         "reason": message("UI-CSV-ROWS")})
    seen = {name.casefold() for name in existing_usernames}
    accepted: list[dict[str, Any]] = []
    for line, row in records:
        reason = None
        password_ok = False
        if len(row) != 3:
            reason = message("UI-CSV-COLUMNS")
        elif _unsafe_cell(row[0]) or _unsafe_cell(row[1]):
            reason = message("UI-CSV-FORMULA")
        elif not row[0].strip() or row[1] not in allowed_roles:
            reason = message("UI-CSV-USER-ROLE")
        elif row[0].strip().casefold() in seen:
            reason = message("UI-CSV-DUPLICATE")
        else:
            password_ok = len(row[2]) >= min_password_length
            if not password_ok:
                reason = message("UI-CSV-PASSWORD")
        if reason:
            rejected.append({"line": line, "reason": reason, "password": "too short" if len(row) == 3 and len(row[2]) < min_password_length else "ok"})
        else:
            seen.add(row[0].strip().casefold())
            accepted.append({"line": line, "username": row[0].strip(), "role": row[1], "password": "ok"})
    if rejected:
        return {"accepted": [], "rejected": rejected}
    return {"accepted": accepted, "rejected": []}
