"""Unit tests for contact_center_wfm plugins (WO-B2a v5).

All POC fixture vectors (P1-P5) are embedded inline (no runtime DB reads).
Python stdlib only (no third-party YAML dependency).
Extracted at build time read-only (sqlite3 URI ?mode=ro) from
poc/database/cc_poc_reference.sqlite using the exact queries below:

- P1-P4 (parameters:
    P1=('Q01', '2026-11-26', '10:00:00', '17:00:00'),
    P2=('Q02', '2026-11-18', '09:00:00', '11:00:00'),
    P3=('Q03', '2026-11-24', '13:00:00', '18:00:00'),
    P4=('Q05', '2026-11-16', '00:00:00', '24:00:00')):
    SELECT fqi.offered,
           round((fqi.total_talk_sec + fqi.total_hold_sec + fqi.total_acw_sec) * 1.0 / fqi.answered, 6) AS aht,
           fqi.logged_in_agents,
           fwi.forecast_volume, fwi.forecast_aht_sec AS forecast_aht,
           fwi.required_agents, fwi.scheduled_agents
    FROM fact_queue_interval fqi
    JOIN dim_queue dq ON dq.queue_id = fqi.queue_id
    JOIN fact_wfm_interval fwi ON fwi.skill_code = dq.wfm_skill_code AND fwi.interval_start = fqi.interval_start
    WHERE fqi.queue_id = ? AND fqi.interval_date = ?
      AND fqi.interval_time >= ? AND fqi.interval_time < ?
    ORDER BY fqi.interval_start

- P5 window days (2026-11-19 through 2026-11-26):
    SELECT CAST((strftime('%w', report_date) + 6) % 7 AS INTEGER) AS weekday,
           opening_backlog, received, handled, closing_backlog
    FROM fact_email_daily
    WHERE queue_id = 'Q07' AND report_date >= '2026-11-19' AND report_date <= '2026-11-26'
    ORDER BY report_date

- P5 baseline days (2026-11-01 through 2026-11-18):
    SELECT CAST((strftime('%w', report_date) + 6) % 7 AS INTEGER) AS weekday,
           opening_backlog, received, handled, closing_backlog
    FROM fact_email_daily
    WHERE queue_id = 'Q07' AND report_date < '2026-11-19'
    ORDER BY report_date
"""
import ast
import hashlib
import importlib
import json
import math
import re
import sys
import unittest
from fractions import Fraction
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parent.parent
PACK_ROOT = KIT_ROOT / "domain" / "packs" / "contact_center_wfm"
PLUGINS_DIR = PACK_ROOT / "plugins"
MANIFEST_PATH = PACK_ROOT / "manifest.yaml"

if str(PLUGINS_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGINS_DIR))

import backlog_flow
import driver_decomposition
import erlang_c

FORBIDDEN_MODULES = {"os", "sys", "subprocess", "socket", "ctypes", "importlib"}
FORBIDDEN_CALLS = {"open", "eval", "exec", "__import__"}
ALL_CHANNELS = ("Voice", "Chat", "WhatsApp", "Email", "Complaint")

