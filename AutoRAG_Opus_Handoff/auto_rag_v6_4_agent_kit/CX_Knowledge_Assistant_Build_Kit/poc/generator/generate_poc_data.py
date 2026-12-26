"""
CX Knowledge Assistant - POC data generator
============================================

Builds a small, realistic contact-center database for the proof of concept,
with five planted problems whose causes are known in advance.

Outputs (paths relative to the kit root):
  poc/database/CC_POC_create_and_load.sql   T-SQL script for SQL Server
  poc/database/cc_poc_reference.sqlite      Same data in SQLite (for checking golden answers)

Deterministic: the same seed always produces the same data, so golden
answers never drift. Run:  python3 generate_poc_data.py
"""

import hashlib
import math
import random
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

SEED = 20261126
rng = random.Random(SEED)

KIT = Path(__file__).resolve().parents[2]
OUT_SQL = KIT / "poc" / "database" / "CC_POC_create_and_load.sql"
OUT_SQLITE = KIT / "poc" / "database" / "cc_poc_reference.sqlite"

START = date(2026, 11, 1)
END = date(2026, 11, 26)          # inclusive; POC "today" = 2026-11-27
DAYS = [START + timedelta(d) for d in range((END - START).days + 1)]
INTERVALS = 48                    # half-hour intervals
SEC = 1800

# ---------------------------------------------------------------- queues
QUEUES = [
    # id, code, name_en, name_ar, channel, segment, wfm_skill, thr, target, base_daily, aht, conc, patience
    ("Q01", "VOICE_PRESTIGE", "Voice - Prestige", "صوت - بريستيج", "Voice", "Prestige", "SKL_PRESTIGE_V", 15, 0.90, 1200, 360, 1, 180),
    ("Q02", "VOICE_CONS_EN", "Voice - Consumer English", "صوت - أفراد إنجليزي", "Voice", "Consumer", "SKL_CONS_EN_V", 20, 0.80, 3000, 300, 1, 120),
    ("Q03", "VOICE_CONS_AR", "Voice - Consumer Arabic", "صوت - أفراد عربي", "Voice", "Consumer", "SKL_CONS_AR_V", 20, 0.80, 4000, 320, 1, 120),
    ("Q04", "VOICE_BUSINESS", "Voice - Business", "صوت - الشركات", "Voice", "Business", "SKL_BUSINESS_V", 20, 0.85, 900, 420, 1, 150),
    ("Q05", "CHAT_CONS", "Chat - Consumer", "محادثة - أفراد", "Chat", "Consumer", "SKL_CHAT", 60, 0.80, 1500, 600, 2, 300),
    ("Q06", "WHATSAPP_CONS", "WhatsApp - Consumer", "واتساب - أفراد", "WhatsApp", "Consumer", "SKL_WHATSAPP", 120, 0.80, 1000, 900, 3, 600),
    ("Q07", "EMAIL_CONS", "Email - Consumer", "بريد إلكتروني - أفراد", "Email", "Consumer", "SKL_EMAIL", 86400, 0.90, 800, 480, 1, 0),
]
LIVE_QUEUES = [q for q in QUEUES if q[4] != "Email"]

# Day-of-week factor (UAE weekend = Saturday, Sunday)
DOW = {0: 1.10, 1: 1.0, 2: 1.0, 3: 1.0, 4: 0.95, 5: 0.70, 6: 0.75}


def intraday_profile():
    w = []
    for i in range(INTERVALS):
        h = i / 2
        if h < 6:
            v = 0.15
        elif h < 8:
            v = 0.15 + (h - 6) * 0.35
        elif h < 10:
            v = 0.85 + (h - 8) * 0.35
        elif h < 13:
            v = 1.6
        elif h < 16:
            v = 1.25
        elif h < 20:
            v = 1.45
        elif h < 22:
            v = 1.45 - (h - 20) * 0.45
        else:
            v = 0.55 - (h - 22) * 0.18
        w.append(v)
    s = sum(w)
    return [x / s for x in w]


PROFILE = intraday_profile()


def t_of(i):
    return f"{i // 2:02d}:{(i % 2) * 30:02d}:00"


# ---------------------------------------------------------------- Erlang C
def erlang_c(n, a):
    """Probability of waiting. n servers (int), a traffic (Erlangs)."""
    if n <= 0 or a <= 0:
        return 0.0 if a <= 0 else 1.0
    if a >= n:
        return 1.0
    inv_b = 1.0
    for k in range(1, n + 1):
        inv_b = 1.0 + inv_b * k / a
    b = 1.0 / inv_b
    return n * b / (n - a * (1 - b))


