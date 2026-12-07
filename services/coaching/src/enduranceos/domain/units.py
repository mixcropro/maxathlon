"""Unit conversions. Canonical internal units: metres, seconds, m/s, watts, kg, bpm.

Conversions happen only at boundaries. Rounding is applied only by ``format_*`` helpers.
"""

import math

KM = 1000.0
MILE = 1609.344
SECONDS_PER_HOUR = 3600.0


def _require_positive(value: float, name: str) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive finite number, got {value!r}")


def pace_s_per_km_to_mps(pace_s_per_km: float) -> float:
    _require_positive(pace_s_per_km, "pace")
    return KM / pace_s_per_km


def mps_to_pace_s_per_km(speed_mps: float) -> float:
    _require_positive(speed_mps, "speed")
    return KM / speed_mps


def pace_s_per_100m_to_mps(pace_s_per_100m: float) -> float:
    _require_positive(pace_s_per_100m, "pace")
    return 100.0 / pace_s_per_100m


def mps_to_pace_s_per_100m(speed_mps: float) -> float:
    _require_positive(speed_mps, "speed")
    return 100.0 / speed_mps


def kmh_to_mps(kmh: float) -> float:
    return kmh * KM / SECONDS_PER_HOUR


def mps_to_kmh(mps: float) -> float:
    return mps * SECONDS_PER_HOUR / KM


def parse_duration(text: str) -> float:
    """Parse ``h:mm:ss``, ``mm:ss`` or plain seconds into seconds."""
    parts = text.strip().split(":")
    if not 1 <= len(parts) <= 3 or any(p.strip() == "" for p in parts):
        raise ValueError(f"unrecognised duration {text!r}")
    try:
        nums = [float(p) for p in parts]
    except ValueError as exc:
        raise ValueError(f"unrecognised duration {text!r}") from exc
    if any(n < 0 for n in nums) or any(n >= 60 for n in nums[1:]):
        raise ValueError(f"unrecognised duration {text!r}")
    seconds = 0.0
    for n in nums:
        seconds = seconds * 60 + n
    return seconds


def format_duration(seconds: float) -> str:
    """Format seconds as ``h:mm:ss`` or ``m:ss`` (rounded to whole seconds)."""
    total = round(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_pace_per_km(speed_mps: float) -> str:
    return f"{format_duration(mps_to_pace_s_per_km(speed_mps))}/km"


def format_pace_per_100m(speed_mps: float) -> str:
    return f"{format_duration(mps_to_pace_s_per_100m(speed_mps))}/100m"