P1_INTERVALS = [{'offered': 43, 'aht': 356.32, 'logged_in_agents': 8.4, 'forecast_volume': 44, 'forecast_aht': 360, 'required_agents': 14, 'scheduled_agents': 16}, {'offered': 44, 'aht': 362.6, 'logged_in_agents': 8.6, 'forecast_volume': 45, 'forecast_aht': 360, 'required_agents': 14, 'scheduled_agents': 16}, {'offered': 42, 'aht': 350.0, 'logged_in_agents': 7.7, 'forecast_volume': 47, 'forecast_aht': 360, 'required_agents': 14, 'scheduled_agents': 15}, {'offered': 39, 'aht': 357.666667, 'logged_in_agents': 8.5, 'forecast_volume': 44, 'forecast_aht': 360, 'required_agents': 14, 'scheduled_agents': 16}, {'offered': 44, 'aht': 350.772727, 'logged_in_agents': 9.1, 'forecast_volume': 47, 'forecast_aht': 360, 'required_agents': 14, 'scheduled_agents': 17}, {'offered': 42, 'aht': 375.407407, 'logged_in_agents': 8.1, 'forecast_volume': 45, 'forecast_aht': 360, 'required_agents': 14, 'scheduled_agents': 15}, {'offered': 36, 'aht': 374.869565, 'logged_in_agents': 6.8, 'forecast_volume': 36, 'forecast_aht': 360, 'required_agents': 12, 'scheduled_agents': 13}, {'offered': 36, 'aht': 373.347826, 'logged_in_agents': 6.8, 'forecast_volume': 34, 'forecast_aht': 360, 'required_agents': 11, 'scheduled_agents': 13}, {'offered': 37, 'aht': 374.25, 'logged_in_agents': 8.1, 'forecast_volume': 35, 'forecast_aht': 360, 'required_agents': 12, 'scheduled_agents': 15}, {'offered': 35, 'aht': 346.275862, 'logged_in_agents': 8.2, 'forecast_volume': 35, 'forecast_aht': 360, 'required_agents': 12, 'scheduled_agents': 15}, {'offered': 34, 'aht': 369.12, 'logged_in_agents': 8.0, 'forecast_volume': 36, 'forecast_aht': 360, 'required_agents': 12, 'scheduled_agents': 15}, {'offered': 35, 'aht': 357.48, 'logged_in_agents': 7.3, 'forecast_volume': 34, 'forecast_aht': 360, 'required_agents': 11, 'scheduled_agents': 14}, {'offered': 42, 'aht': 363.076923, 'logged_in_agents': 8.2, 'forecast_volume': 42, 'forecast_aht': 360, 'required_agents': 13, 'scheduled_agents': 15}, {'offered': 38, 'aht': 374.115385, 'logged_in_agents': 7.6, 'forecast_volume': 40, 'forecast_aht': 360, 'required_agents': 13, 'scheduled_agents': 14}]
P2_INTERVALS = [{'offered': 149, 'aht': 301.676471, 'logged_in_agents': 18.0, 'forecast_volume': 81, 'forecast_aht': 300, 'required_agents': 18, 'scheduled_agents': 19}, {'offered': 150, 'aht': 297.54878, 'logged_in_agents': 21.7, 'forecast_volume': 97, 'forecast_aht': 300, 'required_agents': 21, 'scheduled_agents': 23}, {'offered': 152, 'aht': 307.141414, 'logged_in_agents': 26.0, 'forecast_volume': 113, 'forecast_aht': 300, 'required_agents': 24, 'scheduled_agents': 27}, {'offered': 190, 'aht': 305.609195, 'logged_in_agents': 23.4, 'forecast_volume': 112, 'forecast_aht': 300, 'required_agents': 23, 'scheduled_agents': 25}]
P3_INTERVALS = [{'offered': 124, 'aht': 472.622642, 'logged_in_agents': 24.6, 'forecast_volume': 115, 'forecast_aht': 320, 'required_agents': 25, 'scheduled_agents': 26}, {'offered': 107, 'aht': 452.467742, 'logged_in_agents': 26.2, 'forecast_volume': 117, 'forecast_aht': 320, 'required_agents': 26, 'scheduled_agents': 28}, {'offered': 114, 'aht': 472.327869, 'logged_in_agents': 27.9, 'forecast_volume': 119, 'forecast_aht': 320, 'required_agents': 26, 'scheduled_agents': 29}, {'offered': 114, 'aht': 473.169492, 'logged_in_agents': 27.4, 'forecast_volume': 121, 'forecast_aht': 320, 'required_agents': 27, 'scheduled_agents': 28}, {'offered': 118, 'aht': 453.9, 'logged_in_agents': 26.8, 'forecast_volume': 112, 'forecast_aht': 320, 'required_agents': 25, 'scheduled_agents': 27}, {'offered': 113, 'aht': 466.245283, 'logged_in_agents': 24.5, 'forecast_volume': 115, 'forecast_aht': 320, 'required_agents': 25, 'scheduled_agents': 26}, {'offered': 142, 'aht': 444.544118, 'logged_in_agents': 29.8, 'forecast_volume': 141, 'forecast_aht': 320, 'required_agents': 30, 'scheduled_agents': 32}, {'offered': 133, 'aht': 442.3125, 'logged_in_agents': 27.9, 'forecast_volume': 134, 'forecast_aht': 320, 'required_agents': 29, 'scheduled_agents': 30}, {'offered': 140, 'aht': 453.362319, 'logged_in_agents': 30.8, 'forecast_volume': 140, 'forecast_aht': 320, 'required_agents': 30, 'scheduled_agents': 33}, {'offered': 131, 'aht': 463.803279, 'logged_in_agents': 28.0, 'forecast_volume': 135, 'forecast_aht': 320, 'required_agents': 29, 'scheduled_agents': 30}]
P4_INTERVALS = [{'offered': 8, 'aht': 572.75, 'logged_in_agents': 5.7, 'forecast_volume': 6, 'forecast_aht': 600, 'required_agents': 3, 'scheduled_agents': 6}, {'offered': 8, 'aht': 582.625, 'logged_in_agents': 5.0, 'forecast_volume': 6, 'forecast_aht': 600, 'required_agents': 3, 'scheduled_agents': 5}, {'offered': 8, 'aht': 587.5, 'logged_in_agents': 4.7, 'forecast_volume': 6, 'forecast_aht': 600, 'required_agents': 3, 'scheduled_agents': 5}, {'offered': 8, 'aht': 601.0, 'logged_in_agents': 4.8, 'forecast_volume': 6, 'forecast_aht': 600, 'required_agents': 3, 'scheduled_agents': 5}, {'offered': 8, 'aht': 575.75, 'logged_in_agents': 3.8, 'forecast_volume': 6, 'forecast_aht': 600, 'required_agents': 3, 'scheduled_agents': 4}, {'offered': 8, 'aht': 578.375, 'logged_in_agents': 3.9, 'forecast_volume': 6, 'forecast_aht': 600, 'required_agents': 3, 'scheduled_agents': 4}, {'offered': 7, 'aht': 604.428571, 'logged_in_agents': 5.7, 'forecast_volume': 6, 'forecast_aht': 600, 'required_agents': 3, 'scheduled_agents': 6}, {'offered': 8, 'aht': 604.75, 'logged_in_agents': 4.8, 'forecast_volume': 6, 'forecast_aht': 600, 'required_agents': 3, 'scheduled_agents': 5}, {'offered': 8, 'aht': 619.625, 'logged_in_agents': 3.7, 'forecast_volume': 6, 'forecast_aht': 600, 'required_agents': 3, 'scheduled_agents': 4}, {'offered': 8, 'aht': 616.5, 'logged_in_agents': 5.9, 'forecast_volume': 6, 'forecast_aht': 600, 'required_agents': 3, 'scheduled_agents': 6}, {'offered': 7, 'aht': 623.714286, 'logged_in_agents': 4.9, 'forecast_volume': 6, 'forecast_aht': 600, 'required_agents': 3, 'scheduled_agents': 5}, {'offered': 8, 'aht': 606.875, 'logged_in_agents': 5.9, 'forecast_volume': 6, 'forecast_aht': 600, 'required_agents': 3, 'scheduled_agents': 6}, {'offered': 8, 'aht': 593.375, 'logged_in_agents': 5.6, 'forecast_volume': 6, 'forecast_aht': 600, 'required_agents': 3, 'scheduled_agents': 6}, {'offered': 18, 'aht': 590.666667, 'logged_in_agents': 5.7, 'forecast_volume': 13, 'forecast_aht': 600, 'required_agents': 4, 'scheduled_agents': 6}, {'offered': 28, 'aht': 609.68, 'logged_in_agents': 5.7, 'forecast_volume': 19, 'forecast_aht': 600, 'required_agents': 5, 'scheduled_agents': 6}, {'offered': 38, 'aht': 576.289474, 'logged_in_agents': 9.6, 'forecast_volume': 27, 'forecast_aht': 600, 'required_agents': 7, 'scheduled_agents': 10}, {'offered': 45, 'aht': 578.659091, 'logged_in_agents': 10.5, 'forecast_volume': 32, 'forecast_aht': 600, 'required_agents': 8, 'scheduled_agents': 11}, {'offered': 59, 'aht': 593.808511, 'logged_in_agents': 9.3, 'forecast_volume': 38, 'forecast_aht': 600, 'required_agents': 9, 'scheduled_agents': 10}, {'offered': 61, 'aht': 597.384615, 'logged_in_agents': 11.4, 'forecast_volume': 46, 'forecast_aht': 600, 'required_agents': 11, 'scheduled_agents': 12}, {'offered': 77, 'aht': 613.377049, 'logged_in_agents': 12.5, 'forecast_volume': 52, 'forecast_aht': 600, 'required_agents': 12, 'scheduled_agents': 13}, {'offered': 92, 'aht': 579.526316, 'logged_in_agents': 14.9, 'forecast_volume': 62, 'forecast_aht': 600, 'required_agents': 13, 'scheduled_agents': 15}, {'offered': 85, 'aht': 573.924242, 'logged_in_agents': 13.1, 'forecast_volume': 60, 'forecast_aht': 600, 'required_agents': 13, 'scheduled_agents': 14}, {'offered': 80, 'aht': 597.04918, 'logged_in_agents': 13.9, 'forecast_volume': 60, 'forecast_aht': 600, 'required_agents': 13, 'scheduled_agents': 14}, {'offered': 80, 'aht': 585.515152, 'logged_in_agents': 13.2, 'forecast_volume': 59, 'forecast_aht': 600, 'required_agents': 13, 'scheduled_agents': 14}, {'offered': 82, 'aht': 597.051724, 'logged_in_agents': 13.4, 'forecast_volume': 60, 'forecast_aht': 600, 'required_agents': 13, 'scheduled_agents': 14}, {'offered': 89, 'aht': 604.454545, 'logged_in_agents': 13.1, 'forecast_volume': 62, 'forecast_aht': 600, 'required_agents': 13, 'scheduled_agents': 14}, {'offered': 61, 'aht': 571.589286, 'logged_in_agents': 11.4, 'forecast_volume': 47, 'forecast_aht': 600, 'required_agents': 11, 'scheduled_agents': 12}, {'offered': 65, 'aht': 622.632653, 'logged_in_agents': 12.0, 'forecast_volume': 47, 'forecast_aht': 600, 'required_agents': 11, 'scheduled_agents': 12}, {'offered': 70, 'aht': 570.941176, 'logged_in_agents': 13.9, 'forecast_volume': 47, 'forecast_aht': 600, 'required_agents': 11, 'scheduled_agents': 14}, {'offered': 65, 'aht': 572.587302, 'logged_in_agents': 13.4, 'forecast_volume': 47, 'forecast_aht': 600, 'required_agents': 11, 'scheduled_agents': 14}, {'offered': 61, 'aht': 603.271186, 'logged_in_agents': 13.0, 'forecast_volume': 49, 'forecast_aht': 600, 'required_agents': 11, 'scheduled_agents': 14}, {'offered': 62, 'aht': 620.75, 'logged_in_agents': 12.5, 'forecast_volume': 50, 'forecast_aht': 600, 'required_agents': 11, 'scheduled_agents': 13}, {'offered': 66, 'aht': 574.230769, 'logged_in_agents': 15.2, 'forecast_volume': 57, 'forecast_aht': 600, 'required_agents': 13, 'scheduled_agents': 16}, {'offered': 81, 'aht': 590.396825, 'logged_in_agents': 14.2, 'forecast_volume': 55, 'forecast_aht': 600, 'required_agents': 12, 'scheduled_agents': 15}, {'offered': 73, 'aht': 618.666667, 'logged_in_agents': 14.3, 'forecast_volume': 57, 'forecast_aht': 600, 'required_agents': 13, 'scheduled_agents': 15}, {'offered': 77, 'aht': 570.790323, 'logged_in_agents': 13.2, 'forecast_volume': 55, 'forecast_aht': 600, 'required_agents': 12, 'scheduled_agents': 14}, {'offered': 80, 'aht': 575.60274, 'logged_in_agents': 14.6, 'forecast_volume': 55, 'forecast_aht': 600, 'required_agents': 12, 'scheduled_agents': 15}, {'offered': 72, 'aht': 571.098592, 'logged_in_agents': 15.5, 'forecast_volume': 57, 'forecast_aht': 600, 'required_agents': 13, 'scheduled_agents': 16}, {'offered': 72, 'aht': 619.507246, 'logged_in_agents': 15.0, 'forecast_volume': 58, 'forecast_aht': 600, 'required_agents': 13, 'scheduled_agents': 15}, {'offered': 76, 'aht': 615.467742, 'logged_in_agents': 13.3, 'forecast_volume': 56, 'forecast_aht': 600, 'required_agents': 12, 'scheduled_agents': 14}, {'offered': 81, 'aht': 599.857143, 'logged_in_agents': 13.1, 'forecast_volume': 57, 'forecast_aht': 600, 'required_agents': 13, 'scheduled_agents': 14}, {'offered': 58, 'aht': 591.368421, 'logged_in_agents': 13.4, 'forecast_volume': 49, 'forecast_aht': 600, 'required_agents': 11, 'scheduled_agents': 14}, {'offered': 54, 'aht': 590.596154, 'logged_in_agents': 11.6, 'forecast_volume': 40, 'forecast_aht': 600, 'required_agents': 9, 'scheduled_agents': 12}, {'offered': 39, 'aht': 605.974359, 'logged_in_agents': 10.4, 'forecast_volume': 30, 'forecast_aht': 600, 'required_agents': 8, 'scheduled_agents': 11}, {'offered': 27, 'aht': 620.037037, 'logged_in_agents': 8.6, 'forecast_volume': 22, 'forecast_aht': 600, 'required_agents': 6, 'scheduled_agents': 9}, {'offered': 24, 'aht': 578.565217, 'logged_in_agents': 5.7, 'forecast_volume': 18, 'forecast_aht': 600, 'required_agents': 5, 'scheduled_agents': 6}, {'offered': 18, 'aht': 609.888889, 'logged_in_agents': 6.7, 'forecast_volume': 15, 'forecast_aht': 600, 'required_agents': 5, 'scheduled_agents': 7}, {'offered': 16, 'aht': 570.125, 'logged_in_agents': 4.9, 'forecast_volume': 10, 'forecast_aht': 600, 'required_agents': 4, 'scheduled_agents': 5}]
P5_DAYS = [{'channel': 'Email', 'weekday': 3, 'opening_backlog': 254, 'received': 940, 'handled': 626, 'closing_backlog': 568}, {'channel': 'Email', 'weekday': 4, 'opening_backlog': 568, 'received': 950, 'handled': 614, 'closing_backlog': 904}, {'channel': 'Email', 'weekday': 5, 'opening_backlog': 904, 'received': 714, 'handled': 444, 'closing_backlog': 1174}, {'channel': 'Email', 'weekday': 6, 'opening_backlog': 1174, 'received': 784, 'handled': 484, 'closing_backlog': 1474}, {'channel': 'Email', 'weekday': 0, 'opening_backlog': 1474, 'received': 1171, 'handled': 728, 'closing_backlog': 1917}, {'channel': 'Email', 'weekday': 1, 'opening_backlog': 1917, 'received': 940, 'handled': 654, 'closing_backlog': 2203}, {'channel': 'Email', 'weekday': 2, 'opening_backlog': 2203, 'received': 1020, 'handled': 645, 'closing_backlog': 2578}, {'channel': 'Email', 'weekday': 3, 'opening_backlog': 2578, 'received': 952, 'handled': 646, 'closing_backlog': 2884}]
P5_BASELINE_DAYS = [{'channel': 'Email', 'weekday': 6, 'opening_backlog': 350, 'received': 601, 'handled': 595, 'closing_backlog': 356}, {'channel': 'Email', 'weekday': 0, 'opening_backlog': 356, 'received': 852, 'handled': 913, 'closing_backlog': 295}, {'channel': 'Email', 'weekday': 1, 'opening_backlog': 295, 'received': 843, 'handled': 824, 'closing_backlog': 314}, {'channel': 'Email', 'weekday': 2, 'opening_backlog': 314, 'received': 806, 'handled': 829, 'closing_backlog': 291}, {'channel': 'Email', 'weekday': 3, 'opening_backlog': 291, 'received': 821, 'handled': 795, 'closing_backlog': 317}, {'channel': 'Email', 'weekday': 4, 'opening_backlog': 317, 'received': 790, 'handled': 746, 'closing_backlog': 361}, {'channel': 'Email', 'weekday': 5, 'opening_backlog': 361, 'received': 535, 'handled': 550, 'closing_backlog': 346}, {'channel': 'Email', 'weekday': 6, 'opening_backlog': 346, 'received': 553, 'handled': 628, 'closing_backlog': 271}, {'channel': 'Email', 'weekday': 0, 'opening_backlog': 271, 'received': 904, 'handled': 855, 'closing_backlog': 320}, {'channel': 'Email', 'weekday': 1, 'opening_backlog': 320, 'received': 791, 'handled': 789, 'closing_backlog': 322}, {'channel': 'Email', 'weekday': 2, 'opening_backlog': 322, 'received': 748, 'handled': 837, 'closing_backlog': 233}, {'channel': 'Email', 'weekday': 3, 'opening_backlog': 233, 'received': 853, 'handled': 784, 'closing_backlog': 302}, {'channel': 'Email', 'weekday': 4, 'opening_backlog': 302, 'received': 709, 'handled': 759, 'closing_backlog': 252}, {'channel': 'Email', 'weekday': 5, 'opening_backlog': 252, 'received': 592, 'handled': 564, 'closing_backlog': 280}, {'channel': 'Email', 'weekday': 6, 'opening_backlog': 280, 'received': 633, 'handled': 628, 'closing_backlog': 285}, {'channel': 'Email', 'weekday': 0, 'opening_backlog': 285, 'received': 844, 'handled': 858, 'closing_backlog': 271}, {'channel': 'Email', 'weekday': 1, 'opening_backlog': 271, 'received': 851, 'handled': 812, 'closing_backlog': 310}, {'channel': 'Email', 'weekday': 2, 'opening_backlog': 310, 'received': 760, 'handled': 816, 'closing_backlog': 254}]


