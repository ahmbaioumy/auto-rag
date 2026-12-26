"""Model-free utilisation driver decomposition plugin for Contact Center WFM."""
import math

_SUPPORTED_CHANNELS = ("Voice", "Chat", "WhatsApp")
_INTERVAL_FIELDS = (
    "offered",
    "forecast_volume",
    "aht",
    "forecast_aht",
    "required_agents",
    "scheduled_agents",
    "logged_in_agents",
)


class PluginInputError(ValueError):
    """Raised when plugin inputs fail validation."""


class UnsupportedModelError(ValueError):
    """Raised when decomposition is requested for an unsupported channel."""


def _validate_positive(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PluginInputError(f"{name} must be a finite number > 0.")
    try:
        num = float(value)
    except OverflowError as exc:
        raise PluginInputError(f"{name} overflowed float range.") from exc
    if not math.isfinite(num) or num <= 0.0:
        raise PluginInputError(f"{name} must be a finite number > 0.")
    return num


def _ensure_finite(value, name):
    if not math.isfinite(value):
        raise PluginInputError(f"Computed {name} is non-finite (overflow or NaN).")
    return value


def _ensure_positive_finite(value, name):
    if not math.isfinite(value) or value <= 0.0:
        raise PluginInputError(f"Computed {name} is non-finite or non-positive (overflow/underflow).")
    return value


def _safe_log_ratio(numerator, denominator, name):
    _ensure_positive_finite(numerator, f"{name} numerator")
    _ensure_positive_finite(denominator, f"{name} denominator")
    try:
        ratio = numerator / denominator
    except (OverflowError, ZeroDivisionError) as exc:
        raise PluginInputError(f"Computed {name} ratio overflowed.") from exc
    _ensure_positive_finite(ratio, f"{name} ratio")
    try:
        result = math.log(ratio)
    except ValueError as exc:
        raise PluginInputError(f"Computed {name} log failed.") from exc
    return _ensure_finite(result, name)


def decompose(window):
    """Decompose actual vs forecast utilisation into volume, AHT, planning, and attendance gaps."""
    if not isinstance(window, dict):
        raise PluginInputError("window must be a dictionary.")

    channel = window.get("channel")
    if not isinstance(channel, str) or not channel.strip():
        raise PluginInputError("window.channel must be a non-empty string.")
    if channel not in _SUPPORTED_CHANNELS:
        raise UnsupportedModelError(
            f"Utilisation decomposition supports {_SUPPORTED_CHANNELS}; "
            f"'{channel}' is not supported (use backlog flow for Email or Complaint)."
        )

    if "materiality" not in window:
        raise PluginInputError("window.materiality is required.")
    materiality = _validate_positive(window["materiality"], "window.materiality")

    intervals = window.get("intervals")
    if not isinstance(intervals, list) or not intervals:
        raise PluginInputError("window.intervals must be a non-empty list.")

    parsed = []
    for idx, iv in enumerate(intervals):
        if not isinstance(iv, dict):
            raise PluginInputError(f"intervals[{idx}] must be a dictionary.")
        row = {}
        for field in _INTERVAL_FIELDS:
            if field not in iv:
                raise PluginInputError(f"intervals[{idx}] missing required field '{field}'.")
            row[field] = _validate_positive(iv[field], f"intervals[{idx}].{field}")
        parsed.append(row)

    try:
        sum_va = _ensure_positive_finite(sum(r["offered"] for r in parsed), "sum(offered)")
        sum_vf = _ensure_positive_finite(
            sum(r["forecast_volume"] for r in parsed), "sum(forecast_volume)"
        )
        iv_workloads = []
        workload_actual = 0.0
        workload_forecast = 0.0
        for idx, r in enumerate(parsed):
            wa = _ensure_positive_finite(
                r["offered"] * r["aht"], f"intervals[{idx}] actual workload"
            )
            wf = _ensure_positive_finite(
                r["forecast_volume"] * r["forecast_aht"], f"intervals[{idx}] forecast workload"
            )
            iv_workloads.append(wa)
            workload_actual = _ensure_positive_finite(
                workload_actual + wa, "window actual workload"
            )
            workload_forecast = _ensure_positive_finite(
                workload_forecast + wf, "window forecast workload"
            )

        h_a = _ensure_positive_finite(workload_actual / sum_va, "volume-weighted actual AHT")
        h_f = _ensure_positive_finite(workload_forecast / sum_vf, "volume-weighted forecast AHT")
        sum_r = _ensure_positive_finite(
            sum(r["required_agents"] for r in parsed), "sum(required_agents)"
        )
        sum_s = _ensure_positive_finite(
            sum(r["scheduled_agents"] for r in parsed), "sum(scheduled_agents)"
        )
        sum_l = _ensure_positive_finite(
            sum(r["logged_in_agents"] for r in parsed), "sum(logged_in_agents)"
        )

        vol = _safe_log_ratio(sum_va, sum_vf, "volume")
        aht = _safe_log_ratio(h_a, h_f, "aht")
        planning_gap = _safe_log_ratio(sum_r, sum_s, "planning_gap")
        attendance_gap = _safe_log_ratio(sum_s, sum_l, "attendance_gap")
        total = _ensure_finite(vol + aht + planning_gap + attendance_gap, "total")

        per_interval = []
        timing_residual = 0.0
        for idx, (r, wa) in enumerate(zip(parsed, iv_workloads)):
            iv_vol = _safe_log_ratio(r["offered"], r["forecast_volume"], f"intervals[{idx}].volume")
            iv_aht = _safe_log_ratio(r["aht"], r["forecast_aht"], f"intervals[{idx}].aht")
            iv_plan = _safe_log_ratio(
                r["required_agents"], r["scheduled_agents"], f"intervals[{idx}].planning_gap"
            )
            iv_att = _safe_log_ratio(
                r["scheduled_agents"], r["logged_in_agents"], f"intervals[{idx}].attendance_gap"
            )
            iv_tot = _ensure_finite(
                iv_vol + iv_aht + iv_plan + iv_att, f"intervals[{idx}].total"
            )
            per_interval.append(
                {
                    "volume": iv_vol,
                    "aht": iv_aht,
                    "planning_gap": iv_plan,
                    "attendance_gap": iv_att,
                    "total": iv_tot,
                }
            )
            share = _ensure_finite(wa / workload_actual, f"intervals[{idx}] workload share")
            deviation = _ensure_finite(abs(iv_tot - total), f"intervals[{idx}] timing deviation")
            timing_residual = _ensure_finite(
                timing_residual + share * deviation, "timing_residual"
            )
    except OverflowError as exc:
        raise PluginInputError("Numerical overflow during driver decomposition.") from exc

    terms = [
        ("volume", vol),
        ("aht", aht),
        ("planning_gap", planning_gap),
        ("attendance_gap", attendance_gap),
    ]
    material_terms = sorted(
        ((name, abs(val)) for name, val in terms if abs(val) >= materiality),
        key=lambda item: item[1],
        reverse=True,
    )
    material = [name for name, _ in material_terms]
    if timing_residual >= materiality:
        material.append("intraday mismatch")

    return {
        "utilisation": {
            "volume": vol,
            "aht": aht,
            "planning_gap": planning_gap,
            "attendance_gap": attendance_gap,
            "total": total,
            "timing_residual": timing_residual,
        },
        "per_interval": per_interval,
        "sla_impact": None,
        "sla_impact_note": "deferred per D18",
        "material": material,
        "claim_level": "L2",
    }