def sl_erlang(n, a, h, t):
    if a <= 0:
        return 1.0
    if n <= a:
        return 0.0
    return max(0.0, 1.0 - erlang_c(n, a) * math.exp(-(n - a) * t / h))


def asa_erlang(n, a, h):
    if a <= 0:
        return 0.0
    if n <= a:
        return float("inf")
    return erlang_c(n, a) * h / (n - a)


def required_agents(lam, h, t, target):
    a = lam * h / SEC
    if a <= 0:
        return 0
    n = max(1, math.ceil(a))
    while sl_erlang(n, a, h, t) < target:
        n += 1
    return n


def outcome(n_float, lam, h, t, patience):
    """Return (sl, asa) for fractional logged-in agents using interpolation and an overload rule."""
    a = lam * h / SEC
    if lam <= 0:
        return 1.0, 0.0
    lo, hi = math.floor(n_float), math.ceil(n_float)
    frac = n_float - lo

    def one(n):
        if n > a + 0.3:
            return sl_erlang(n, a, h, t), asa_erlang(n, a, h)
        rho = a / max(n, 0.5)
        sl = min(0.35, max(0.03, 0.35 * (1 / rho) ** 6))
        asa = min(900.0, max(120.0, 120 + h * (rho - 0.9) * 3))
        return sl, asa

    s1, w1 = one(lo)
    s2, w2 = one(hi)
    return s1 + (s2 - s1) * frac, w1 + (w2 - w1) * frac


# ---------------------------------------------------------------- planted problems
D = date.fromisoformat
P1_DAY, P1_IV = D("2026-11-26"), range(20, 34)      # Prestige staffing gap 10:00-16:30
P2_DAY, P2_IV = D("2026-11-18"), {18: 1.6, 19: 1.6, 20: 1.6, 21: 1.6, 22: 1.2}  # IVR outage 09:00-11:00
P3_DAY, P3_IV = D("2026-11-24"), range(26, 36)      # Billing slowness AHT spike 13:00-17:30
P4_DAY = D("2026-11-16")                              # Chat campaign surge
P5_FROM = D("2026-11-19")                             # Email backlog growth

# ---------------------------------------------------------------- tables
rows = {k: [] for k in [
    "dim_queue", "dim_calendar", "dim_agent", "fact_queue_interval", "fact_wfm_interval",
    "fact_ivr_interval", "fact_email_daily", "fact_agent_daily", "fact_operational_event",
    "fact_interaction", "app_users"]}

for q in QUEUES:
    qid, code, en, ar, ch, seg, skl, thr, tgt, base, aht, conc, pat = q
    rows["dim_queue"].append(dict(queue_id=qid, queue_code=code, queue_name=en, queue_name_ar=ar, channel=ch,
                                  segment=seg, wfm_skill_code=skl, sl_threshold_sec=thr, sl_target_pct=round(tgt * 100, 1),
                                  concurrency=conc, is_active=1))

for d in DAYS:
    rows["dim_calendar"].append(dict(cal_date=d.isoformat(), day_name=d.strftime("%A"),
                                     is_weekend=1 if d.weekday() in (5, 6) else 0,
                                     is_public_holiday=0, holiday_name=None))

FIRST = ["Ahmed", "Fatima", "Omar", "Aisha", "Khalid", "Mariam", "Yousef", "Noura", "Hassan", "Layla", "Saeed",
         "Hind", "Rashid", "Sara", "Ali", "Reem", "Majid", "Amna", "Tariq", "Huda", "Faisal", "Latifa", "Sultan",
         "Shamma", "Rahul", "Priya", "John", "Maria", "Joseph", "Anita"]
LAST = ["Al Mansoori", "Al Hashimi", "Khan", "Al Suwaidi", "Al Nuaimi", "Haddad", "Nair", "Fernandes", "Al Ali",
        "Saleh", "Qasim", "Rahman", "Al Marri", "Pillai", "Daoud"]