def _parse_manifest_plugins(manifest_path):
    """Parse flow-mapping plugin entries under plugins: using Python stdlib only."""
    lines = manifest_path.read_text(encoding="utf-8").splitlines()
    in_plugins = False
    entries = []
    for line in lines:
        if re.match(r"^plugins:\s*(#.*)?$", line):
            in_plugins = True
            continue
        if in_plugins:
            if line and not line[0].isspace():
                break
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            m = re.match(r"^-\s*\{(.*)\}\s*(#.*)?$", stripped)
            if not m:
                raise AssertionError(f"Unexpected plugin line in manifest.yaml: {line!r}")
            body = m.group(1)
            entry = {}
            for km in re.finditer(
                r"""([a-zA-Z0-9_]+)\s*:\s*(\[[^\]]*\]|"[^"]*"|'[^']*'|[^,}]+)""",
                body,
            ):
                key = km.group(1)
                raw = km.group(2).strip()
                if raw.startswith("[") and raw.endswith("]"):
                    inner = raw[1:-1].strip()
                    val = [x.strip().strip("\"'") for x in inner.split(",") if x.strip()]
                elif (raw.startswith('"') and raw.endswith('"')) or (
                    raw.startswith("'") and raw.endswith("'")
                ):
                    val = raw[1:-1]
                elif raw.isdigit():
                    val = int(raw)
                else:
                    val = raw
                entry[key] = val
            entries.append(entry)
    return entries


