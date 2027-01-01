"""WO-G2-DISC S1: synthetic discovery fixture (SQLite builder, SQL Server script renderer, answer key).

Tests-only. Engine code must never import this module or read the answer-key JSON files
(`g2_answer_key.json`, `g2_answer_key_renamed.json`); a grep test enforces that.

One declarative spec drives four outputs so they cannot drift apart:
  * `build_g2_sqlite()`        - two SQLite files joined with ATTACH (schema `main` + schema `ext`), base or renamed names
  * `render_sqlserver_sql()`   - `PROJECT_HQ/tools/sql_g2_fixture.sql` (base names only)
  * `sqlserver_rows_payload()` - row data piped to `sql_g2_fixture_db.ps1`
  * `build_answer_key()`       - the expected metadata, sensitive set and ONE label per candidate pair (plan A8)

All values are synthetic and deterministic (no randomness beyond a fixed seed). Emails use the reserved
`.invalid` domain, phones the 555 range. Non-sensitive text never mixes letters and digits, so an
"opaque identifier" detector cannot fire on it by accident.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

G2_DB_NAME = "AutoRAG_G2_Discovery"
RO_USER = "autorag_ro"
ANSWER_KEY_FILES = {"base": "g2_answer_key.json", "renamed": "g2_answer_key_renamed.json"}
FIXTURE_VERSION = 1
_SEED = 2026121601
_SQLSERVER_SCHEMAS = {"A": "dbo", "B": "ext"}
_SQLITE_SCHEMAS = {"base": {"A": "main", "B": "ext"}, "renamed": {"A": "main", "B": "mulhaq"}}

_TYPE_SQLITE = {"int": "INTEGER", "bigint": "INTEGER", "text": "TEXT", "decimal": "REAL"}
_TYPE_SQLSERVER = {"int": "INT", "bigint": "BIGINT", "text": "NVARCHAR(200)", "decimal": "DECIMAL(12, 2)"}


@dataclass(frozen=True)
class G2Sqlite:
    main_path: Path
    ext_path: Path
    ext_alias: str
    variant: str


@dataclass(frozen=True)
class _Fk:
    columns: tuple[str, ...]
    ref_table: str
    ref_columns: tuple[str, ...]
    mode: str = "enforced"  # enforced | nocheck | disabled (the last two matter on SQL Server only)


@dataclass(frozen=True)
class _Table:
    schema: str  # logical id "A" or "B"
    name: str
    cols: tuple[tuple[str, str, bool], ...]  # (name, type family, nullable)
    pk: tuple[str, ...]
    fks: tuple[_Fk, ...]
    role: str  # regular | excluded | users_table


# --------------------------------------------------------------------------------------------------
# Deterministic synthetic data
# --------------------------------------------------------------------------------------------------
_ADJ = ["Amber", "Bronze", "Cobalt", "Delta", "Ember", "Flint", "Garnet", "Harbor"]
_THING = ["Widget", "Gadget", "Panel", "Valve", "Bracket"]
_SEASON = ["Spring", "Summer", "Autumn", "Winter", "Festive", "Weekend", "Launch", "Clearance"]
_PERK = ["Offer", "Bundle", "Voucher", "Credit", "Bonus"]
_COMPASS = ["North", "South", "East", "West", "Central", "Coastal"]
_PLACE = ["Hub", "Yard", "Gate", "Depot"]
_CATEGORY = ["Hardware", "Fixtures", "Tools", "Supplies", "Parts", "Kits", "Accessories", "Materials"]
_ORG_A = ["Orbit", "Summit", "Harvest", "Lantern", "Meridian"]
_ORG_B = ["Works", "Group", "Partners", "Labs", "Supply"]
_SITE = ["Main", "Annex", "Depot", "Store", "Yard", "Lab", "Office", "Dock"]
_NOTE = ["checked", "pending", "approved", "flagged", "reviewed", "closed"]
_B64 = "./ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"

N_EVENTS = 200
N_CONTACTS = 60
ORPHAN_ROWS = 30  # 15% of 200


def _item_id(i: int) -> int:
    return 1000 + 11 * i


def _promo_id(i: int) -> int:
    return 2000 + 13 * i


def _zone_id(i: int) -> int:
    return 3500 + 7 * i


def _partner_id(i: int) -> int:
    return 6000 + 17 * i


def _event_id(i: int) -> int:
    return 70000 + 3 * i


def _rows_dim_category() -> list[tuple]:
    return [(i + 1, _CATEGORY[i]) for i in range(8)]


def _rows_dim_item() -> list[tuple]:
    return [(_item_id(i), f"{_ADJ[i % 8]} {_THING[i // 8]}", i % 8 + 1) for i in range(40)]


def _rows_dim_date() -> list[tuple]:
    return [(20261201 + d, f"2026-12-{d + 1:02d}") for d in range(30)]


def _rows_dim_promo() -> list[tuple]:
    return [(_promo_id(i), f"{_SEASON[i % 8]} {_PERK[i // 8]}") for i in range(40)]


def _rows_dim_zone() -> list[tuple]:
    return [(_zone_id(i), f"{_COMPASS[i % 6]} {_PLACE[i // 6]}") for i in range(24)]


def _rows_partner() -> list[tuple]:
    return [(_partner_id(i), f"{_ORG_A[i % 5]} {_ORG_B[i // 5]}", ["AA", "BB", "CC", "DD", "EE"][i % 5]) for i in range(25)]


def _rows_partner_site() -> list[tuple]:
    return [(i + 1, _partner_id(i % 25), f"{_ORG_A[(i % 25) % 5]} {_SITE[i % 8]}") for i in range(40)]


def _rows_fact_events() -> list[tuple]:
    rows = []
    for i in range(N_EVENTS):
        opened = 20261201 + (i % 30)
        closed = None if i % 5 in (0, 1) else 20261201 + ((i + 3) % 30)
        promo = 7001 + (i % 6) if i % 20 in (0, 1, 2) else _promo_id((i * 3) % 40)
        rows.append(
            (
                _event_id(i),
                _item_id((i * 7) % 40),
                opened,
                closed,
                promo,
                _partner_id((i * 11) % 25),
                i % 5 + 1,
                10 + (i * 37) % 90,
                i % 2,
                100 + i * 0.25,  # unit_cost: decimal measure, unique per row so it would be a parent if measures were allowed (X4)
            )
        )
    return rows


def _rows_batch_line() -> list[tuple]:
    return [(3000 + b, ln, 1 + (b * 3 + ln) % 9) for b in range(30) for ln in (1, 2, 3)]


def _rows_batch_line_note() -> list[tuple]:
    rows = []
    n = 0
    for b in range(30):
        for ln in (1, 2):
            n += 1
            rows.append((n, 3000 + b, ln, f"{_NOTE[n % 6]} line"))
    return rows


def _rows_audit_note() -> list[tuple]:
    return [(80000 + i, _event_id((i * 13) % N_EVENTS), f"{_NOTE[i % 6]} entry",
             {5: "upper drawer", 33: "lower drawer"}.get(i)) for i in range(60)]  # 2 harmless values: too few to judge


def _rows_ref_color() -> list[tuple]:
    return list(enumerate(["Red", "Green", "Blue", "Black", "White"], start=1))


def _rows_ref_size() -> list[tuple]:
    return list(enumerate(["Small", "Medium", "Large", "Huge", "Tiny"], start=1))


def _rows_seq_alpha() -> list[tuple]:
    return [(i, f"{_ADJ[i % 8]} alpha") for i in range(1, 51)]


def _rows_seq_beta() -> list[tuple]:
    return [(i, f"{_ADJ[(i + 3) % 8]} beta") for i in range(1, 51)]


def _bcrypt_like(rng: random.Random) -> str:
    return "$2b$12$" + "".join(rng.choice(_B64) for _ in range(53))


_ARABIC_INDIC = str.maketrans("0123456789", "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669")


def _rows_contact() -> list[tuple]:
    rng = random.Random(_SEED)
    rows = []
    for i in range(N_CONTACTS):
        phone = f"+1-555-{100 + i:04d}"
        if i == 13:
            phone = phone.translate(_ARABIC_INDIC)  # one Arabic-Indic-digit phone value (plan A1)
        rows.append(
            (
                i + 1,
                f"{_ADJ[i % 8]} {_COMPASS[i % 6]} contact",
                f"person{i + 1:03d}@example.invalid",
                phone,
                15550100000 + i,
                _bcrypt_like(rng),
                f"{rng.getrandbits(128):032x}",
                hashlib.sha256(f"g2-synthetic-secret-{i}".encode()).hexdigest(),
                _bcrypt_like(rng),
                f"C{i * 37 + 123:06d}",
                f"backup{i + 1:03d}@example.invalid" if i in (7, 41) else None,
                f"{_COMPASS[(i + 1) % 6]} region",
            )
        )
    return rows


def _rows_app_users() -> list[tuple]:
    rng = random.Random(_SEED + 1)
    names = ["admin_user", "north_manager", "south_manager", "viewer_user", "service_user"]
    return [
        (i + 1, names[i], _bcrypt_like(rng), f"{rng.getrandbits(128):032x}", ["admin", "manager", "manager", "viewer", "service"][i], 1)
        for i in range(5)
    ]


def _rows_ops_scratch() -> list[tuple]:
    return [(i + 1, f"{_NOTE[i]} scratch", f"scratch{i + 1}@example.invalid") for i in range(4)]


def _rows_import_log() -> list[tuple]:
    return [(["feed", "manual", "batch"][i % 3], f"{_NOTE[i % 6]} import", 10 + i * 3) for i in range(12)]


def _rows_item_link() -> list[tuple]:
    # item_id repeats (25 distinct over 30 rows): item_link.item_id is NOT a unique key, so it is never a candidate parent
    return [(i + 1, _item_id(i % 25), _zone_id(i % 24)) for i in range(30)]


def _hub_id(i: int) -> int:
    return 7000 + 19 * i


def _rows_dim_hub() -> list[tuple]:
    return [(_hub_id(i), f"{_COMPASS[i % 6]} {_SITE[i // 6]}") for i in range(25)]


def _rows_hub_map() -> list[tuple]:
    return [(_hub_id(i), f"{_ADJ[i % 8]} alias") for i in range(22)]


def _rows_route_fact() -> list[tuple]:
    return [(i + 1, _hub_id(i % 22), f"{_NOTE[i % 6]} route") for i in range(60)]


_ROWS: dict[str, Callable[[], list[tuple]]] = {
    "dim_category": _rows_dim_category,
    "dim_item": _rows_dim_item,
    "dim_date": _rows_dim_date,
    "dim_promo": _rows_dim_promo,
    "dim_zone": _rows_dim_zone,
    "partner": _rows_partner,
    "partner_site": _rows_partner_site,
    "fact_events": _rows_fact_events,
    "batch_line": _rows_batch_line,
    "batch_line_note": _rows_batch_line_note,
    "audit_note": _rows_audit_note,
    "ref_color": _rows_ref_color,
    "ref_size": _rows_ref_size,
    "seq_alpha": _rows_seq_alpha,
    "seq_beta": _rows_seq_beta,
    "contact": _rows_contact,
    "app_users": _rows_app_users,
    "ops_scratch": _rows_ops_scratch,
    "import_log": _rows_import_log,
    "item_link": _rows_item_link,
    "dim_hub": _rows_dim_hub,
    "hub_map": _rows_hub_map,
    "route_fact": _rows_route_fact,
}


# --------------------------------------------------------------------------------------------------
# Spec (base names). Order = dependency order (parents first) = row-load order.
# --------------------------------------------------------------------------------------------------
def _c(name: str, typ: str, nullable: bool = False) -> tuple[str, str, bool]:
    return (name, typ, nullable)


_TABLES: tuple[_Table, ...] = (
    _Table("A", "dim_category", (_c("category_id", "int"), _c("category_name", "text")), ("category_id",), (), "regular"),
    _Table(
        "A",
        "dim_item",
        (_c("item_id", "int"), _c("item_name", "text"), _c("category_id", "int")),
        ("item_id",),
        (_Fk(("category_id",), "dim_category", ("category_id",)),),
        "regular",
    ),
    _Table("A", "dim_date", (_c("date_id", "int"), _c("cal_date", "text")), ("date_id",), (), "regular"),
    _Table("A", "dim_promo", (_c("promo_id", "int"), _c("promo_name", "text")), ("promo_id",), (), "regular"),
    _Table("A", "dim_zone", (_c("zone_id", "int"), _c("zone_name", "text")), ("zone_id",), (), "regular"),
    _Table("B", "partner", (_c("partner_id", "int"), _c("partner_name", "text"), _c("country_code", "text")), ("partner_id",), (), "regular"),
    _Table(
        "B",
        "partner_site",
        (_c("site_id", "int"), _c("partner_id", "int"), _c("site_name", "text")),
        ("site_id",),
        (_Fk(("partner_id",), "partner", ("partner_id",)),),
        "regular",
    ),
    _Table(
        "A",
        "fact_events",
        (
            _c("event_id", "int"),
            _c("item_id", "int"),
            _c("opened_date_id", "int"),
            _c("closed_date_id", "int", True),
            _c("promo_id", "int"),
            _c("partner_id", "int"),
            _c("status_code", "int"),
            _c("amount", "int"),
            _c("internal_flag", "int"),
            _c("unit_cost", "decimal"),
        ),
        ("event_id",),
        (
            _Fk(("item_id",), "dim_item", ("item_id",)),
            _Fk(("opened_date_id",), "dim_date", ("date_id",)),
            _Fk(("closed_date_id",), "dim_date", ("date_id",)),
        ),
        "regular",
    ),
    _Table(
        "A",
        "batch_line",
        (_c("batch_id", "int"), _c("line_no", "int"), _c("qty", "int")),
        ("batch_id", "line_no"),
        (),
        "regular",
    ),
    _Table(
        "A",
        "batch_line_note",
        (_c("note_id", "int"), _c("batch_id", "int"), _c("line_no", "int"), _c("note_text", "text")),
        ("note_id",),
        (_Fk(("batch_id", "line_no"), "batch_line", ("batch_id", "line_no")),),
        "regular",
    ),
    _Table(
        "A",
        "audit_note",
        (_c("note_id", "int"), _c("event_id", "int"), _c("note_text", "text"), _c("shelf_tag", "text", True)),
        ("note_id",),
        (),
        "regular",
    ),
    _Table("A", "ref_color", (_c("code", "int"), _c("color_name", "text")), ("code",), (), "regular"),
    _Table("A", "ref_size", (_c("code", "int"), _c("size_name", "text")), ("code",), (), "regular"),
    _Table("A", "seq_alpha", (_c("seq_no", "int"), _c("label_text", "text")), ("seq_no",), (), "regular"),
    _Table("A", "seq_beta", (_c("seq_no", "int"), _c("label_text", "text")), ("seq_no",), (), "regular"),
    _Table(
        "A",
        "contact",
        (
            _c("contact_id", "int"),
            _c("label", "text"),
            _c("email", "text"),
            _c("phone", "text"),
            _c("mobile_num", "bigint"),
            _c("pwd_hash", "text"),
            _c("pwd_salt", "text"),
            _c("x_k7", "text"),
            _c("q_m3", "text"),
            _c("cust_ref", "text"),
            _c("alt_email", "text", True),
            _c("region_note", "text"),
        ),
        ("contact_id",),
        (),
        "regular",
    ),
    _Table(
        "A",
        "app_users",
        (_c("user_id", "int"), _c("username", "text"), _c("password_hash", "text"), _c("password_salt", "text"), _c("role", "text"), _c("is_active", "int")),
        ("user_id",),
        (),
        "users_table",
    ),
    _Table(
        "A",
        "ops_scratch",
        (_c("scratch_id", "int"), _c("scratch_text", "text"), _c("scratch_email", "text")),
        ("scratch_id",),
        (),
        "excluded",
    ),
    _Table("A", "import_log", (_c("source_label", "text"), _c("line_text", "text"), _c("row_count", "int")), (), (), "regular"),
    _Table(
        "A",
        "item_link",
        (_c("link_id", "int"), _c("item_id", "int"), _c("zone_id", "int")),
        ("link_id",),
        (_Fk(("item_id",), "dim_item", ("item_id",), "nocheck"), _Fk(("zone_id",), "dim_zone", ("zone_id",), "disabled")),
        "regular",
    ),
    _Table("A", "dim_hub", (_c("hub_id", "int"), _c("hub_name", "text")), ("hub_id",), (), "regular"),
    _Table(
        "A",
        "hub_map",
        (_c("hub_id", "int"), _c("hub_alias", "text")),
        ("hub_id",),
        (_Fk(("hub_id",), "dim_hub", ("hub_id",)),),
        "regular",
    ),
    _Table(
        "A",
        "route_fact",
        (_c("route_id", "int"), _c("hub_id", "int"), _c("route_note", "text")),
        ("route_id",),
        (_Fk(("hub_id",), "dim_hub", ("hub_id",)), _Fk(("hub_id",), "hub_map", ("hub_id",))),
        "regular",
    ),
)

# column -> (class, detect_by for base names, detect_by for renamed names, reason id)
# Renamed variant: Arabic/transliterated names cannot be relied on, so every column except alt_email is found by VALUE
# (mobile_num: an 11-digit run, plan A1 "national-ID-like digit runs"); alt_email has too few values and is hidden (B1b),
# in the renamed variant see _RENAMED_SENSITIVE. shelf_tag: harmless and too short to judge, so the notice stays tested.
_NS_USERS = ("not_scanned_users_table",)
_NS_EXCL = ("not_scanned_excluded_table",)
_SENSITIVE: dict[tuple[str, str], tuple[str, tuple[str, ...], tuple[str, ...], str | None]] = {
    ("contact", "email"): ("email", ("name", "value"), ("value",), None),
    ("contact", "phone"): ("phone", ("name", "value"), ("value",), None),
    ("contact", "mobile_num"): ("phone_number", ("name", "value"), ("value",), None),
    ("contact", "pwd_hash"): ("password_hash", ("name", "value"), ("value",), None),
    ("contact", "pwd_salt"): ("salt", ("name", "value"), ("value",), None),
    ("contact", "x_k7"): ("secret_value_only", ("value",), ("value",), None),
    ("contact", "q_m3"): ("secret_bcrypt_value_only", ("value",), ("value",), None),
    ("contact", "cust_ref"): ("opaque_customer_ref", ("value",), ("value",), None),
    ("contact", "alt_email"): ("sparse_sensitive", ("name",), (), "too_few_values"),
    ("audit_note", "shelf_tag"): ("sparse_sensitive", (), (), "too_few_values"),
    ("app_users", "password_hash"): ("password_hash", _NS_USERS, _NS_USERS, None),
    ("app_users", "password_salt"): ("salt", _NS_USERS, _NS_USERS, None),
    ("ops_scratch", "scratch_email"): ("excluded_table_content", _NS_EXCL, _NS_EXCL, None),
}

# Changed 2027-01-01 (PM ruling layerfull2): the few values of a column whose name says nothing are now read inside the app,
# only to look for signs of persons. Under its renamed name alt_email is found by VALUE as an e-mail, a stronger reason
# than "too few values"; under its base name it is closed by name and not read.
_RENAMED_SENSITIVE = {("contact", "alt_email"): ("email", ("name",), ("value",), None)}

_DENIED_COLUMN = ("fact_events", "internal_flag")  # SQL Server: DENY SELECT for autorag_ro

_COMMENTS: tuple[tuple[str, str, str | None, str], ...] = (
    ("A", "fact_events", None, "One row per recorded event. Loaded from the synthetic generator."),
    ("A", "fact_events", "status_code", "Event status as a small whole number."),
    ("A", "fact_events", "amount", "Event amount in whole units."),
    ("A", "dim_item", None, "Item catalogue. Owner contact: catalog.owner@example.invalid"),
    ("A", "dim_category", "category_name", "Plain-English category label."),
    ("B", "partner", None, "Partner organisations kept in the second schema."),
    ("B", "partner", "partner_name", "Display name of the partner."),
)

_PROCEDURES = (("A", "usp_event_count"),)

# views: (schema, name, joined tables, builder(T, C) -> select text)
_VIEWS: tuple[tuple[str, str, tuple[str, ...], Callable], ...] = (
    (
        "A",
        "v_note_event",
        ("audit_note", "fact_events"),
        lambda T, C: (
            f"SELECT n.{C('audit_note', 'note_id')}, n.{C('audit_note', 'event_id')}, e.{C('fact_events', 'status_code')}, "
            f"e.{C('fact_events', 'amount')} FROM {T('audit_note')} AS n INNER JOIN {T('fact_events')} AS e "
            f"ON n.{C('audit_note', 'event_id')} = e.{C('fact_events', 'event_id')}"
        ),
    ),
    (
        "A",
        "v_event_summary",
        ("fact_events",),
        lambda T, C: (
            f"SELECT {C('fact_events', 'status_code')}, COUNT(*) AS event_count, SUM({C('fact_events', 'amount')}) AS total_amount "
            f"FROM {T('fact_events')} GROUP BY {C('fact_events', 'status_code')}"
        ),
    ),
    (
        "B",
        "v_partner_totals",
        ("partner_site",),
        lambda T, C: (
            f"SELECT {C('partner_site', 'partner_id')}, COUNT(*) AS site_count FROM {T('partner_site')} "
            f"GROUP BY {C('partner_site', 'partner_id')}"
        ),
    ),
)

# candidate pairs: id -> (child table, child cols, parent table, parent cols, declared, source, label, sqlserver label, note)
_PAIRS = (
    ("declared_fk_category", "dim_item", ("category_id",), "dim_category", ("category_id",), True, "declared_fk", "verified-proof", None, "Declared FK, 0 orphans."),
    ("declared_fk_clean", "fact_events", ("item_id",), "dim_item", ("item_id",), True, "declared_fk", "verified-proof", None, "Declared FK, 0 orphans (SEM-JOIN-003)."),
    ("role_playing_opened", "fact_events", ("opened_date_id",), "dim_date", ("date_id",), True, "declared_fk", "verified-proof", None, "Role-playing FK on its own column set: verified-proof, not ambiguous (SEMANTIC_CONTRACT:185, SEM-JOIN-003)."),
    ("role_playing_closed", "fact_events", ("closed_date_id",), "dim_date", ("date_id",), True, "declared_fk", "verified-proof", None, "Second role-playing FK to the same date table, distinct column set."),
    ("competing_path_direct", "route_fact", ("hub_id",), "dim_hub", ("hub_id",), True, "declared_fk", "ambiguous", None, "Path 1: direct FK; path 2 goes through hub_map over the SAME column set (FIXTURES e4)."),
    ("competing_path_via_map", "route_fact", ("hub_id",), "hub_map", ("hub_id",), True, "declared_fk", "ambiguous", None, "First hop of the competing 2-hop path."),
    ("competing_path_map_to_hub", "hub_map", ("hub_id",), "dim_hub", ("hub_id",), True, "declared_fk", "verified-proof", None, "Second hop of the 2-hop route: starts from its own column set, so it keeps its own label (R7)."),
    ("composite_fk", "batch_line_note", ("batch_id", "line_no"), "batch_line", ("batch_id", "line_no"), True, "declared_fk", "verified-proof", None, "Composite declared FK = one multi-column edge."),
    ("declared_fk_ext", "partner_site", ("partner_id",), "partner", ("partner_id",), True, "declared_fk", "verified-proof", None, "Declared FK inside the second schema."),
    ("undeclared_real_join", "fact_events", ("partner_id",), "partner", ("partner_id",), False, "inference", "inferred", None, "Undeclared, key domain 25, inclusion 1.0, sparse key span; crosses schemas."),
    ("orphan_pair", "fact_events", ("promo_id",), "dim_promo", ("promo_id",), False, "inference", "inferred", None, "15% orphans (SEM-INF-015): capped at inferred with an orphan-share note."),
    ("view_join", "audit_note", ("event_id",), "fact_events", ("event_id",), False, "view", "verified-proof", None, "Join found in the SQL of view v_note_event."),
    ("small_domain_decoy", "fact_events", ("status_code",), "ref_color", ("code",), False, "inference", "corroboration_needed", None, "Key domain 5 < 20: chance overlap only."),
    ("name_identical_unrelated", "ref_color", ("code",), "ref_size", ("code",), False, "inference", "corroboration_needed", None, "Same column name on both sides, unrelated meaning (A11)."),
    ("chance_overlap_decoy", "seq_alpha", ("seq_no",), "seq_beta", ("seq_no",), False, "inference", "corroboration_needed", None, "Dense 1..50 vs 1..50, p = 1.0 (SEM-CHANCE-013)."),
    ("text_overlap_pair", "dim_zone", ("zone_name",), "dim_hub", ("hub_name",), False, "inference", "inferred", None, "Text pair, 7 of 24 names overlap by chance of the word lists; N = 10^9 by the contract formula, p tiny, inclusion 0.29 -> inferred (R5)."),
    ("n_gt_N_pair", "fact_events", ("amount",), "seq_beta", ("seq_no",), False, "inference", "corroboration_needed", None, "Child has 90 distinct values, parent has 50: n > K so p = 1 (R6, R9); inclusion is computed as usual."),
    ("rejected_pair", "batch_line", ("batch_id",), "dim_zone", ("zone_id",), False, "inference", "rejected", None, "Type-compatible keys with inclusion 0."),
    ("not_trusted_fk", "item_link", ("item_id",), "dim_item", ("item_id",), True, "declared_fk", "verified-proof", "inferred", "SQL Server: FK created WITH NOCHECK is not trusted."),
    ("disabled_fk", "item_link", ("zone_id",), "dim_zone", ("zone_id",), True, "declared_fk", "verified-proof", "inferred", "SQL Server: FK is disabled."),
)

# --------------------------------------------------------------------------------------------------
# Renamed variant: every table and column gets a new (Arabic or transliterated) name.
# --------------------------------------------------------------------------------------------------
_RENAMES: dict[str, tuple[str, tuple[str, ...]]] = {
    "dim_category": ("التصنيفات", ("رقم_التصنيف", "اسم_التصنيف")),
    "dim_item": ("al_asnaf", ("muarrif_sinf", "ism_sinf", "rmz_tasnif")),
    "dim_date": ("التقويم", ("رقم_اليوم", "تاريخ_اليوم")),
    "dim_promo": ("al_urud", ("muarrif_ard", "ism_ard")),
    "dim_zone": ("المناطق", ("رقم_المنطقة", "اسم_المنطقة")),
    "partner": ("الشركاء", ("رقم_الشريك", "اسم_الشريك", "رمز_البلد")),
    "partner_site": ("mawaqi_alshurakaa", ("muarrif_mawqi", "rqm_sharik_m", "ism_mawqi")),
    "fact_events": (
        "al_ahdath",
        ("muarrif_hadath", "rqm_sinf_h", "تاريخ_الفتح", "تاريخ_الإغلاق", "rqm_ard_h", "rqm_sharik_h", "rmz_alhala", "qima", "ilam_dakhili", "sir_alwahda"),
    ),
    "batch_line": ("اسطر_الدفعة", ("رقم_الدفعة", "رقم_السطر", "الكمية")),
    "batch_line_note": ("mulahazat_alsutur", ("muarrif_mulahaza", "rqm_dufa_m", "rqm_satr_m", "nass_mulahaza")),
    "audit_note": ("سجل_الملاحظات", ("رقم_الملاحظة", "رقم_الحدث_م", "نص_الملاحظة", "رمز_الدرج")),
    "ref_color": ("al_alwan", ("rmz_lawn", "ism_lawn")),
    "ref_size": ("الاحجام", ("رمز_الحجم", "اسم_الحجم")),
    "seq_alpha": ("tasalsul_alif", ("raqm_alif", "nass_alif")),
    "seq_beta": ("تسلسل_باء", ("رقم_باء", "نص_باء")),
    "contact": (
        "jihat_alittisal",
        (
            "muarrif_jiha",
            "alism",
            "البريد",
            "الهاتف",
            "raqm_aljawwal",
            "kalimat_alsirr_hash",
            "milh_alsirr",
            "qima_k7",
            "qima_m3",
            "marja_aamil",
            "albarid_badil",
            "mulahazat_alminataqa",
        ),
    ),
    "app_users": ("المستخدمون", ("رقم_المستخدم", "اسم_المستخدم", "كلمة_السر_مشفرة", "ملح_كلمة_السر", "الدور", "نشط")),
    "ops_scratch": ("muaqqat_tashghil", ("muarrif_muaqqat", "nass_muaqqat", "albarid_muaqqat")),
    "dim_hub": ("al_marakiz", ("muarrif_markaz", "ism_markaz")),
    "hub_map": ("خريطة_المراكز", ("رقم_المركز", "اسم_مستعار")),
    "route_fact": ("al_masarat", ("muarrif_masar", "rqm_markaz_m", "mulahazat_masar")),
    "import_log": ("sijill_alistirad", ("wasm_almasdar", "nass_alsatr", "adad_alsutur")),
    "item_link": ("rawabit_alasnaf", ("muarrif_rabit", "rqm_sinf_r", "rqm_mintaqa_r")),
}


class _Names:
    """Maps base table/column names to the names of the chosen variant."""

    def __init__(self, variant: str) -> None:
        if variant not in ANSWER_KEY_FILES:
            raise ValueError(f"unknown variant {variant!r}")
        self.variant = variant
        self._cols = {t.name: [c[0] for c in t.cols] for t in _TABLES}

    def table(self, base: str) -> str:
        return base if self.variant == "base" else _RENAMES[base][0]

    def col(self, base_table: str, base_col: str) -> str:
        if self.variant == "base":
            return base_col
        return _RENAMES[base_table][1][self._cols[base_table].index(base_col)]

    def sqlite_schema(self, sid: str) -> str:
        return _SQLITE_SCHEMAS[self.variant][sid]


def _table(base: str) -> _Table:
    return next(t for t in _TABLES if t.name == base)


def _fk_name(table: str, fk: _Fk) -> str:
    return f"fk_{table}_{'_'.join(fk.columns)}_{fk.ref_table}"


def _sql_str(text: str) -> str:
    """Escape a value for use inside a T-SQL N'...' literal."""
    return text.replace("'", "''")


# --------------------------------------------------------------------------------------------------
# SQLite builder (two files joined with ATTACH)
# --------------------------------------------------------------------------------------------------
def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _qb(name: str) -> str:
    return "[" + name.replace("]", "]]") + "]"


def build_g2_sqlite(db_path: Path, variant: str = "base") -> G2Sqlite:
    """Create the fixture: `db_path` = schema `main`, `<stem>_ext<suffix>` = attached schema B."""
    names = _Names(variant)
    main_path = Path(db_path)
    main_path.parent.mkdir(parents=True, exist_ok=True)
    ext_path = main_path.with_name(main_path.stem + "_ext" + main_path.suffix)
    for p in (main_path, ext_path):
        if p.exists():
            p.unlink()
    alias = names.sqlite_schema("B")
    with closing(sqlite3.connect(main_path)) as conn:
        conn.execute(f"ATTACH DATABASE ? AS {_q(alias)}", (str(ext_path),))
        conn.execute("PRAGMA foreign_keys = ON")
        for t in _TABLES:
            schema = names.sqlite_schema(t.schema)
            parts = []
            for cname, ctype, nullable in t.cols:
                notnull = "" if nullable and cname not in t.pk else " NOT NULL"
                parts.append(f"{_q(names.col(t.name, cname))} {_TYPE_SQLITE[ctype]}{notnull}")
            if t.pk:
                parts.append("PRIMARY KEY (" + ", ".join(_q(names.col(t.name, c)) for c in t.pk) + ")")
            for fk in t.fks:
                parts.append(
                    "FOREIGN KEY ("
                    + ", ".join(_q(names.col(t.name, c)) for c in fk.columns)
                    + f") REFERENCES {_q(names.table(fk.ref_table))} ("
                    + ", ".join(_q(names.col(fk.ref_table, c)) for c in fk.ref_columns)
                    + ")"
                )
            conn.execute(f"CREATE TABLE {_q(schema)}.{_q(names.table(t.name))} ({', '.join(parts)})")
            marks = ", ".join("?" for _ in t.cols)
            conn.executemany(f"INSERT INTO {_q(schema)}.{_q(names.table(t.name))} VALUES ({marks})", _ROWS[t.name]())
        for sid, vname, _joined, builder in _VIEWS:
            sql = builder(lambda b: _q(names.table(b)), lambda tb, cb: _q(names.col(tb, cb)))
            conn.execute(f"CREATE VIEW {_q(names.sqlite_schema(sid))}.{_q(vname)} AS {sql}")
        conn.commit()
    return G2Sqlite(main_path, ext_path, alias, variant)


# --------------------------------------------------------------------------------------------------
# SQL Server script + rows payload (base names only)
# --------------------------------------------------------------------------------------------------
def render_sqlserver_sql() -> str:
    out: list[str] = []
    w = out.append
    w("-- WO-G2-DISC S1 fixture. GENERATED by autorag/tests/fixtures/g2_discovery.py render_sqlserver_sql(); do not edit by hand.")
    w("-- Creates only the dummy fixture store named below, plus a mapped user for the existing read-only login.")
    w("-- Row data is loaded by sql_g2_fixture_db.ps1 from sqlserver_rows_payload().")
    w(f"IF DB_ID(N'{G2_DB_NAME}') IS NULL")
    w("BEGIN")
    w(f"    CREATE DATABASE [{G2_DB_NAME}];")
    w("END;")
    w("GO")
    w("")
    w(f"USE [{G2_DB_NAME}];")
    w("GO")
    w("")
    w("IF SCHEMA_ID(N'ext') IS NULL EXEC(N'CREATE SCHEMA [ext]');")
    w("GO")
    w("")
    for t in _TABLES:
        sch = _SQLSERVER_SCHEMAS[t.schema]
        lines = []
        for cname, ctype, nullable in t.cols:
            null = "NULL" if nullable and cname not in t.pk else "NOT NULL"
            lines.append(f"    {_qb(cname)} {_TYPE_SQLSERVER[ctype]} {null}")
        if t.pk:
            lines.append(f"    CONSTRAINT {_qb('pk_' + t.name)} PRIMARY KEY (" + ", ".join(_qb(c) for c in t.pk) + ")")
        w(f"CREATE TABLE {_qb(sch)}.{_qb(t.name)} (")
        w(",\n".join(lines))
        w(");")
        w("")
    w("GO")
    w("")
    for t in _TABLES:
        sch = _SQLSERVER_SCHEMAS[t.schema]
        for fk in t.fks:
            ref = _table(fk.ref_table)
            nm = _qb(_fk_name(t.name, fk))
            with_nocheck = "WITH NOCHECK " if fk.mode == "nocheck" else ""
            w(
                f"ALTER TABLE {_qb(sch)}.{_qb(t.name)} {with_nocheck}ADD CONSTRAINT {nm} FOREIGN KEY ("
                + ", ".join(_qb(c) for c in fk.columns)
                + f") REFERENCES {_qb(_SQLSERVER_SCHEMAS[ref.schema])}.{_qb(ref.name)} ("
                + ", ".join(_qb(c) for c in fk.ref_columns)
                + ");"
            )
            if fk.mode == "disabled":
                w(f"ALTER TABLE {_qb(sch)}.{_qb(t.name)} NOCHECK CONSTRAINT {nm};")
    w("GO")
    w("")
    base = _Names("base")
    for sid, vname, _joined, builder in _VIEWS:
        sch = _SQLSERVER_SCHEMAS[sid]
        sql = builder(lambda b: f"{_qb(_SQLSERVER_SCHEMAS[_table(b).schema])}.{_qb(b)}", lambda tb, cb: _qb(base.col(tb, cb)))
        w(f"CREATE VIEW {_qb(sch)}.{_qb(vname)} AS")
        w(sql + ";")
        w("GO")
        w("")
    for sid, pname in _PROCEDURES:
        w(f"CREATE PROCEDURE {_qb(_SQLSERVER_SCHEMAS[sid])}.{_qb(pname)} AS")
        w("BEGIN")
        w("    SET NOCOUNT ON;")
        w("    SELECT COUNT(*) AS event_count FROM [dbo].[fact_events];")
        w("END;")
        w("GO")
        w("")
    for sid, tname, cname, text in _COMMENTS:
        sch = _SQLSERVER_SCHEMAS[sid]
        args = (
            f"@name = N'MS_Description', @value = N'{_sql_str(text)}', @level0type = N'SCHEMA', @level0name = N'{sch}', "
            f"@level1type = N'TABLE', @level1name = N'{tname}'"
        )
        if cname:
            args += f", @level2type = N'COLUMN', @level2name = N'{cname}'"
        w(f"EXEC sys.sp_addextendedproperty {args};")
    w("GO")
    w("")
    w(f"IF USER_ID(N'{RO_USER}') IS NULL")
    w(f"    CREATE USER [{RO_USER}] FOR LOGIN [{RO_USER}] WITH DEFAULT_SCHEMA = dbo;")
    w(f"ALTER ROLE [db_datareader] ADD MEMBER [{RO_USER}];")
    w(f"DENY INSERT, UPDATE, DELETE, ALTER, EXECUTE ON DATABASE::[{G2_DB_NAME}] TO [{RO_USER}];")
    w(f"GRANT VIEW DEFINITION ON SCHEMA::[dbo] TO [{RO_USER}];")
    dt, dc = _DENIED_COLUMN
    w(f"DENY SELECT ({_qb(dc)}) ON {_qb(_SQLSERVER_SCHEMAS[_table(dt).schema])}.{_qb(dt)} TO [{RO_USER}];")
    w("GO")
    w("")
    return "\n".join(out)


def sqlserver_rows_payload() -> list[dict]:
    """Rows in dependency order, JSON-safe, for sql_g2_fixture_db.ps1."""
    return [
        {
            "schema": _SQLSERVER_SCHEMAS[t.schema],
            "table": t.name,
            "columns": [c[0] for c in t.cols],
            "rows": [list(r) for r in _ROWS[t.name]()],
        }
        for t in _TABLES
    ]


# --------------------------------------------------------------------------------------------------
# Answer key (computed from the spec and Python data, not from SQLite; tests compare it to SQLite)
# --------------------------------------------------------------------------------------------------
def _pair_metrics(child: str, ccols: tuple[str, ...], parent: str, pcols: tuple[str, ...]) -> tuple[float, int, int]:
    cidx = [[c[0] for c in _table(child).cols].index(c) for c in ccols]
    pidx = [[c[0] for c in _table(parent).cols].index(c) for c in pcols]
    parent_keys = {tuple(r[i] for i in pidx) for r in _ROWS[parent]()}
    kids = [tuple(r[i] for i in cidx) for r in _ROWS[child]()]
    kids = [k for k in kids if all(v is not None for v in k)]
    hit = sum(1 for k in kids if k in parent_keys)
    return round(hit / len(kids), 4), len(parent_keys), len(kids) - hit


_THRESHOLDS = {
    "min_key_domain_size": 20,
    "inclusion_min_share": 0.99,
    "chance_overlap_alpha": 0.001,
    "reject_inclusion_max": 0.05,
}
_LABEL_ORDER = ["rejected", "corroboration_needed", "inferred", "verified-proof"]
_VIEW_PAIRS = {("audit_note", ("event_id",), "fact_events", ("event_id",))}
_COMPETING = {
    ("route_fact", ("hub_id",), "dim_hub", ("hub_id",)): "hub_route",
    ("route_fact", ("hub_id",), "hub_map", ("hub_id",)): "hub_route",
}
_ROLE_PLAYING = {"role_playing_opened", "role_playing_closed"}


def _chance_p(child: set, parent: set) -> float:
    """Exact right-tail hypergeometric p (SEMANTIC_CONTRACT section 4:174-177).

    n = distinct child values, K = distinct parent values. If n > K the p-value is 1 (rulings R6, R9; contract Stage 1
    :172 screens only pairs with n <= K). Integer keys: N = max(max - min + 1, K). Text keys (:176): the alphabet is the
    set of distinct characters observed across both columns and L the maximum value length; for L <= 16,
    N = min(|alphabet|^L, 10^9) floored at K; for L > 16, N = 10^9 floored at K (X2).
    """
    k, n = len(parent), len(child)
    if n > k:
        return 1.0
    ordered = sorted(parent)
    if isinstance(ordered[0], int):
        big_n = max(ordered[-1] - ordered[0] + 1, k)
    else:
        alphabet = set("".join(child | parent))
        longest = max(len(v) for v in child | parent)
        ceiling = 10**9
        big_n = max(min(len(alphabet) ** longest, ceiling) if longest <= 16 else ceiling, k)
    overlap = len(child & parent)
    total = math.comb(big_n, n)
    return sum(math.comb(k, x) * math.comb(big_n - k, n - x) for x in range(overlap, min(n, k) + 1)) / total


def _stat_label(inclusion: float, domain: int, p: float) -> str:
    if inclusion <= _THRESHOLDS["reject_inclusion_max"]:
        return "rejected"
    limits = ["inferred"]  # orphan share below min share only caps at inferred (A8)
    if domain < _THRESHOLDS["min_key_domain_size"]:
        limits.append("corroboration_needed")
    if p > _THRESHOLDS["chance_overlap_alpha"]:
        limits.append("corroboration_needed")
    return min(limits, key=_LABEL_ORDER.index)  # limits combine by MINIMUM


def _candidate_pairs() -> list[dict]:
    """Every pair the candidate rules generate, with its one exact label (base names; renamed by build_answer_key)."""
    sens = set(_SENSITIVE)
    tabs = [t for t in _TABLES if t.role == "regular"]
    col_vals: dict[tuple[str, str], list] = {}
    fam: dict[tuple[str, str], str] = {}
    for t in tabs:
        rows = _ROWS[t.name]()
        for i, (cname, ctype, _n) in enumerate(t.cols):
            if (t.name, cname) in sens:
                continue
            if ctype == "decimal":
                continue  # a decimal column is a measure: never a parent, never a child (rule R6, X4)
            col_vals[(t.name, cname)] = [r[i] for r in rows]
            fam[(t.name, cname)] = "text" if ctype == "text" else "num"
    parents: list[tuple[str, tuple[str, ...]]] = []
    for (tn, cn), vals in col_vals.items():
        nn = [v for v in vals if v is not None]
        if nn and len(set(nn)) == len(nn):  # data-unique over its non-NULL values
            parents.append((tn, (cn,)))
    parents += [(t.name, t.pk) for t in tabs if len(t.pk) > 1]
    children: list[tuple[str, tuple[str, ...]]] = [(tn, (cn,)) for (tn, cn) in col_vals]
    declared: dict[tuple, _Fk] = {}
    for t in _TABLES:
        for fk in t.fks:
            declared[(t.name, fk.columns, fk.ref_table, fk.ref_columns)] = fk
            if len(fk.columns) > 1:
                children.append((t.name, fk.columns))

    def tuples(tn: str, cols: tuple[str, ...]) -> list[tuple]:
        idx = [[c[0] for c in _table(tn).cols].index(c) for c in cols]
        return [tuple(r[i] for i in idx) for r in _ROWS[tn]()]

    ids = {(c, cc, pa, pc): pid for pid, c, cc, pa, pc, *_ in _PAIRS}
    out = []
    for ct, ccols in children:
        for pt, pcols in parents:
            if ct == pt or len(ccols) != len(pcols):
                continue
            if len(ccols) == 1 and fam[(ct, ccols[0])] != fam[(pt, pcols[0])]:
                continue
            if len(ccols) > 1 and (ct, ccols, pt, pcols) not in declared:
                continue
            kids = [r for r in tuples(ct, ccols) if all(v is not None for v in r)]
            if not kids:
                continue
            pset = set(tuples(pt, pcols))
            inclusion = round(sum(1 for r in kids if r in pset) / len(kids), 4)
            orphans = sum(1 for r in kids if r not in pset)
            p = _chance_p({r[0] for r in kids}, {r[0] for r in pset}) if len(ccols) == 1 else 0.0
            stat = _stat_label(inclusion, len(pset), p)
            key = (ct, ccols, pt, pcols)
            label_ss = None
            if key in _COMPETING:
                label, basis = "ambiguous", "competing_path"
            elif key in declared:
                fk = declared[key]
                basis = "declared_fk"
                if orphans:
                    label = "inferred"
                elif fk.mode == "enforced":
                    label = "verified-proof"
                else:
                    label, label_ss = "verified-proof", "inferred"
            elif key in _VIEW_PAIRS and stat == "inferred" and inclusion >= _THRESHOLDS["inclusion_min_share"]:
                label, basis = "verified-proof", "view"
            else:
                label, basis = stat, "statistics"
            out.append(
                {
                    "key": key,
                    "id": ids.get(key),
                    "basis": basis,
                    "label": label,
                    "label_sqlserver": label_ss,
                    "inclusion": inclusion,
                    "key_domain": len(pset),
                }
            )
    return out


def build_answer_key(variant: str = "base") -> dict:
    n = _Names(variant)
    tables = []
    sens_set = []
    for t in _TABLES:
        cols = []
        for cname, ctype, nullable in t.cols:
            sens = _SENSITIVE.get((t.name, cname))
            if variant != "base":
                sens = _RENAMED_SENSITIVE.get((t.name, cname), sens)
            cols.append(
                {
                    "name": n.col(t.name, cname),
                    "type": ctype,
                    "nullable": bool(nullable and cname not in t.pk),
                    "sensitive": bool(sens),
                    "sensitive_class": sens[0] if sens else None,
                    "denied_for_ro_sqlserver": (t.name, cname) == _DENIED_COLUMN,
                }
            )
            if sens:
                sens_set.append(
                    {
                        "table": n.table(t.name),
                        "column": n.col(t.name, cname),
                        "class": sens[0],
                        "detect_by": list(sens[1] if variant == "base" else sens[2]),
                        "reason_id": sens[3],
                    }
                )
        tables.append(
            {
                "schema": t.schema,
                "name": n.table(t.name),
                "role": t.role,
                "row_count": len(_ROWS[t.name]()),
                "has_primary_key": bool(t.pk),
                "primary_key": [n.col(t.name, c) for c in t.pk],
                "columns": cols,
            }
        )
    fks = []
    for t in _TABLES:
        for fk in t.fks:
            fks.append(
                {
                    "schema": t.schema,
                    "table": n.table(t.name),
                    "columns": [n.col(t.name, c) for c in fk.columns],
                    "ref_schema": t.schema,
                    "ref_table": n.table(fk.ref_table),
                    "ref_columns": [n.col(fk.ref_table, c) for c in fk.ref_columns],
                    "sqlserver_state": {"enforced": "trusted", "nocheck": "not_trusted", "disabled": "disabled"}[fk.mode],
                }
            )
    pairs = []
    for pid, child, ccols, parent, pcols, declared, source, label, label_ss, note in _PAIRS:
        inclusion, domain, orphans = _pair_metrics(child, ccols, parent, pcols)
        pair = {
            "id": pid,
            "from": {"schema": _table(child).schema, "table": n.table(child), "columns": [n.col(child, c) for c in ccols]},
            "to": {"schema": _table(parent).schema, "table": n.table(parent), "columns": [n.col(parent, c) for c in pcols]},
            "declared": declared,
            "source": source,
            "expected_label": label,
            "inclusion": inclusion,
            "key_domain": domain,
            "orphan_rows": orphans,
            "note": note,
        }
        if label_ss:
            pair["expected_label_sqlserver"] = label_ss
        if pid in _ROLE_PLAYING:
            pair["role_playing"] = True
        grp = _COMPETING.get((child, ccols, parent, pcols))
        if grp:
            pair["competing_group"] = grp
        pairs.append(pair)
    absent_tables = [n.table(t.name) for t in _TABLES if t.role in ("excluded", "users_table")]
    absent_cols = sorted({n.col(t.name, c[0]) for t in _TABLES if t.role in ("excluded", "users_table") for c in t.cols})
    excluded = [n.table(t.name) for t in _TABLES if t.role == "excluded"]
    users = [n.table(t.name) for t in _TABLES if t.role == "users_table"][0]
    return {
        "fixture": "g2_discovery",
        "fixture_version": FIXTURE_VERSION,
        "variant": variant,
        "notice": "Tests only. Engine code must never read this file (WO-G2-DISC D9(b), R4).",
        "sqlite_attach": {
            "alias": n.sqlite_schema("B"),
            "file_suffix": "_ext",
            "note": (
                "The second SQLite schema exists in tests only; there is no admin setting for it. The S2 reader "
                "enumerates schemas from PRAGMA database_list, and test code performs the ATTACH."
            ),
        },
        "names_must_be_absent_from_outputs": {
            "note": "Users table and excluded tables are never read: these names must not appear in JSON, HTML, audit or logs (plan B3).",
            "match": "whole_identifier",
            "match_note": "Whole identifiers only: `role` is not found inside `role_playing`.",
            "tables": absent_tables,
            "columns": absent_cols,
        },
        "schemas": {"sqlite": {k: n.sqlite_schema(k) for k in ("A", "B")}, "sqlserver": dict(_SQLSERVER_SCHEMAS)},
        "config_for_tests": {
            "auto_build.excluded_tables": excluded,
            "auth.users_table": users,
            "auto_build.max_candidate_pairs": 2000,
            "auto_build.max_discovery_queries": 5000,
        },
        "designed_pair_checks_assume_no_cut": True,
        "excluded_tables": excluded,
        "users_table": users,
        "tables": tables,
        "views": [
            {
                "schema": sid,
                "name": vname,
                "joined_tables": [n.table(j) for j in joined],
                "definition_readable_sqlserver": sid == "A",
            }
            for sid, vname, joined, _b in _VIEWS
        ],
        "procedures_sqlserver": [{"schema": sid, "name": pname, "definition_readable_sqlserver": sid == "A"} for sid, pname in _PROCEDURES],
        "foreign_keys": fks,
        "sqlite_comments": "none",
        "comments_sqlserver": [
            {"level": "column" if cname else "table", "schema": sid, "table": tname, "column": cname, "text": text}
            for sid, tname, cname, text in _COMMENTS
        ],
        "sensitive_set": sens_set,
        "expected_blind_spots": {
            "list_is": "minimum_required",
            "note": "Each type listed must be reported; extra entries are allowed.",
            "sqlite": [
                "standing_visibility_limit",
                "comments_not_supported",
                "table_without_primary_key",
                "sensitive_column_hidden",
                "too_few_values",
                "relationship_label_items",
            ],
            "sqlserver": [
                "standing_visibility_limit",
                "view_definition_unreadable",
                "column_not_readable",
                "table_without_primary_key",
                "sensitive_column_hidden",
                "too_few_values",
                "missing_comment",
                "relationship_label_items",
            ],
            "relationship_label_items": ["inferred", "corroboration_needed", "ambiguous", "rejected"],
            "conditional": ["limit_reached", "scan_possibly_incomplete"],
            "excluded_by_setting": "not reported by name (names must be absent, see names_must_be_absent_from_outputs)",
        },
        "pairs": pairs,
        "candidate_rules": {
            "parent_side": (
                "a declared PK/unique constraint OR a data-inferred unique column set (data-unique over its non-NULL values; "
                "SEMANTIC_CONTRACT section 4:169; single columns plus declared composite keys); parent type must be "
                "integer/bigint/text/char; float/decimal/real/money columns are measures: never parents (and never children, as no key type matches them)"
            ),
            "sources": (
                "base-table columns only; view columns are not candidate sources; "
                "view SQL joins are evidence only (they can lift a statistically passing pair to verified-proof)"
            ),
            "excluded_from_candidates": "users table, excluded tables, sensitive columns",
            "pair_generation": [
                "same-table pairs are not generated",
                "type-incompatible pairs are not generated (this overrides plan A8 'rejected' for that case)",
                "int/bigint pair with int/bigint, text with text; composite pairs only from declared FKs",
                "if child distinct > parent distinct, p = 1 and inclusion is computed as usual",
            ],
            "competing_paths": (
                "evaluated over declared FKs only; inferred edges never create ambiguous in G2; "
                "ambiguous goes only on the edges that start from the shared source column set"
            ),
            "label_limits_combine": "minimum",
            "label_order_low_to_high": list(_LABEL_ORDER),
            "label_rules": [
                "competing routes over the same FK column set: ambiguous on the edges starting from that source column set",
                "declared FK with 0 orphans: verified-proof (SQL Server: inferred when not trusted or disabled)",
                "view SQL join and inclusion >= min share and domain >= min and p <= alpha: verified-proof",
                "inclusion <= reject_inclusion_max: rejected",
                "otherwise the minimum of the applicable limits: domain < min -> corroboration_needed; chance p > alpha -> corroboration_needed; otherwise inferred (inclusion below min share is a cap, not a rejection)",
                "role-playing FKs on distinct column sets keep their own label (verified-proof) and carry role_playing",
            ],
            "text_keys": (
                "SEMANTIC_CONTRACT.md:176: for L <= 16, N = min(|alphabet|^L, 10^9), floored at K; for L > 16, N = 10^9 "
                "floored at K (X2); alphabet = distinct characters observed across both columns, L = maximum value length "
                "(10^9 cap); if child distinct n > parent distinct K then p = 1 (R9)"
            ),
            "thresholds": dict(_THRESHOLDS),
        },
        "other_candidates": {
            "note": "Only the designed pairs above carry an exact label (R4). Every other pair the rules generate satisfies this property.",
            "must_not_be": ["verified-proof", "accepted"],
            "allowed_labels": ["rejected", "corroboration_needed", "inferred"],
            "never_accepted": True,
            "decoys_at_most": "corroboration_needed",
            "decoy_pair_ids": ["chance_overlap_decoy", "small_domain_decoy", "name_identical_unrelated"],
        },
    }


def write_generated_files(tools_dir: Path, fixtures_dir: Path) -> None:
    """Regenerate the committed SQL script and both answer keys (run by hand when the spec changes)."""
    Path(tools_dir, "sql_g2_fixture.sql").write_text(render_sqlserver_sql(), encoding="utf-8", newline="\n")
    for variant, fname in ANSWER_KEY_FILES.items():
        text = json.dumps(build_answer_key(variant), ensure_ascii=False, indent=2) + "\n"
        Path(fixtures_dir, fname).write_text(text, encoding="utf-8", newline="\n")