TEAM_SIZE = {"Q01": 18, "Q02": 30, "Q03": 35, "Q04": 15, "Q05": 16, "Q06": 12, "Q07": 10}
agents_by_q = {}
n = 0
for q in QUEUES:
    qid = q[0]
    agents_by_q[qid] = []
    for k in range(TEAM_SIZE[qid]):
        n += 1
        aid = f"A{n:03d}"
        agents_by_q[qid].append(aid)
        rows["dim_agent"].append(dict(
            agent_id=aid, agent_name=f"{rng.choice(FIRST)} {rng.choice(LAST)}",
            team=f"Team {q[2]}", primary_queue_id=qid, site=rng.choice(["Dubai", "Dubai", "Abu Dhabi"]),
            hire_date=(date(2019, 1, 1) + timedelta(rng.randint(0, 2400))).isoformat(), is_active=1))

# ---- interval facts
for d in DAYS:
    dow = DOW[d.weekday()]
    for q in LIVE_QUEUES:
        qid, code, en, ar, ch, seg, skl, thr, tgt, base, aht, conc, pat = q
        h_fc = aht / conc
        for i in range(INTERVALS):
            expected = base * dow * PROFILE[i]
            fc = max(0, round(expected * rng.uniform(0.96, 1.04)))
            act = max(0, round(expected * rng.gauss(1.0, 0.06)))
            aht_act = aht * rng.uniform(0.95, 1.05)
            if qid == "Q05" and d == P4_DAY:
                act = round(act * 1.35)
            if qid in ("Q02", "Q03") and d == P2_DAY and i in P2_IV:
                act = round(act * P2_IV[i])
            if qid == "Q03" and d == P3_DAY and i in P3_IV:
                aht_act *= 1.45
            req = required_agents(fc, h_fc, thr, tgt)
            if ch == "Voice" and req == 0:
                req = 1
            sched = req + (rng.randint(1, 3) if req > 0 else 0)
            logged = round(sched * rng.uniform(0.93, 1.0), 1)
            if qid == "Q01" and d == P1_DAY and i in P1_IV:
                logged = round(logged * 0.55, 1)
            h_act = aht_act / conc
            sl, asa = outcome(logged, act, h_act, thr, pat)
            if asa == float("inf"):
                asa = 900.0
            ab_rate = 0.6 * (1 - math.exp(-asa / (pat * 2))) if act > 0 else 0.0
            abandoned = round(act * ab_rate)
            short = round(abandoned * 0.3)
            ab_within = short + round((abandoned - short) * (0.4 if sl > 0.5 else 0.15))
            answered = act - abandoned
            ans_sl = min(answered, round(answered * sl))
            wait = round(answered * asa)
            if ch == "Voice":
                talk_r, hold_r, acw_r = 0.75, 0.08, 0.17
            else:
                talk_r, hold_r, acw_r = 0.85, 0.0, 0.15
            handle_total = answered * aht_act
            rows["fact_queue_interval"].append(dict(
                interval_start=f"{d.isoformat()} {t_of(i)}", interval_date=d.isoformat(), interval_time=t_of(i),
                queue_id=qid, offered=act, answered=answered, abandoned=abandoned, abandoned_short=short,
                abandoned_within_threshold=ab_within, answered_within_threshold=ans_sl,
                total_wait_answered_sec=wait, total_talk_sec=round(handle_total * talk_r),
                total_hold_sec=round(handle_total * hold_r), total_acw_sec=round(handle_total * acw_r),
                transfers=round(answered * rng.uniform(0.02, 0.05)), logged_in_agents=logged))
            rows["fact_wfm_interval"].append(dict(
                interval_start=f"{d.isoformat()} {t_of(i)}", interval_date=d.isoformat(), interval_time=t_of(i),
                skill_code=skl, forecast_volume=fc, forecast_aht_sec=aht, required_agents=req,
                scheduled_agents=sched))

# ---- IVR
for d in DAYS:
    dow = DOW[d.weekday()]
    for i in range(INTERVALS):
        cons_exp = (3000 + 4000) * dow * PROFILE[i]
        entered = round(cons_exp / 0.6 * rng.uniform(0.95, 1.05))
        dropped = round(entered * rng.uniform(0.02, 0.04))
        contained = round(entered * rng.uniform(0.38, 0.42))
        errors = rng.randint(0, 3)
        if d == P2_DAY and 18 <= i <= 21:
            contained = round(entered * 0.05)
            errors = rng.randint(180, 260)
        elif d == P2_DAY and i == 22:
            contained = round(entered * 0.25)
            errors = rng.randint(40, 70)
        rows["fact_ivr_interval"].append(dict(
            interval_start=f"{d.isoformat()} {t_of(i)}", interval_date=d.isoformat(), interval_time=t_of(i),
            ivr_application="CONSUMER_MAIN_IVR", calls_entered=entered, self_served=contained,
            transferred_to_agent=entered - contained - dropped, dropped_in_ivr=dropped, ivr_errors=errors))