def _assert_clean_output(testcase, payload):
    serialized = json.dumps(payload, allow_nan=False)
    testcase.assertNotIn("root cause", serialized.lower())
    roundtrip = json.loads(serialized)
    testcase.assertEqual(roundtrip, payload)
    if isinstance(payload, dict) and "claim_level" in payload:
        testcase.assertIn(payload["claim_level"], ("L1", "L2"))


class TestErlangCPlugin(unittest.TestCase):
    def test_spec_reference_vectors(self):
        vectors = [
            (100, 300, 20, 0.80, 1800, 21, 0.8263, 16.05, 0.2318, 0.7937),
            (250, 360, 15, 0.90, 1800, 60, 0.9227, 4.22, 0.1173, 0.8333),
            (20, 420, 20, 0.85, 1800, 8, 0.8952, 15.48, 0.1228, 0.5833),
        ]
        for vol, aht, thr, tgt, iv, exp_n, exp_sl, exp_asa, exp_pw, exp_occ in vectors:
            res = erlang_c.required_agents(vol, aht, thr, tgt, iv, "Voice")
            _assert_clean_output(self, res)
            self.assertEqual(res["agents"], exp_n)
            self.assertAlmostEqual(res["service_level"], exp_sl, delta=0.0001)
            self.assertAlmostEqual(res["asa_sec"], exp_asa, delta=0.01)
            self.assertAlmostEqual(res["p_wait"], exp_pw, delta=0.0001)
            self.assertAlmostEqual(res["occupancy"], exp_occ, delta=0.0001)
            self.assertEqual(res["model"], "erlang_c_no_abandon")

            ev = erlang_c.evaluate(vol, aht, thr, exp_n, iv, "Voice")
            _assert_clean_output(self, ev)
            self.assertEqual(ev["status"], "ok")
            self.assertAlmostEqual(ev["service_level"], res["service_level"], places=12)

    def test_dv01_volume_zero(self):
        res = erlang_c.required_agents(0, 300, 20, 0.80, 1800, "Voice")
        _assert_clean_output(self, res)
        self.assertEqual(res["agents"], 0)
        self.assertEqual(res["traffic_erlangs"], 0.0)
        self.assertEqual(res["service_level"], 1.0)
        self.assertEqual(res["asa_sec"], 0.0)
        self.assertEqual(res["p_wait"], 0.0)
        self.assertEqual(res["occupancy"], 0.0)

        ev = erlang_c.evaluate(0, 300, 20, 0, 1800, "Voice")
        _assert_clean_output(self, ev)
        self.assertEqual(ev["status"], "ok")

    def test_dv02_threshold_zero(self):
        ev = erlang_c.evaluate(100, 300, 0, 21, 1800, "Voice")
        _assert_clean_output(self, ev)
        self.assertEqual(ev["status"], "ok")
        self.assertAlmostEqual(ev["service_level"], 1.0 - ev["p_wait"], places=12)
        self.assertAlmostEqual(ev["service_level"], 0.7682, delta=0.0001)

    def test_dv03_unstable_n_le_a_and_zero_agents(self):
        for n in (0, 10, 16):
            ev = erlang_c.evaluate(100, 300, 20, n, 1800, "Voice")
            _assert_clean_output(self, ev)
            self.assertEqual(ev["status"], "unstable")
            self.assertIsNone(ev["service_level"])
            self.assertIsNone(ev["asa_sec"])
            self.assertIsNone(ev["p_wait"])
            self.assertIsNone(ev["occupancy"])

    def test_dv04_target_ge_100_pct_refused(self):
        for bad_tgt in (1.0, 1.05, 0.0, -0.1):
            with self.assertRaises(erlang_c.PluginInputError):
                erlang_c.required_agents(100, 300, 20, bad_tgt, 1800, "Voice")

    def test_dv05_large_traffic_exact_reference_and_cap(self):
        # Exact rational reference for A=1000 (vol=6000, aht=300, thr=20, tgt=0.80, iv=1800)
        a_frac = Fraction(6000 * 300, 1800)
        inv = Fraction(1, 1)
        for j in range(1, 1016):
            inv = 1 + inv * j / a_frac
        b_exact = Fraction(1, 1) / inv
        pw_exact = (1015 * b_exact) / ((1015 - a_frac) + a_frac * b_exact)
        sl_exact = 1.0 - float(pw_exact) * math.exp(-(1015 - float(a_frac)) * 20 / 300)

        res = erlang_c.required_agents(6000, 300, 20, 0.80, 1800, "Voice")
        _assert_clean_output(self, res)
        self.assertEqual(res["agents"], 1015)
        self.assertAlmostEqual(res["service_level"], sl_exact, delta=1e-9)

        # A=10000 also computes cleanly without overflow or timeout
        res_10k = erlang_c.required_agents(60000, 300, 20, 0.80, 1800, "Voice")
        _assert_clean_output(self, res_10k)
        self.assertEqual(res_10k["agents"], 10021)
        self.assertGreaterEqual(res_10k["service_level"], 0.80)

        # F2 cap: extreme workload (volume=1e8, A~1.67e7) fails closed immediately
        with self.assertRaises(erlang_c.PluginInputError):
            erlang_c.required_agents(1e8, 300, 20, 0.80, 1800, "Voice")

    def test_dv06_agents_must_be_non_bool_int(self):
        for bad_agents in (20.5, True, False, -1, "21"):
            with self.assertRaises(erlang_c.PluginInputError):
                erlang_c.evaluate(100, 300, 20, bad_agents, 1800, "Voice")

    def test_dv07_unsupported_channels(self):
        for ch in ("Chat", "WhatsApp", "Email", "Complaint"):
            with self.assertRaises(erlang_c.UnsupportedModelError):
                erlang_c.required_agents(60, 600, 20, 0.80, 1800, ch)
            with self.assertRaises(erlang_c.UnsupportedModelError):
                erlang_c.evaluate(60, 600, 20, 25, 1800, ch)

    def test_dv08_mismatched_volume_interval(self):
        with self.assertRaises(erlang_c.PluginInputError):
            erlang_c.required_agents(
                2000, 300, 20, 0.80, 1800, "Voice", volume_interval_sec=86400
            )
        with self.assertRaises(erlang_c.PluginInputError):
            erlang_c.evaluate(
                2000, 300, 20, 50, 1800, "Voice", volume_interval_sec=86400
            )

    def test_a4_reciprocal_overflow_and_f1_bad_inputs_fail_closed(self):
        # A4 challenger probe: tiny traffic causes Erlang B reciprocal overflow,
        # which would otherwise zero out P(wait) and ASA (true ASA ~0.01 s).
        with self.assertRaises(erlang_c.PluginInputError):
            erlang_c.evaluate(1e-310, 1e308, 0, 1, 1e308, "Voice")

        # F1 overflow probes must raise PluginInputError (no raw OverflowError or inf/NaN)
        with self.assertRaises(erlang_c.PluginInputError):
            erlang_c.required_agents(1e308, 300, 20, 0.80, 1800, "Voice")
        with self.assertRaises(erlang_c.PluginInputError):
            erlang_c.evaluate(1e200, 1e200, 20, 5, 1800, "Voice")

        bad_calls = [
            (-1, 300, 20, 0.80, 1800, "Voice"),
            (float("nan"), 300, 20, 0.80, 1800, "Voice"),
            (float("inf"), 300, 20, 0.80, 1800, "Voice"),
            (float("-inf"), 300, 20, 0.80, 1800, "Voice"),
            (True, 300, 20, 0.80, 1800, "Voice"),
            ("100", 300, 20, 0.80, 1800, "Voice"),
            (100, 0, 20, 0.80, 1800, "Voice"),
            (100, -10, 20, 0.80, 1800, "Voice"),
            (100, 300, -1, 0.80, 1800, "Voice"),
            (100, 300, 20, 0.80, 0, "Voice"),
            (100, 300, 20, 0.80, 1800, ""),
        ]
        for args in bad_calls:
            with self.assertRaises(erlang_c.PluginInputError):
                erlang_c.required_agents(*args)


