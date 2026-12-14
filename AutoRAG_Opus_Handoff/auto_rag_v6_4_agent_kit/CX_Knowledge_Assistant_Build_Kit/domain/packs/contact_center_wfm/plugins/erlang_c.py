"""Erlang C staffing and evaluation plugin for Contact Center WFM (Voice only)."""
import math

MAX_TRAFFIC_ERLANGS = 100_000.0
MAX_AGENTS = 1_000_000


class PluginInputError(ValueError):
    """Raised when plugin inputs fail validation."""


class UnsupportedModelError(ValueError):
    """Raised when Erlang C is requested for an unsupported channel."""


def _ensure_finite(value, name):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise PluginInputError(f"Computed {name} is non-finite (overflow or NaN).")
    return float(value)


def _ensure_positive_finite(value, name):
    val = _ensure_finite(value, name)
    if val <= 0.0:
        raise PluginInputError(
            f"Computed {name} underflowed to zero; inputs are outside supported numerical range."
        )
    return val


def _validate_number(value, name, *, allow_zero=True):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PluginInputError(f"{name} must be a finite number.")
    try:
        num = float(value)
    except OverflowError as exc:
        raise PluginInputError(f"{name} overflowed float range.") from exc
    if not math.isfinite(num):
        raise PluginInputError(f"{name} must be finite (not NaN or infinity).")
    if num < 0.0 or (not allow_zero and num == 0.0):
        op = ">=" if allow_zero else ">"
        raise PluginInputError(f"{name} must be {op} 0.")
    return num


def _validate_channel(channel):
    if not isinstance(channel, str) or not channel.strip():
        raise PluginInputError("channel must be a non-empty string.")
    if channel != "Voice":
        raise UnsupportedModelError(
            f"Staffing requirement for {channel} is not calculated with Erlang C; "
            "use the WFM plan or empirical model instead."
        )


def _validate_common(volume, aht_sec, threshold_sec, interval_sec, channel, volume_interval_sec):
    _validate_channel(channel)
    vol = _validate_number(volume, "volume", allow_zero=True)
    thr = _validate_number(threshold_sec, "threshold_sec", allow_zero=True)
    iv = _validate_number(interval_sec, "interval_sec", allow_zero=False)
    if volume_interval_sec is not None:
        viv = _validate_number(volume_interval_sec, "volume_interval_sec", allow_zero=False)
        if viv != iv:
            raise PluginInputError(
                "volume_interval_sec must equal interval_sec; do not mix interval lengths."
            )
    aht = _validate_number(aht_sec, "aht_sec", allow_zero=(vol == 0.0))
    return vol, aht, thr, iv


def _compute_traffic(vol, aht, iv):
    try:
        workload = vol * aht
        _ensure_positive_finite(workload, "workload (volume * aht_sec)")
        traffic = workload / iv
    except OverflowError as exc:
        raise PluginInputError("Computed traffic overflowed; inputs are too large.") from exc
    traffic = _ensure_positive_finite(traffic, "traffic_erlangs")
    if traffic > MAX_TRAFFIC_ERLANGS:
        raise PluginInputError(
            f"Workload too large for this model (traffic {traffic:.2f} Erlangs exceeds "
            f"maximum {int(MAX_TRAFFIC_ERLANGS)} Erlangs)."
        )
    return traffic


def _step_erlang_b_inv(inv, step, traffic):
    try:
        term = inv * step / traffic
        next_inv = 1.0 + term
    except (OverflowError, ZeroDivisionError) as exc:
        raise PluginInputError(
            "Erlang B reciprocal overflowed; inputs are outside supported numerical range."
        ) from exc
    return _ensure_positive_finite(next_inv, "Erlang B reciprocal")


def _erlang_b_from_inv(inv):
    _ensure_positive_finite(inv, "Erlang B reciprocal")
    return _ensure_positive_finite(1.0 / inv, "Erlang B probability")


def _erlang_c_from_b(traffic, agents, b):
    try:
        denom = _ensure_positive_finite((agents - traffic) + traffic * b, "Erlang C denominator")
        p_wait = (agents * b) / denom
    except (OverflowError, ZeroDivisionError) as exc:
        raise PluginInputError("Numerical overflow while computing Erlang C P(wait).") from exc
    return _ensure_positive_finite(p_wait, "p_wait")