# ---- Email daily backlog
backlog = 350
for d in DAYS:
    dow = DOW[d.weekday()]
    received = round(800 * dow * rng.uniform(0.92, 1.08))
    if d >= P5_FROM:
        received = round(received * 1.25)
    capacity = round(800 * dow * rng.uniform(0.97, 1.05))
    if d >= P5_FROM:
        capacity = round(capacity * 0.80)
    opening = backlog
    handled = min(opening + received, capacity)
    closing = opening + received - handled
    sla_frac = max(0.40, min(0.97, 0.93 - (opening - 350) / 3000))
    rows["fact_email_daily"].append(dict(
        report_date=d.isoformat(), queue_id="Q07", opening_backlog=opening, received=received, handled=handled,
        handled_within_sla=round(handled * sla_frac), closing_backlog=closing,
        oldest_item_age_hours=round(min(96, 6 + opening / 40), 1)))
    backlog = closing

# ---- Agent daily
email_leave = set(agents_by_q["Q07"][:2])
for qid, agents in agents_by_q.items():
    aht = [q for q in QUEUES if q[0] == qid][0][10]
    for idx, aid in enumerate(agents):
        off_days = (5, 6) if idx % 10 < 7 else ((idx % 5), (idx % 5 + 1) % 7)
        for d in DAYS:
            if d.weekday() in off_days:
                continue
            sched = 32400
            status, reason = "Present", None
            if rng.random() < 0.04:
                status, reason = "Absent", rng.choice(["Sick", "Unplanned"])
            if qid == "Q07" and d >= P5_FROM and aid in email_leave:
                status, reason = "Absent", "Annual leave"
            rec = dict(work_date=d.isoformat(), agent_id=aid, scheduled_sec=sched, status=status,
                       absence_reason=reason, logged_in_sec=0, break_sec=0, meeting_sec=0, training_sec=0,
                       other_aux_sec=0, talk_sec=0, hold_sec=0, acw_sec=0, available_sec=0, handled=0,
                       in_adherence_sec=0)
            if status == "Present":
                login = sched - rng.randint(0, 600)
                brk = 3600 + rng.randint(-300, 300)
                meet = 1800 if rng.random() < 0.10 else 0
                trn = 3600 if rng.random() < 0.05 else 0
                oth = rng.randint(0, 900)
                prod = login - brk - meet - trn - oth
                occ = rng.uniform(0.78, 0.90)
                handle = prod * occ
                handled = round(handle / aht)
                talk_r, hold_r = (0.75, 0.08) if qid in ("Q01", "Q02", "Q03", "Q04") else (0.85, 0.0)
                rec.update(logged_in_sec=login, break_sec=brk, meeting_sec=meet, training_sec=trn, other_aux_sec=oth,
                           talk_sec=round(handle * talk_r), hold_sec=round(handle * hold_r),
                           acw_sec=round(handle * (1 - talk_r - hold_r)), available_sec=round(prod - handle),
                           handled=handled, in_adherence_sec=round(sched * rng.uniform(0.86, 0.96)))
            rows["fact_agent_daily"].append(rec)

# Planted P1: 7 scheduled Prestige agents absent sick on 2026-11-26
p1_recs = [r for r in rows["fact_agent_daily"]
           if r["work_date"] == P1_DAY.isoformat() and r["agent_id"] in agents_by_q["Q01"]]
sick = 0
for r in p1_recs:
    if sick < 7:
        for k in ["logged_in_sec", "break_sec", "meeting_sec", "training_sec", "other_aux_sec", "talk_sec",
                  "hold_sec", "acw_sec", "available_sec", "handled", "in_adherence_sec"]:
            r[k] = 0
        r["status"], r["absence_reason"] = "Absent", "Sick"
        sick += 1
    elif r["status"] == "Absent":   # keep remaining Prestige agents present that day
        r["status"], r["absence_reason"] = "Present", None
        login = 32400 - 120
        prod = login - 3600 - 300
        handle = prod * 0.88
        r.update(logged_in_sec=login, break_sec=3600, other_aux_sec=300, talk_sec=round(handle * 0.75),
                 hold_sec=round(handle * 0.08), acw_sec=round(handle * 0.17), available_sec=round(prod - handle),
                 handled=round(handle / 360), in_adherence_sec=round(32400 * 0.92))