class TestDriverDecompositionPlugin(unittest.TestCase):
    def test_poc_p1_to_p4_vectors(self):
        cases = [
            ("P1", "Voice", P1_INTERVALS, -0.031, 0.008, -0.149, 0.629, "attendance_gap"),
            ("P2", "Voice", P2_INTERVALS, 0.464, 0.011, -0.089, 0.054, "volume"),
            ("P3", "Voice", P3_INTERVALS, -0.010, 0.361, -0.061, 0.054, "aht"),
            ("P4", "Chat", P4_INTERVALS, 0.305, -0.012, -0.217, 0.042, "volume"),
        ]
        for name, channel, ivs, exp_vol, exp_aht, exp_plan, exp_att, exp_top in cases:
            res = driver_decomposition.decompose(
                {"channel": channel, "materiality": 0.1, "intervals": ivs}
            )
            _assert_clean_output(self, res)
            u = res["utilisation"]
            self.assertAlmostEqual(u["volume"], exp_vol, delta=0.005, msg=name)
            self.assertAlmostEqual(u["aht"], exp_aht, delta=0.005, msg=name)
            self.assertAlmostEqual(u["planning_gap"], exp_plan, delta=0.005, msg=name)
            self.assertAlmostEqual(u["attendance_gap"], exp_att, delta=0.005, msg=name)
            self.assertEqual(res["material"][0], exp_top, msg=name)
            self.assertIsNone(res["sla_impact"])
            self.assertEqual(res["sla_impact_note"], "deferred per D18")
            self.assertEqual(res["claim_level"], "L2")

            # DV-10 and DV-15 identities within 1e-9
            work_a = sum(r["offered"] * r["aht"] for r in ivs)
            work_f = sum(r["forecast_volume"] * r["forecast_aht"] for r in ivs)
            sum_r = sum(r["required_agents"] for r in ivs)
            sum_l = sum(r["logged_in_agents"] for r in ivs)
            self.assertAlmostEqual(
                math.log(work_a / work_f), u["volume"] + u["aht"], delta=1e-9
            )
            rho_ratio = (work_a / sum_l) / (work_f / sum_r)
            self.assertAlmostEqual(u["total"], math.log(rho_ratio), delta=1e-9)

    def test_dv11_no_material_driver(self):
        res = driver_decomposition.decompose(
            {
                "channel": "Voice",
                "materiality": 0.1,
                "intervals": [
                    {
                        "offered": 102,
                        "forecast_volume": 100,
                        "aht": 303,
                        "forecast_aht": 300,
                        "required_agents": 20,
                        "scheduled_agents": 20,
                        "logged_in_agents": 20,
                    }
                ],
            }
        )
        _assert_clean_output(self, res)
        self.assertEqual(res["material"], [])

    def test_dv18_chat_no_sla_impact(self):
        res = driver_decomposition.decompose(
            {"channel": "Chat", "materiality": 0.1, "intervals": P4_INTERVALS}
        )
        _assert_clean_output(self, res)
        self.assertIsNone(res["sla_impact"])
        self.assertEqual(res["sla_impact_note"], "deferred per D18")

    def test_a1_cancel_example_flags_intraday_mismatch(self):
        # Challenger cancel example: offered=forecast (50,50), required (10,20),
        # scheduled=logged_in (20,10). Window total=0; interval totals=-ln(2), +ln(2).
        # Weighted MAD = 0.5*|-ln(2)| + 0.5*|+ln(2)| = ln(2).
        res = driver_decomposition.decompose(
            {
                "channel": "Voice",
                "materiality": 0.1,
                "intervals": [
                    {
                        "offered": 50,
                        "forecast_volume": 50,
                        "aht": 300,
                        "forecast_aht": 300,
                        "required_agents": 10,
                        "scheduled_agents": 20,
                        "logged_in_agents": 20,
                    },
                    {
                        "offered": 50,
                        "forecast_volume": 50,
                        "aht": 300,
                        "forecast_aht": 300,
                        "required_agents": 20,
                        "scheduled_agents": 10,
                        "logged_in_agents": 10,
                    },
                ],
            }
        )
        _assert_clean_output(self, res)
        self.assertAlmostEqual(res["utilisation"]["total"], 0.0, delta=1e-12)
        self.assertAlmostEqual(
            res["utilisation"]["timing_residual"], math.log(2.0), delta=1e-12
        )
        self.assertIn("intraday mismatch", res["material"])

    def test_a1_demand_timing_shift_flags_intraday_mismatch(self):
        # Challenger example: offered (90,10) vs forecast (50,50), flat staffing 100/100.
        # Demand landed in the wrong half hours -> flagged as intraday mismatch signal.
        expected = 0.9 * abs(math.log(90.0 / 50.0)) + 0.1 * abs(math.log(10.0 / 50.0))
        res = driver_decomposition.decompose(
            {
                "channel": "Voice",
                "materiality": 0.1,
                "intervals": [
                    {
                        "offered": 90,
                        "forecast_volume": 50,
                        "aht": 300,
                        "forecast_aht": 300,
                        "required_agents": 100,
                        "scheduled_agents": 100,
                        "logged_in_agents": 100,
                    },
                    {
                        "offered": 10,
                        "forecast_volume": 50,
                        "aht": 300,
                        "forecast_aht": 300,
                        "required_agents": 100,
                        "scheduled_agents": 100,
                        "logged_in_agents": 100,
                    },
                ],
            }
        )
        _assert_clean_output(self, res)
        self.assertAlmostEqual(res["utilisation"]["total"], 0.0, delta=1e-12)
        self.assertAlmostEqual(
            res["utilisation"]["timing_residual"], expected, delta=1e-12
        )
        self.assertIn("intraday mismatch", res["material"])

    def test_a1_uniform_window_zero_residual(self):
        iv = {
            "offered": 120,
            "forecast_volume": 100,
            "aht": 300,
            "forecast_aht": 300,
            "required_agents": 20,
            "scheduled_agents": 20,
            "logged_in_agents": 20,
        }
        res = driver_decomposition.decompose(
            {"channel": "Voice", "materiality": 0.1, "intervals": [iv, dict(iv)]}
        )
        _assert_clean_output(self, res)
        self.assertAlmostEqual(res["utilisation"]["timing_residual"], 0.0, delta=1e-12)
        self.assertNotIn("intraday mismatch", res["material"])

    def test_dv19_intraday_mismatch_exact_residual(self):
        # Totals on plan: offered 200 vs forecast 200, logged_in 20 vs required 20.
        # Interval 1: w1 = 0.75, total1 = ln(150/100) + ln(10/5) = ln(3)
        # Interval 2: w2 = 0.25, total2 = ln(50/100) + ln(10/15) = -ln(3)
        # window_total = 0.0 -> MAD timing_residual = 0.75*|ln(3)| + 0.25*|-ln(3)| = ln(3)
        expected_residual = math.log(3.0)
        res = driver_decomposition.decompose(
            {
                "channel": "Voice",
                "materiality": 0.1,
                "intervals": [
                    {
                        "offered": 150,
                        "forecast_volume": 100,
                        "aht": 300,
                        "forecast_aht": 300,
                        "required_agents": 10,
                        "scheduled_agents": 10,
                        "logged_in_agents": 5,
                    },
                    {
                        "offered": 50,
                        "forecast_volume": 100,
                        "aht": 300,
                        "forecast_aht": 300,
                        "required_agents": 10,
                        "scheduled_agents": 10,
                        "logged_in_agents": 15,
                    },
                ],
            }
        )
        _assert_clean_output(self, res)
        self.assertAlmostEqual(res["utilisation"]["total"], 0.0, delta=1e-12)
        self.assertAlmostEqual(
            res["utilisation"]["timing_residual"], expected_residual, delta=1e-12
        )
        self.assertIn("intraday mismatch", res["material"])

    def test_f1_overflow_unsupported_and_bad_inputs(self):
        for ch in ("Email", "Complaint"):
            with self.assertRaises(driver_decomposition.UnsupportedModelError):
                driver_decomposition.decompose(
                    {"channel": ch, "materiality": 0.1, "intervals": P2_INTERVALS}
                )

        # F1 overflow probe: offered/forecast_volume=1e308, aht/forecast_aht=2
        with self.assertRaises(driver_decomposition.PluginInputError):
            driver_decomposition.decompose(
                {
                    "channel": "Voice",
                    "materiality": 0.1,
                    "intervals": [
                        {
                            "offered": 1e308,
                            "forecast_volume": 1e308,
                            "aht": 2,
                            "forecast_aht": 2,
                            "required_agents": 10,
                            "scheduled_agents": 10,
                            "logged_in_agents": 10,
                        }
                    ],
                }
            )

        bad_vals = (0, -5, float("nan"), float("inf"), float("-inf"), True, False)
        for bad_val in bad_vals:
            with self.assertRaises(driver_decomposition.PluginInputError):
                driver_decomposition.decompose(
                    {
                        "channel": "Voice",
                        "materiality": 0.1,
                        "intervals": [{**P2_INTERVALS[0], "offered": bad_val}],
                    }
                )
            with self.assertRaises(driver_decomposition.PluginInputError):
                driver_decomposition.decompose(
                    {
                        "channel": "Voice",
                        "materiality": bad_val,
                        "intervals": P2_INTERVALS,
                    }
                )

        for bad in (
            "not-a-dict",
            {"channel": "Voice", "materiality": 0.1, "intervals": []},
            {"channel": "Voice", "materiality": 0.1, "intervals": [{"offered": 10}]},
        ):
            with self.assertRaises(driver_decomposition.PluginInputError):
                driver_decomposition.decompose(bad)


