"""Backlog flow diagnostic plugin for Contact Center WFM (Email and Complaint)."""
import math
import statistics

_SUPPORTED_CHANNELS = ("Email", "Complaint")
_ROW_FIELDS = ("opening_backlog", "received", "handled", "closing_backlog")
_IDENTITY_TOL = 1e-6
_CONTINUITY_REL_TOL = 1e-9


class PluginInputError(ValueError):
    """Raised when plugin inputs fail validation."""


class UnsupportedModelError(ValueError):
    """Raised when backlog flow is requested for an unsupported channel."""


def _validate_non_negative(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PluginInputError(f"{name} must be a finite number >= 0.")
    try:
        num = float(value)
    except OverflowError as exc:
        raise PluginInputError(f"{name} overflowed float range.") from exc
    if not math.isfinite(num) or num < 0.0:
        raise PluginInputError(f"{name} must be a finite number >= 0.")
    return num


def _validate_weekday(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > 6:
        raise PluginInputError(f"{name} must be a non-boolean integer in 0..6 (Monday=0).")
    return value


def _ensure_finite(value, name):
    if not math.isfinite(value):
        raise PluginInputError(f"Computed {name} is non-finite (overflow or NaN).")
    return value


def _parse_rows(rows, label):
    if not isinstance(rows, list) or not rows:
        raise PluginInputError(f"{label} must be a non-empty list.")
    parsed = []
    channels = set()
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            raise PluginInputError(f"{label}[{idx}] must be a dictionary.")
        ch = row.get("channel")
        if not isinstance(ch, str) or not ch.strip():
            raise PluginInputError(f"{label}[{idx}].channel must be a non-empty string.")
        channels.add(ch)
        if "weekday" not in row:
            raise PluginInputError(f"{label}[{idx}] missing required field 'weekday'.")
        wd = _validate_weekday(row["weekday"], f"{label}[{idx}].weekday")
        item = {"channel": ch, "weekday": wd}
        for field in _ROW_FIELDS:
            if field not in row:
                raise PluginInputError(f"{label}[{idx}] missing required field '{field}'.")
            item[field] = _validate_non_negative(row[field], f"{label}[{idx}].{field}")
        parsed.append(item)
    return parsed, channels


def _check_row_identity(row, label, idx):
    net = _ensure_finite(row["received"] - row["handled"], f"{label}[{idx}] net_flow")
    expected = _ensure_finite(
        row["opening_backlog"] + net, f"{label}[{idx}] expected_closing_backlog"
    )
    diff = _ensure_finite(row["closing_backlog"] - expected, f"{label}[{idx}] identity_diff")
    return net, abs(diff) <= _IDENTITY_TOL


def _check_chain_continuity(rows):
    for idx in range(len(rows) - 1):
        closing = rows[idx]["closing_backlog"]
        next_opening = rows[idx + 1]["opening_backlog"]
        if not math.isclose(
            closing, next_opening, rel_tol=_CONTINUITY_REL_TOL, abs_tol=_CONTINUITY_REL_TOL
        ):
            return False
    return True


def analyse(days, baseline_days):
    """Compare window backlog flow against weekday-matched baseline and check identity/continuity."""
    parsed_days, day_channels = _parse_rows(days, "days")
    parsed_base, base_channels = _parse_rows(baseline_days, "baseline_days")

    all_channels = day_channels | base_channels
    if len(all_channels) != 1:
        raise PluginInputError(
            "All rows in days and baseline_days must share a single channel."
        )
    channel = next(iter(all_channels))
    if channel not in _SUPPORTED_CHANNELS:
        raise UnsupportedModelError(
            f"Backlog flow supports {_SUPPORTED_CHANNELS}; "
            f"'{channel}' is not supported (use driver decomposition for real-time channels)."
        )

    try:
        net_flow_by_day = []
        days_row_ok = True
        for idx, row in enumerate(parsed_days):
            net, ok = _check_row_identity(row, "days", idx)
            net_flow_by_day.append(net)
            days_row_ok = days_row_ok and ok

        base_row_ok = True
        for idx, row in enumerate(parsed_base):
            _, ok = _check_row_identity(row, "baseline_days", idx)
            base_row_ok = base_row_ok and ok

        days_chain_ok = _check_chain_continuity(parsed_days)
        base_chain_ok = _check_chain_continuity(parsed_base)
        identity_ok = days_row_ok and base_row_ok and days_chain_ok and base_chain_ok

        if not identity_ok:
            return {
                "demand_effect": None,
                "capacity_effect": None,
                "net_flow_by_day": net_flow_by_day,
                "identity_ok": False,
                "claim_level": "L1",
                "warning": (
                    "Data-quality warning: backlog identity "
                    "(closing_backlog = opening_backlog + received - handled) or "
                    "day-to-day continuity (closing_backlog[i] = opening_backlog[i+1]) failed; "
                    "no driver named."
                ),
            }

        base_by_wd = {}
        for row in parsed_base:
            base_by_wd.setdefault(row["weekday"], []).append(row)

        base_mean_received = {}
        base_mean_handled = {}
        for wd, wd_rows in base_by_wd.items():
            base_mean_received[wd] = _ensure_finite(
                statistics.fmean(r["received"] for r in wd_rows),
                f"mean(baseline.received weekday={wd})",
            )
            base_mean_handled[wd] = _ensure_finite(
                statistics.fmean(r["handled"] for r in wd_rows),
                f"mean(baseline.handled weekday={wd})",
            )

        expected_received = 0.0
        expected_handled = 0.0
        for row in parsed_days:
            wd = row["weekday"]
            if wd not in base_by_wd:
                raise PluginInputError(
                    f"baseline_days has no rows for weekday {wd} (Monday=0); "
                    "cannot compute weekday-matched baseline."
                )
            expected_received = _ensure_finite(
                expected_received + base_mean_received[wd], "expected_received"
            )
            expected_handled = _ensure_finite(
                expected_handled + base_mean_handled[wd], "expected_handled"
            )

        sum_received = _ensure_finite(
            sum(r["received"] for r in parsed_days), "sum(days.received)"
        )
        sum_handled = _ensure_finite(
            sum(r["handled"] for r in parsed_days), "sum(days.handled)"
        )
        demand_effect = _ensure_finite(sum_received - expected_received, "demand_effect")
        capacity_effect = _ensure_finite(expected_handled - sum_handled, "capacity_effect")
    except (OverflowError, ValueError) as exc:
        if isinstance(exc, PluginInputError):
            raise
        raise PluginInputError("Numerical overflow during backlog flow analysis.") from exc

    return {
        "demand_effect": demand_effect,
        "capacity_effect": capacity_effect,
        "net_flow_by_day": net_flow_by_day,
        "identity_ok": True,
        "claim_level": "L2",
        "warning": None,
    }