def _compute_sl_asa(traffic, agents, aht, thr, p_wait):
    try:
        exponent = _ensure_finite(-(agents - traffic) * thr / aht, "SL exponent")
        decay = _ensure_finite(math.exp(exponent), "SL decay factor")
        sl = _ensure_finite(1.0 - p_wait * decay, "service_level")
        asa = _ensure_positive_finite(p_wait * aht / (agents - traffic), "asa_sec")
        occ = _ensure_positive_finite(traffic / agents, "occupancy")
    except (OverflowError, ZeroDivisionError, ValueError) as exc:
        raise PluginInputError("Numerical overflow while computing Erlang C metrics.") from exc
    return sl, asa, occ


def required_agents(
    volume,
    aht_sec,
    threshold_sec,
    target_sl,
    interval_sec,
    channel,
    *,
    volume_interval_sec=None,
):
    """Return minimum whole agents needed to meet target_sl under Erlang C (no abandon)."""
    vol, aht, thr, iv = _validate_common(
        volume, aht_sec, threshold_sec, interval_sec, channel, volume_interval_sec
    )
    tgt = _validate_number(target_sl, "target_sl", allow_zero=False)
    if tgt >= 1.0:
        raise PluginInputError("target_sl must be strictly less than 1.0 (100% is unreachable).")

    if vol == 0.0:
        return {
            "agents": 0,
            "traffic_erlangs": 0.0,
            "service_level": 1.0,
            "asa_sec": 0.0,
            "p_wait": 0.0,
            "occupancy": 0.0,
            "model": "erlang_c_no_abandon",
        }

    traffic = _compute_traffic(vol, aht, iv)
    n0 = int(math.floor(traffic)) + 1
    inv = 1.0
    for j in range(1, n0):
        inv = _step_erlang_b_inv(inv, j, traffic)

    max_steps = 10_000
    n = n0
    for _ in range(max_steps):
        if n > MAX_AGENTS:
            raise PluginInputError(
                f"Required agents exceeded maximum supported limit ({MAX_AGENTS})."
            )
        inv = _step_erlang_b_inv(inv, n, traffic)
        b = _erlang_b_from_inv(inv)
        p_wait = _erlang_c_from_b(traffic, n, b)
        sl, asa, occ = _compute_sl_asa(traffic, n, aht, thr, p_wait)
        if sl >= tgt:
            return {
                "agents": n,
                "traffic_erlangs": traffic,
                "service_level": sl,
                "asa_sec": asa,
                "p_wait": p_wait,
                "occupancy": occ,
                "model": "erlang_c_no_abandon",
            }
        n += 1

    raise PluginInputError("Agent search exceeded iteration bound for the given target_sl.")


def evaluate(
    volume,
    aht_sec,
    threshold_sec,
    agents,
    interval_sec,
    channel,
    *,
    volume_interval_sec=None,
):
    """Evaluate Erlang C metrics for a given whole number of agents."""
    vol, aht, thr, iv = _validate_common(
        volume, aht_sec, threshold_sec, interval_sec, channel, volume_interval_sec
    )
    if isinstance(agents, bool) or not isinstance(agents, int) or agents < 0:
        raise PluginInputError("agents must be a non-boolean integer >= 0.")
    if agents > MAX_AGENTS:
        raise PluginInputError(
            f"agents ({agents}) exceeds maximum supported limit ({MAX_AGENTS})."
        )

    if vol == 0.0:
        return {
            "status": "ok",
            "agents": agents,
            "traffic_erlangs": 0.0,
            "service_level": 1.0,
            "asa_sec": 0.0,
            "p_wait": 0.0,
            "occupancy": 0.0,
            "model": "erlang_c_no_abandon",
        }

    traffic = _compute_traffic(vol, aht, iv)
    if agents <= traffic:
        return {
            "status": "unstable",
            "agents": agents,
            "traffic_erlangs": traffic,
            "service_level": None,
            "asa_sec": None,
            "p_wait": None,
            "occupancy": None,
            "model": "erlang_c_no_abandon",
        }

    inv = 1.0
    for j in range(1, agents + 1):
        inv = _step_erlang_b_inv(inv, j, traffic)
    b = _erlang_b_from_inv(inv)
    p_wait = _erlang_c_from_b(traffic, agents, b)
    sl, asa, occ = _compute_sl_asa(traffic, agents, aht, thr, p_wait)
    return {
        "status": "ok",
        "agents": agents,
        "traffic_erlangs": traffic,
        "service_level": sl,
        "asa_sec": asa,
        "p_wait": p_wait,
        "occupancy": occ,
        "model": "erlang_c_no_abandon",
    }