class TestBacklogFlowPlugin(unittest.TestCase):
    def test_p5_email_backlog_exact_weekday_effects(self):
        self.assertEqual(sum(d["received"] for d in P5_DAYS), 7471)
        self.assertEqual(sum(d["handled"] for d in P5_DAYS), 4841)
        res = backlog_flow.analyse(P5_DAYS, P5_BASELINE_DAYS)
        _assert_clean_output(self, res)
        self.assertTrue(res["identity_ok"])
        self.assertIsNone(res["warning"])
        self.assertAlmostEqual(res["demand_effect"], 1422.0, delta=1e-9)
        self.assertAlmostEqual(res["capacity_effect"], 1175.5, delta=1e-9)
        self.assertEqual(res["claim_level"], "L2")
        self.assertEqual(len(res["net_flow_by_day"]), len(P5_DAYS))

    def test_dv14_broken_identity(self):
        broken = [dict(P5_DAYS[0], closing_backlog=P5_DAYS[0]["closing_backlog"] + 5)]
        res = backlog_flow.analyse(broken, P5_BASELINE_DAYS)
        _assert_clean_output(self, res)
        self.assertFalse(res["identity_ok"])
        self.assertIsNotNone(res["warning"])
        self.assertIsNone(res["demand_effect"])
        self.assertIsNone(res["capacity_effect"])
        self.assertEqual(res["claim_level"], "L1")

    def test_a2_continuity_middle_row_removed_and_reversed(self):
        missing_middle = P5_DAYS[:3] + P5_DAYS[4:]
        res_gap = backlog_flow.analyse(missing_middle, P5_BASELINE_DAYS)
        _assert_clean_output(self, res_gap)
        self.assertFalse(res_gap["identity_ok"])
        self.assertIsNotNone(res_gap["warning"])
        self.assertIsNone(res_gap["demand_effect"])
        self.assertIsNone(res_gap["capacity_effect"])
        self.assertEqual(res_gap["claim_level"], "L1")

        reversed_days = list(reversed(P5_DAYS))
        res_rev = backlog_flow.analyse(reversed_days, P5_BASELINE_DAYS)
        _assert_clean_output(self, res_rev)
        self.assertFalse(res_rev["identity_ok"])
        self.assertIsNotNone(res_rev["warning"])
        self.assertIsNone(res_rev["demand_effect"])
        self.assertIsNone(res_rev["capacity_effect"])
        self.assertEqual(res_rev["claim_level"], "L1")

    def test_a2_identity_and_continuity_run_before_missing_weekday(self):
        # Baseline only has weekday 0, window has broken continuity + weekday 3.
        # Must return identity_ok=False / L1 / warning, NOT raise PluginInputError.
        base_only_mon = [
            {
                "channel": "Email",
                "weekday": 0,
                "opening_backlog": 100,
                "received": 50,
                "handled": 50,
                "closing_backlog": 100,
            }
        ]
        broken_chain = [P5_DAYS[0], P5_DAYS[2]]  # weekday 3 and 5, gap in closing->opening
        res = backlog_flow.analyse(broken_chain, base_only_mon)
        _assert_clean_output(self, res)
        self.assertFalse(res["identity_ok"])
        self.assertEqual(res["claim_level"], "L1")
        self.assertIsNotNone(res["warning"])
        self.assertIsNone(res["demand_effect"])
        self.assertIsNone(res["capacity_effect"])

    def test_a3_weekday_matched_mon_to_mon_zero_effect(self):
        # Challenger example: 8-day Mon-Mon window (Mon=100, Tue-Sun=10),
        # 4 identical contiguous baseline weeks (28 days) -> demand_effect == 0.
        def make_day(wd, opening):
            rec = 100 if wd == 0 else 10
            han = rec
            return {
                "channel": "Email",
                "weekday": wd,
                "opening_backlog": opening,
                "received": rec,
                "handled": han,
                "closing_backlog": opening + rec - han,
            }

        window_wds = [0, 1, 2, 3, 4, 5, 6, 0]
        window_days = [make_day(wd, 50) for wd in window_wds]
        baseline_days = [make_day(i % 7, 50) for i in range(28)]

        res = backlog_flow.analyse(window_days, baseline_days)
        _assert_clean_output(self, res)
        self.assertTrue(res["identity_ok"])
        self.assertAlmostEqual(res["demand_effect"], 0.0, delta=1e-9)
        self.assertAlmostEqual(res["capacity_effect"], 0.0, delta=1e-9)
        self.assertEqual(res["claim_level"], "L2")

    def test_a3_missing_weekday_and_invalid_weekday_errors(self):
        # Valid contiguous days with weekday 3, valid contiguous baseline without weekday 3
        day_thu = [
            {
                "channel": "Email",
                "weekday": 3,
                "opening_backlog": 100,
                "received": 50,
                "handled": 50,
                "closing_backlog": 100,
            }
        ]
        base_mon_tue = [
            {
                "channel": "Email",
                "weekday": 0,
                "opening_backlog": 100,
                "received": 50,
                "handled": 50,
                "closing_backlog": 100,
            },
            {
                "channel": "Email",
                "weekday": 1,
                "opening_backlog": 100,
                "received": 50,
                "handled": 50,
                "closing_backlog": 100,
            },
        ]
        with self.assertRaises(backlog_flow.PluginInputError):
            backlog_flow.analyse(day_thu, base_mon_tue)

        missing_wd = [{k: v for k, v in P5_DAYS[0].items() if k != "weekday"}]
        with self.assertRaises(backlog_flow.PluginInputError):
            backlog_flow.analyse(missing_wd, P5_BASELINE_DAYS)

        for bad_wd in (True, False, -1, 7, 1.5, "0", None):
            bad_row = [dict(P5_DAYS[0], weekday=bad_wd)]
            with self.assertRaises(backlog_flow.PluginInputError):
                backlog_flow.analyse(bad_row, P5_BASELINE_DAYS)

    def test_f1_overflow_unsupported_and_bad_inputs(self):
        # F1 overflow probe: huge contiguous rows summing to inf -> PluginInputError (no NaN)
        huge_pair = [
            {
                "channel": "Email",
                "weekday": 0,
                "opening_backlog": 0,
                "received": 1e308,
                "handled": 1e308,
                "closing_backlog": 0,
            },
            {
                "channel": "Email",
                "weekday": 0,
                "opening_backlog": 0,
                "received": 1e308,
                "handled": 1e308,
                "closing_backlog": 0,
            },
        ]
        with self.assertRaises(backlog_flow.PluginInputError):
            backlog_flow.analyse(huge_pair, huge_pair)

        overflow_identity_row = {
            "channel": "Email",
            "weekday": 0,
            "opening_backlog": 1e308,
            "received": 1e308,
            "handled": 0,
            "closing_backlog": 1e308,
        }
        with self.assertRaises(backlog_flow.PluginInputError):
            backlog_flow.analyse([overflow_identity_row], [P5_BASELINE_DAYS[0]])

        for ch in ("Voice", "Chat", "WhatsApp"):
            row = {
                "channel": ch,
                "weekday": 0,
                "opening_backlog": 10,
                "received": 5,
                "handled": 4,
                "closing_backlog": 11,
            }
            with self.assertRaises(backlog_flow.UnsupportedModelError):
                backlog_flow.analyse([row], [row])

        mixed = [dict(P5_DAYS[0], channel="Complaint")]
        with self.assertRaises(backlog_flow.PluginInputError):
            backlog_flow.analyse(mixed, P5_BASELINE_DAYS)

        missing_ch = [{k: v for k, v in P5_DAYS[0].items() if k != "channel"}]
        with self.assertRaises(backlog_flow.PluginInputError):
            backlog_flow.analyse(missing_ch, P5_BASELINE_DAYS)

        with self.assertRaises(backlog_flow.PluginInputError):
            backlog_flow.analyse([], P5_BASELINE_DAYS)

        for bad_val in (-1, float("nan"), float("inf"), float("-inf"), True, False):
            bad_day = [dict(P5_DAYS[0], received=bad_val)]
            with self.assertRaises(backlog_flow.PluginInputError):
                backlog_flow.analyse(bad_day, P5_BASELINE_DAYS)
            with self.assertRaises(backlog_flow.PluginInputError):
                backlog_flow.analyse(P5_DAYS, bad_day)