# ---- Operational events
rows["fact_operational_event"] = [
    dict(event_id="EV-1001", event_type="Maintenance", system_name="CRM", severity="Minor",
         start_time="2026-11-09 02:00:00", end_time="2026-11-09 02:20:00",
         description="Planned CRM maintenance window. No customer impact expected."),
    dict(event_id="EV-1002", event_type="Campaign", system_name="Marketing SMS", severity="Info",
         start_time="2026-11-16 09:00:00", end_time="2026-11-16 23:59:00",
         description="Double Data offer SMS sent to 400,000 prepaid customers with a chat link."),
    dict(event_id="EV-1003", event_type="Outage", system_name="IVR self-service", severity="Critical",
         start_time="2026-11-18 08:55:00", end_time="2026-11-18 11:05:00",
         description="IVR self-service platform outage: bill payment and balance menus failed and transferred callers to agents."),
    dict(event_id="EV-1004", event_type="Degradation", system_name="Billing system", severity="Major",
         start_time="2026-11-24 12:50:00", end_time="2026-11-24 18:10:00",
         description="Billing system slow response; customer bill screens took 30-60 seconds to load in CRM."),
]

# ---- Interactions sample (with Arabic and English notes)
WRAP = {
    "Billing inquiry": ("Customer asked about bill amount and due date. Explained charges.", "استفسر العميل عن مبلغ الفاتورة وتاريخ الاستحقاق. تم شرح الرسوم."),
    "Payment": ("Customer made a payment and asked for confirmation.", "قام العميل بالدفع وطلب تأكيد العملية."),
    "Plan change": ("Customer requested to change plan. Upgrade completed.", "طلب العميل تغيير الباقة. تم الترقية بنجاح."),
    "Network issue": ("Customer reported weak signal at home. Ticket raised to network team.", "أبلغ العميل عن ضعف الإشارة في المنزل. تم رفع تذكرة لفريق الشبكة."),
    "Roaming": ("Customer asked about roaming packages before travel.", "استفسر العميل عن باقات التجوال قبل السفر."),
    "SIM replacement": ("Customer lost SIM. Replacement process explained.", "فقد العميل الشريحة. تم شرح إجراءات الاستبدال."),
    "Complaint": ("Customer unhappy with service. Complaint logged for follow up.", "العميل غير راضٍ عن الخدمة. تم تسجيل شكوى للمتابعة."),
    "Technical support": ("Customer could not access mobile data. Reset APN settings.", "لم يتمكن العميل من استخدام بيانات الجوال. تمت إعادة ضبط الإعدادات."),
}
SPECIAL = {
    "P2": ("IVR payment", "Customer could not pay bill through IVR, self-service menu not working.",
           "لم يتمكن العميل من دفع الفاتورة عبر الرد الآلي، قائمة الخدمة الذاتية لا تعمل."),
    "P3": ("Billing inquiry", "System slow, billing screen took very long to load. Customer waited on hold.",
           "النظام بطيء، شاشة الفواتير استغرقت وقتا طويلا للتحميل. انتظر العميل على الخط."),
    "P1": ("Complaint", "Customer complained about very long waiting time before answer.",
           "اشتكى العميل من طول مدة الانتظار قبل الرد."),
    "P4": ("Plan change", "Customer asked about the Double Data SMS offer and how to activate it.",
           "استفسر العميل عن عرض مضاعفة البيانات في الرسالة وكيفية تفعيله."),
}
iid = 0


def add_interaction(d, qid, i, wrap, en, ar, wait_hi=40, handle_mult=1.0):
    global iid
    iid += 1
    q = [x for x in QUEUES if x[0] == qid][0]
    lang = "ar" if (qid == "Q03" or (qid in ("Q05", "Q06", "Q07") and rng.random() < 0.5)) else "en"
    ts = datetime.combine(d, datetime.min.time()) + timedelta(seconds=i * SEC + rng.randint(0, SEC - 1))
    outcome_ = rng.choices(["Resolved", "Transferred", "Callback"], [0.86, 0.09, 0.05])[0]
    csat = rng.choices([None, 1, 2, 3, 4, 5], [0.6, 0.03, 0.04, 0.08, 0.12, 0.13])[0]
    if wrap == "Complaint" and csat is not None:
        csat = min(csat, 3)
    rows["fact_interaction"].append(dict(
        interaction_id=f"I{iid:06d}", interaction_date=d.isoformat(), start_time=ts.strftime("%Y-%m-%d %H:%M:%S"),
        queue_id=qid, agent_id=rng.choice(agents_by_q[qid]), channel=q[4], customer_ref=f"C{rng.randint(100000, 999999)}",
        wait_sec=rng.randint(0, wait_hi), handle_sec=round(q[10] * rng.uniform(0.7, 1.3) * handle_mult),
        outcome=outcome_, wrap_code=wrap, language=lang, notes_text=ar if lang == "ar" else en, csat_score=csat))


