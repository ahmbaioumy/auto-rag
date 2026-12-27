"""Build a deterministic, synthetic IVR practice database."""
from datetime import date, datetime, time, timedelta
from pathlib import Path
import random
import sqlite3

SEED = 27122026
CALL_COUNT = 40000
STEP_COUNT = 150000
TABLE_NAMES = (
    'applications', 'menus', 'menu_options', 'calls', 'call_steps', 'transfers',
    'queues', 'errors', 'self_service_transactions', 'languages', 'regions',
)
ROOT = Path(__file__).resolve().parent
DATABASE_PATH = ROOT / 'ivr.sqlite'

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE regions (region_id INTEGER PRIMARY KEY, region_name TEXT NOT NULL UNIQUE);
CREATE TABLE languages (language_code TEXT PRIMARY KEY, language_name TEXT NOT NULL UNIQUE);
CREATE TABLE applications (
    application_id INTEGER PRIMARY KEY, application_name TEXT NOT NULL UNIQUE,
    region_id INTEGER NOT NULL REFERENCES regions(region_id),
    default_language_code TEXT NOT NULL REFERENCES languages(language_code)
);
CREATE TABLE menus (
    menu_id INTEGER PRIMARY KEY, application_id INTEGER NOT NULL REFERENCES applications(application_id),
    language_code TEXT NOT NULL REFERENCES languages(language_code), menu_name TEXT NOT NULL,
    UNIQUE(application_id, language_code, menu_name)
);
CREATE TABLE menu_options (
    option_id INTEGER PRIMARY KEY, menu_id INTEGER NOT NULL REFERENCES menus(menu_id),
    option_number INTEGER NOT NULL, option_label TEXT NOT NULL,
    target_menu_id INTEGER REFERENCES menus(menu_id), UNIQUE(menu_id, option_number)
);
CREATE TABLE queues (
    queue_id INTEGER PRIMARY KEY, application_id INTEGER NOT NULL REFERENCES applications(application_id),
    region_id INTEGER NOT NULL REFERENCES regions(region_id), queue_name TEXT NOT NULL,
    UNIQUE(application_id, region_id, queue_name)
);
CREATE TABLE calls (
    call_id INTEGER PRIMARY KEY, application_id INTEGER NOT NULL REFERENCES applications(application_id),
    menu_id INTEGER NOT NULL REFERENCES menus(menu_id), language_code TEXT NOT NULL REFERENCES languages(language_code),
    region_id INTEGER NOT NULL REFERENCES regions(region_id), started_at TEXT NOT NULL, ended_at TEXT NOT NULL,
    duration_seconds INTEGER NOT NULL CHECK(duration_seconds >= 0), outcome TEXT NOT NULL
        CHECK(outcome IN ('self-served','transferred','dropped')),
    caller_phone TEXT NOT NULL, customer_number TEXT NOT NULL
);
CREATE TABLE errors (
    error_id INTEGER PRIMARY KEY, call_id INTEGER NOT NULL REFERENCES calls(call_id),
    menu_id INTEGER NOT NULL REFERENCES menus(menu_id), occurred_at TEXT NOT NULL,
    error_type TEXT NOT NULL, occurrence_location TEXT NOT NULL
);
CREATE TABLE call_steps (
    call_step_id INTEGER PRIMARY KEY, call_id INTEGER NOT NULL REFERENCES calls(call_id),
    step_number INTEGER NOT NULL, menu_id INTEGER NOT NULL REFERENCES menus(menu_id),
    option_id INTEGER NOT NULL REFERENCES menu_options(option_id),
    error_id INTEGER REFERENCES errors(error_id), occurred_at TEXT NOT NULL,
    UNIQUE(call_id, step_number)
);
CREATE TABLE transfers (
    transfer_id INTEGER PRIMARY KEY, call_id INTEGER NOT NULL UNIQUE REFERENCES calls(call_id),
    queue_id INTEGER NOT NULL REFERENCES queues(queue_id), transfer_reason TEXT NOT NULL,
    wait_seconds INTEGER NOT NULL CHECK(wait_seconds >= 0)
);
CREATE TABLE self_service_transactions (
    transaction_id INTEGER PRIMARY KEY, call_id INTEGER NOT NULL UNIQUE REFERENCES calls(call_id),
    menu_id INTEGER NOT NULL REFERENCES menus(menu_id), transaction_type TEXT NOT NULL,
    succeeded INTEGER NOT NULL CHECK(succeeded IN (0,1))
);
"""

REGIONS = ('Northern District', 'Central District', 'Coastal District', 'Southern District')
LANGUAGES = (('en', 'English'), ('ar', 'Arabic'), ('hi', 'Hindi'), ('ur', 'Urdu'))
APPLICATIONS = ('Account Services', 'Payments and Billing', 'Order Support', 'Card Services')
MENU_NAMES = ('Welcome and Main Menu', 'Service Selection')
OPTION_LABELS = ('Account balance', 'Recent activity', 'Payment status')
TRANSFER_REASONS = ('specialist assistance', 'identity verification', 'payment support', 'technical support')
ERROR_TYPES = ('input timeout', 'service unavailable', 'invalid selection', 'backend response timeout')
ERROR_LOCATIONS = ('main menu', 'service selection', 'account lookup', 'payment lookup')
TRANSACTION_TYPES = ('balance inquiry', 'activity summary', 'payment status')


def weighted_call_date(rng):
    first = date(2025, 1, 1)
    last = date(2026, 12, 27)
    days = (last - first).days + 1
    weights = []
    for offset in range(days):
        current = first + timedelta(days=offset)
        year_factor = 1.0 if current.year == 2025 else 1.48
        weekday_factor = 1.55 if current.weekday() == 0 else (1.12 if current.weekday() < 5 else 0.62)
        weights.append(year_factor * weekday_factor)
    return first + timedelta(days=rng.choices(range(days), weights=weights, k=1)[0])


def weighted_hour(rng):
    hours = list(range(24))
    weights = [1.0 + (4.1 if hour == 12 else 1.8 if 11 <= hour <= 13 else 0) for hour in hours]
    return rng.choices(hours, weights=weights, k=1)[0]


def build_database(path=DATABASE_PATH):
    rng = random.Random(SEED)
    path = Path(path)
    if path.exists():
        path.unlink()
    db = sqlite3.connect(path)
    db.execute('PRAGMA foreign_keys = ON')
    db.executescript(SCHEMA)
    db.executemany('INSERT INTO regions VALUES (?,?)', enumerate(REGIONS, 1))
    db.executemany('INSERT INTO languages VALUES (?,?)', LANGUAGES)
    db.executemany(
        'INSERT INTO applications VALUES (?,?,?,?)',
        [(i, name, (i - 1) % len(REGIONS) + 1, ('en','ar','hi','ur')[(i - 1) % len(LANGUAGES)])
         for i, name in enumerate(APPLICATIONS, 1)],
    )
    menu_rows = []
    menu_id = 0
    for app_id in range(1, len(APPLICATIONS) + 1):
        for language_code, _ in LANGUAGES:
            for menu_name in MENU_NAMES:
                menu_id += 1
                menu_rows.append((menu_id, app_id, language_code, menu_name))
    db.executemany('INSERT INTO menus VALUES (?,?,?,?)', menu_rows)
    options = []
    option_id = 0
    menus_by_app = {}
    for mid, app_id, lang, name in menu_rows:
        menus_by_app.setdefault((app_id, lang), []).append(mid)
    for mid, app_id, lang, name in menu_rows:
        targets = menus_by_app[(app_id, lang)]
        for number, label in enumerate(OPTION_LABELS, 1):
            option_id += 1
            target = targets[1] if name == MENU_NAMES[0] else None
            options.append((option_id, mid, number, label, target))
    db.executemany('INSERT INTO menu_options VALUES (?,?,?,?,?)', options)
    option_by_menu = {}
    for row in options:
        option_by_menu.setdefault(row[1], []).append(row[0])
    db.executemany(
        'INSERT INTO queues VALUES (?,?,?,?)',
        [(region_id + (app_id - 1) * len(REGIONS), app_id, region_id, f'{APPLICATIONS[app_id-1]} Service Queue')
         for app_id in range(1, len(APPLICATIONS) + 1) for region_id in range(1, len(REGIONS) + 1)],
    )

    calls = []
    steps = []
    transfers = []
    errors = []
    transactions = []
    bad_week_start = date(2026, 10, 5)
    for call_id in range(1, CALL_COUNT + 1):
        day = weighted_call_date(rng)
        hour = weighted_hour(rng)
        started = datetime.combine(day, time(hour, rng.randrange(60), rng.randrange(60)))
        app_id = rng.choices((1,2,3,4), weights=(1.0, 1.0, 1.0, 1.0), k=1)[0]
        language_code = ('en','ar','hi','ur')[(app_id - 1) % len(LANGUAGES)]
        region_id = (app_id - 1) % len(REGIONS) + 1
        app_menus = [row for row in menu_rows if row[1] == app_id and row[2] == language_code]
        initial_menu = app_menus[0][0]
        is_bad_week = bad_week_start <= day < bad_week_start + timedelta(days=7)
        drop_rate = 0.23 if app_id == 4 else 0.055
        if is_bad_week:
            drop_rate += 0.06
        roll = rng.random()
        outcome = 'dropped' if roll < drop_rate else ('transferred' if roll < drop_rate + 0.29 else 'self-served')
        duration = rng.randint(25, 720) if outcome == 'transferred' else rng.randint(12, 360)
        ended = started + timedelta(seconds=duration)
        caller_phone = f'+00 {rng.randrange(100,1000):03d} {rng.randrange(1000000,10000000):07d}'
        customer_number = f'SYN-{rng.randrange(10000000,100000000):08d}'
        calls.append((call_id, app_id, initial_menu, language_code, region_id, started.isoformat(sep=' '), ended.isoformat(sep=' '), duration, outcome, caller_phone, customer_number))
        count = 4 if call_id <= 30000 else 3
        call_menu_ids = [initial_menu] + [app_menus[1][0]] * (count - 1)
        error_id = None
        error_probability = 0.34 if is_bad_week else (0.11 if app_id == 4 else 0.035)
        if rng.random() < error_probability:
            error_id = 1 + len(errors)
            err_menu = call_menu_ids[rng.randrange(count)]
            err_time = started + timedelta(seconds=rng.randrange(max(duration, 1)))
            errors.append((error_id, call_id, err_menu, err_time.isoformat(sep=' '), rng.choice(ERROR_TYPES), rng.choice(ERROR_LOCATIONS)))
        for step_number, step_menu in enumerate(call_menu_ids, 1):
            option = rng.choice(option_by_menu[step_menu])
            step_time = started + timedelta(seconds=min(duration, (duration * step_number) // (count + 1)))
            steps.append((len(steps) + 1, call_id, step_number, step_menu, option, error_id if step_number == 1 else None, step_time.isoformat(sep=' ')))
        if outcome == 'transferred':
            queue_id = region_id + (app_id - 1) * len(REGIONS)
            transfers.append((len(transfers) + 1, call_id, queue_id, rng.choice(TRANSFER_REASONS), rng.randint(5, 840)))
        elif outcome == 'self-served':
            transactions.append((len(transactions) + 1, call_id, call_menu_ids[-1], rng.choice(TRANSACTION_TYPES), rng.randrange(10) != 0))
    db.executemany('INSERT INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?)', calls)
    db.executemany('INSERT INTO errors VALUES (?,?,?,?,?,?)', errors)
    db.executemany('INSERT INTO call_steps VALUES (?,?,?,?,?,?,?)', steps)
    db.executemany('INSERT INTO transfers VALUES (?,?,?,?,?)', transfers)
    db.executemany('INSERT INTO self_service_transactions VALUES (?,?,?,?,?)', transactions)
    if len(steps) != STEP_COUNT:
        raise ValueError(f'generated {len(steps)} call steps, expected {STEP_COUNT}')
    db.commit()
    db.close()
    return path


if __name__ == '__main__':
    result = build_database()
    print(result)