class TestPluginSecurityAndManifest(unittest.TestCase):
    def test_no_unlisted_py_files_manifest_integrity_and_channel_behaviour(self):
        plugins = _parse_manifest_plugins(MANIFEST_PATH)
        self.assertEqual(len(plugins), 3)
        listed_files = {p["entry"].split(":", 1)[0].split("/")[-1] for p in plugins}
        actual_py = {p.name for p in PLUGINS_DIR.glob("*.py")}
        self.assertEqual(actual_py, listed_files)

        expected_channels = {
            "wfm.erlang_c": ["Voice"],
            "wfm.driver_decomposition": ["Voice", "Chat", "WhatsApp"],
            "wfm.backlog_flow": ["Email", "Complaint"],
        }

        for entry in plugins:
            pid = entry["id"]
            self.assertEqual(entry["status"], "implemented")
            self.assertEqual(entry["supports_channels"], expected_channels[pid])

            rel_path, fn_name = entry["entry"].split(":", 1)
            plugin_path = PACK_ROOT / rel_path
            self.assertTrue(plugin_path.is_file(), msg=str(plugin_path))

            digest = hashlib.sha256(plugin_path.read_bytes()).hexdigest()
            self.assertEqual(digest, entry["sha256"], msg=pid)

            mod = importlib.import_module(plugin_path.stem)
            self.assertTrue(callable(getattr(mod, fn_name)))

            # Verify runtime supports_channels behaviour matches manifest
            supported = set(entry["supports_channels"])
            for ch in ALL_CHANNELS:
                if pid == "wfm.erlang_c":
                    if ch in supported:
                        out = erlang_c.required_agents(100, 300, 20, 0.80, 1800, ch)
                        _assert_clean_output(self, out)
                    else:
                        with self.assertRaises(erlang_c.UnsupportedModelError):
                            erlang_c.required_agents(100, 300, 20, 0.80, 1800, ch)
                elif pid == "wfm.driver_decomposition":
                    if ch in supported:
                        out = driver_decomposition.decompose(
                            {"channel": ch, "materiality": 0.1, "intervals": P2_INTERVALS}
                        )
                        _assert_clean_output(self, out)
                    else:
                        with self.assertRaises(driver_decomposition.UnsupportedModelError):
                            driver_decomposition.decompose(
                                {"channel": ch, "materiality": 0.1, "intervals": P2_INTERVALS}
                            )
                elif pid == "wfm.backlog_flow":
                    row = {
                        "channel": ch,
                        "weekday": 0,
                        "opening_backlog": 10,
                        "received": 5,
                        "handled": 4,
                        "closing_backlog": 11,
                    }
                    if ch in supported:
                        out = backlog_flow.analyse([row], [row])
                        _assert_clean_output(self, out)
                    else:
                        with self.assertRaises(backlog_flow.UnsupportedModelError):
                            backlog_flow.analyse([row], [row])

            # AST static import and forbidden builtin call check (PS-02)
            tree = ast.parse(plugin_path.read_text(encoding="utf-8"))
            allowed_deps = set(entry["dependencies"])
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imported.add(alias.name.split(".")[0])
                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        imported.add(node.module.split(".")[0])
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, FORBIDDEN_CALLS, msg=pid)
            self.assertTrue(imported <= allowed_deps, msg=f"{pid}: {imported}")
            self.assertFalse(imported & FORBIDDEN_MODULES, msg=f"{pid}: {imported}")