weights = [q[9] for q in QUEUES]
for _ in range(1500):
    q = rng.choices(QUEUES, weights)[0]
    d = rng.choice(DAYS)
    i = rng.choices(range(INTERVALS), PROFILE)[0]
    wrap = rng.choice(list(WRAP))
    add_interaction(d, q[0], i, wrap, *WRAP[wrap])
for _ in range(60):
    add_interaction(P2_DAY, rng.choice(["Q02", "Q03"]), rng.choice(list(P2_IV)), *SPECIAL["P2"], wait_hi=400)
for _ in range(50):
    add_interaction(P3_DAY, "Q03", rng.choice(list(P3_IV)), *SPECIAL["P3"], handle_mult=1.45)
for _ in range(30):
    add_interaction(P1_DAY, "Q01", rng.choice(list(P1_IV)), *SPECIAL["P1"], wait_hi=600)
for _ in range(40):
    add_interaction(P4_DAY, "Q05", rng.randint(18, 44), *SPECIAL["P4"], wait_hi=300)
rows["fact_interaction"].sort(key=lambda r: r["start_time"])

# ---- Users (password = SHA-256 hex of salt + password)
USERS = [("admin", "System Admin", "Admin@123", "admin", "ALL"),
         ("ops.manager", "Operations Manager", "Ops@123", "user", "ALL"),
         ("voice.lead", "Voice Team Lead", "Voice@123", "user", "Q01,Q02,Q03,Q04"),
         ("email.lead", "Email Team Lead", "Email@123", "user", "Q07")]
for u, name, pw, role, allowed in USERS:
    salt = hashlib.sha256(f"{SEED}-{u}".encode()).hexdigest()[:16]
    rows["app_users"].append(dict(username=u, display_name=name, password_salt=salt,
                                  password_hash=hashlib.sha256((salt + pw).encode()).hexdigest(),
                                  role=role, allowed_queues=allowed, is_active=1))

# ---------------------------------------------------------------- DDL
DDL = {
    "dim_queue": [("queue_id", "VARCHAR(10) NOT NULL PRIMARY KEY"), ("queue_code", "VARCHAR(30) NOT NULL"),
                  ("queue_name", "NVARCHAR(100) NOT NULL"), ("queue_name_ar", "NVARCHAR(100) NULL"),
                  ("channel", "VARCHAR(20) NOT NULL"), ("segment", "VARCHAR(20) NOT NULL"),
                  ("wfm_skill_code", "VARCHAR(30) NOT NULL"), ("sl_threshold_sec", "INT NOT NULL"),
                  ("sl_target_pct", "DECIMAL(5,1) NOT NULL"), ("concurrency", "INT NOT NULL"), ("is_active", "BIT NOT NULL")],
    "dim_calendar": [("cal_date", "DATE NOT NULL PRIMARY KEY"), ("day_name", "VARCHAR(10) NOT NULL"),
                     ("is_weekend", "BIT NOT NULL"), ("is_public_holiday", "BIT NOT NULL"), ("holiday_name", "NVARCHAR(100) NULL")],
    "dim_agent": [("agent_id", "VARCHAR(10) NOT NULL PRIMARY KEY"), ("agent_name", "NVARCHAR(100) NOT NULL"),
                  ("team", "NVARCHAR(100) NOT NULL"), ("primary_queue_id", "VARCHAR(10) NOT NULL"),
                  ("site", "VARCHAR(30) NOT NULL"), ("hire_date", "DATE NOT NULL"), ("is_active", "BIT NOT NULL")],
    "fact_queue_interval": [("interval_start", "DATETIME2(0) NOT NULL"), ("interval_date", "DATE NOT NULL"),
                            ("interval_time", "TIME(0) NOT NULL"), ("queue_id", "VARCHAR(10) NOT NULL"),
                            ("offered", "INT NOT NULL"), ("answered", "INT NOT NULL"), ("abandoned", "INT NOT NULL"),
                            ("abandoned_short", "INT NOT NULL"), ("abandoned_within_threshold", "INT NOT NULL"),
                            ("answered_within_threshold", "INT NOT NULL"), ("total_wait_answered_sec", "BIGINT NOT NULL"),
                            ("total_talk_sec", "BIGINT NOT NULL"), ("total_hold_sec", "BIGINT NOT NULL"),
                            ("total_acw_sec", "BIGINT NOT NULL"), ("transfers", "INT NOT NULL"),
                            ("logged_in_agents", "DECIMAL(6,1) NOT NULL")],
    "fact_wfm_interval": [("interval_start", "DATETIME2(0) NOT NULL"), ("interval_date", "DATE NOT NULL"),
                          ("interval_time", "TIME(0) NOT NULL"), ("skill_code", "VARCHAR(30) NOT NULL"),
                          ("forecast_volume", "INT NOT NULL"), ("forecast_aht_sec", "INT NOT NULL"),
                          ("required_agents", "INT NOT NULL"), ("scheduled_agents", "INT NOT NULL")],
    "fact_ivr_interval": [("interval_start", "DATETIME2(0) NOT NULL"), ("interval_date", "DATE NOT NULL"),
                          ("interval_time", "TIME(0) NOT NULL"), ("ivr_application", "VARCHAR(40) NOT NULL"),
                          ("calls_entered", "INT NOT NULL"), ("self_served", "INT NOT NULL"),
                          ("transferred_to_agent", "INT NOT NULL"), ("dropped_in_ivr", "INT NOT NULL"),
                          ("ivr_errors", "INT NOT NULL")],
    "fact_email_daily": [("report_date", "DATE NOT NULL"), ("queue_id", "VARCHAR(10) NOT NULL"),
                         ("opening_backlog", "INT NOT NULL"), ("received", "INT NOT NULL"), ("handled", "INT NOT NULL"),
                         ("handled_within_sla", "INT NOT NULL"), ("closing_backlog", "INT NOT NULL"),
                         ("oldest_item_age_hours", "DECIMAL(6,1) NOT NULL")],
    "fact_agent_daily": [("work_date", "DATE NOT NULL"), ("agent_id", "VARCHAR(10) NOT NULL"),
                         ("scheduled_sec", "INT NOT NULL"), ("status", "VARCHAR(10) NOT NULL"),
                         ("absence_reason", "VARCHAR(30) NULL"), ("logged_in_sec", "INT NOT NULL"),
                         ("break_sec", "INT NOT NULL"), ("meeting_sec", "INT NOT NULL"), ("training_sec", "INT NOT NULL"),
                         ("other_aux_sec", "INT NOT NULL"), ("talk_sec", "INT NOT NULL"), ("hold_sec", "INT NOT NULL"),
                         ("acw_sec", "INT NOT NULL"), ("available_sec", "INT NOT NULL"), ("handled", "INT NOT NULL"),
                         ("in_adherence_sec", "INT NOT NULL")],
    "fact_operational_event": [("event_id", "VARCHAR(20) NOT NULL PRIMARY KEY"), ("event_type", "VARCHAR(20) NOT NULL"),
                               ("system_name", "NVARCHAR(60) NOT NULL"), ("severity", "VARCHAR(10) NOT NULL"),
                               ("start_time", "DATETIME2(0) NOT NULL"), ("end_time", "DATETIME2(0) NOT NULL"),
                               ("description", "NVARCHAR(400) NOT NULL")],
    "fact_interaction": [("interaction_id", "VARCHAR(10) NOT NULL PRIMARY KEY"), ("interaction_date", "DATE NOT NULL"),
                         ("start_time", "DATETIME2(0) NOT NULL"), ("queue_id", "VARCHAR(10) NOT NULL"),
                         ("agent_id", "VARCHAR(10) NOT NULL"), ("channel", "VARCHAR(20) NOT NULL"),
                         ("customer_ref", "VARCHAR(12) NOT NULL"), ("wait_sec", "INT NOT NULL"),
                         ("handle_sec", "INT NOT NULL"), ("outcome", "VARCHAR(20) NOT NULL"),
                         ("wrap_code", "NVARCHAR(40) NOT NULL"), ("language", "CHAR(2) NOT NULL"),
                         ("notes_text", "NVARCHAR(400) NOT NULL"), ("csat_score", "TINYINT NULL")],
    "app_users": [("username", "VARCHAR(40) NOT NULL PRIMARY KEY"), ("display_name", "NVARCHAR(100) NOT NULL"),
                  ("password_salt", "VARCHAR(32) NOT NULL"), ("password_hash", "VARCHAR(64) NOT NULL"),
                  ("role", "VARCHAR(20) NOT NULL"), ("allowed_queues", "VARCHAR(200) NOT NULL"), ("is_active", "BIT NOT NULL")],
}
ORDER = list(DDL)


def sql_lit(v):
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return repr(v) if isinstance(v, int) else f"{v}"
    s = str(v).replace("'", "''")
    return f"N'{s}'"


def write_tsql():
    out = []
    out.append("""/* =====================================================================
   CX Knowledge Assistant - POC database (CC_POC)
   Small, realistic contact-center data, 2026-11-01 to 2026-11-26,
   with five planted problems (see planted_problems.md).
   Generated by poc/generator/generate_poc_data.py (seed %d). Do not edit by hand:
   change the generator and run it again so golden answers stay correct.
   Run this whole script in SQL Server (2019 or newer) as a login that can create databases.
   ===================================================================== */
IF DB_ID('CC_POC') IS NULL CREATE DATABASE CC_POC;
GO
USE CC_POC;
GO
""" % SEED)
    for t in reversed(ORDER):
        out.append(f"IF OBJECT_ID('dbo.{t}', 'U') IS NOT NULL DROP TABLE dbo.{t};")
    out.append("GO")
    for t in ORDER:
        cols = ",\n    ".join(f"{c} {ty}" for c, ty in DDL[t])
        out.append(f"CREATE TABLE dbo.{t} (\n    {cols}\n);")
    out.append("GO")
    out.append("CREATE INDEX ix_fqi_date_queue ON dbo.fact_queue_interval (interval_date, queue_id);")
    out.append("CREATE INDEX ix_fwi_date_skill ON dbo.fact_wfm_interval (interval_date, skill_code);")
    out.append("CREATE INDEX ix_fad_date_agent ON dbo.fact_agent_daily (work_date, agent_id);")
    out.append("GO")
    out.append("SET NOCOUNT ON;")
    for t in ORDER:
        cols = [c for c, _ in DDL[t]]
        data = rows[t]
        for b in range(0, len(data), 500):
            chunk = data[b:b + 500]
            vals = ",\n".join("(" + ", ".join(sql_lit(r[c]) for c in cols) + ")" for r in chunk)
            out.append(f"INSERT INTO dbo.{t} ({', '.join(cols)}) VALUES\n{vals};")
        out.append("GO")
    out.append("""
/* Read-only login for the app (the app must only ever read). Change the password before real use. */
IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'poc_reader')
    CREATE LOGIN poc_reader WITH PASSWORD = 'PocReader#2026', CHECK_POLICY = OFF;
GO
USE CC_POC;
GO
IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'poc_reader')
    CREATE USER poc_reader FOR LOGIN poc_reader;
ALTER ROLE db_datareader ADD MEMBER poc_reader;
GO
SELECT 'CC_POC ready' AS status,
       (SELECT COUNT(*) FROM dbo.fact_queue_interval) AS queue_interval_rows,
       (SELECT COUNT(*) FROM dbo.fact_agent_daily) AS agent_day_rows,
       (SELECT COUNT(*) FROM dbo.fact_interaction) AS interaction_rows;
GO
""")
    OUT_SQL.write_text("\n".join(out), encoding="utf-8")


def write_sqlite():
    if OUT_SQLITE.exists():
        OUT_SQLITE.unlink()
    con = sqlite3.connect(OUT_SQLITE)
    for t in ORDER:
        cols = [c for c, _ in DDL[t]]
        con.execute(f"CREATE TABLE {t} ({', '.join(cols)})")
        con.executemany(f"INSERT INTO {t} VALUES ({', '.join('?' * len(cols))})",
                        [tuple(r[c] for c in cols) for r in rows[t]])
    con.commit()
    con.close()


if __name__ == "__main__":
    write_tsql()
    write_sqlite()
    for t in ORDER:
        print(f"{t:26s} {len(rows[t]):6d} rows")
    print("written:", OUT_SQL.name, OUT_SQLITE.name)
