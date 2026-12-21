"""Intervals.icu adapter (API-key personal mode). Fields verified against the published
OpenAPI spec (intervals.icu/api/v1/docs, v3.0.1) on 2026-12-07; see SPEC_CONFLICTS I1-I3.

- Fixed base URL (no user-supplied hosts: SSRF), explicit user agent (Cloudflare note).
- 429 -> ``RateLimited(retry_after)``; 401/403 -> ``ProviderAuthError``. Key never logged.
- Subjective wellness scales are imported raw and flagged ``scale_unverified`` (I3).
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import httpx

from enduranceos.domain.activity import ActivitySummary, Sport
from enduranceos.domain.baselines import Observation

BASE_URL = "https://intervals.icu"
USER_AGENT = "EnduranceOS/0.1 (+self-hosted coaching)"
MAPPING_VERSION = "intervals_icu_mapping_v1"

TYPE_MAP = {
    "Ride": Sport.BIKE,
    "VirtualRide": Sport.BIKE,
    "GravelRide": Sport.BIKE,
    "MountainBikeRide": Sport.BIKE,
    "TrackRide": Sport.BIKE,
    "Run": Sport.RUN,
    "VirtualRun": Sport.RUN,
    "TrailRun": Sport.RUN,
    "Swim": Sport.SWIM,
    "OpenWaterSwim": Sport.SWIM,
    "WeightTraining": Sport.STRENGTH,
    "Yoga": Sport.MOBILITY,
    "Pilates": Sport.MOBILITY,
}


class ProviderError(RuntimeError):
    pass


class ProviderAuthError(ProviderError):
    pass


class RateLimited(ProviderError):
    def __init__(self, retry_after_s: int | None) -> None:
        super().__init__(f"rate limited; retry after {retry_after_s}s")
        self.retry_after_s = retry_after_s


def _f(v: object) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


@dataclass(frozen=True, slots=True)
class MappedActivity:
    summary: ActivitySummary
    external_id: str
    upstream: str  # e.g. GARMIN_CONNECT, ZWIFT, UPLOAD (provenance of the provider's source)
    provider_load: float | None  # icu_training_load: provider-derived, not our metric


def map_activity(raw: Mapping[str, Any], tz_fallback: str = "UTC") -> MappedActivity | None:
    """Map one Intervals.icu activity summary. Returns None for unusable records."""
    ext_id = str(raw.get("id") or "")
    start_raw = raw.get("start_date")
    local_raw = raw.get("start_date_local")
    moving = _f(raw.get("moving_time")) or _f(raw.get("elapsed_time"))
    if not ext_id or not start_raw or moving is None:
        return None
    start = datetime.fromisoformat(str(start_raw).replace("Z", "+00:00"))
    start = start if start.tzinfo else start.replace(tzinfo=UTC)
    local_day = datetime.fromisoformat(str(local_raw)).date() if local_raw else start.date()
    rpe = _f(raw.get("icu_rpe"))
    sport = TYPE_MAP.get(str(raw.get("type")), Sport.OTHER)
    summary = ActivitySummary(
        id=f"intervals:{ext_id}",
        sport=sport,
        start_utc=start.astimezone(UTC),
        local_date=local_day,
        duration_s=moving,
        distance_m=_f(raw.get("distance")),
        avg_power_w=_f(raw.get("icu_average_watts")),
        normalized_power_w=_f(raw.get("icu_weighted_avg_watts")),
        avg_hr_bpm=_f(raw.get("average_heartrate")),
        avg_speed_mps=_f(raw.get("average_speed")),
        elevation_gain_m=_f(raw.get("total_elevation_gain")),
        rpe=rpe if rpe is not None and 0 <= rpe <= 10 else None,
        indoor=bool(raw.get("trainer")),
        source="intervals_icu",
        title=str(raw.get("name") or "")[:200],
    )
    return MappedActivity(
        summary, ext_id, str(raw.get("source") or "UNKNOWN"), _f(raw.get("icu_training_load"))
    )


@dataclass(frozen=True, slots=True)
class NutritionIntake:
    day: date
    kcal: float | None = None
    carbs_g: float | None = None
    protein_g: float | None = None
    fat_g: float | None = None


@dataclass(slots=True)
class MappedWellness:
    hrv_ln_rmssd: list[Observation] = field(default_factory=list)
    resting_hr: list[Observation] = field(default_factory=list)
    sleep_seconds: list[Observation] = field(default_factory=list)
    unverified_subjective: dict[date, dict[str, int]] = field(default_factory=dict)
    nutrition: dict[date, NutritionIntake] = field(default_factory=dict)


SUBJECTIVE_FIELDS = ("sleepQuality", "fatigue", "soreness", "stress", "mood", "motivation")


def map_wellness(rows: Sequence[Mapping[str, Any]]) -> MappedWellness:
    out = MappedWellness()
    for raw in rows:
        try:
            day = date.fromisoformat(str(raw.get("id")))
        except ValueError:
            continue
        hrv = _f(raw.get("hrv"))
        if hrv is not None and hrv > 0:
            out.hrv_ln_rmssd.append(Observation(day, math.log(hrv), "intervals", "rmssd_ln"))
        rhr = _f(raw.get("restingHR"))
        if rhr is not None and 25 <= rhr <= 120:
            out.resting_hr.append(Observation(day, rhr, "intervals", "resting_hr_daily"))
        sleep = _f(raw.get("sleepSecs"))
        if sleep is not None and 0 < sleep <= 20 * 3600:
            out.sleep_seconds.append(Observation(day, sleep, "intervals", "sleep_total"))
        subj = {k: int(v) for k in SUBJECTIVE_FIELDS if isinstance(v := raw.get(k), int)}
        if subj:
            out.unverified_subjective[day] = subj
        kcal = _f(raw.get("kcalConsumed"))
        carbs = _f(raw.get("carbohydrates"))
        protein = _f(raw.get("protein"))
        fat = _f(raw.get("fat"))
        kcal = round(kcal, 0) if kcal is not None and 0 < kcal <= 15000 else None
        carbs = round(carbs, 1) if carbs is not None and 0 <= carbs <= 2500 else None
        protein = round(protein, 1) if protein is not None and 0 <= protein <= 600 else None
        fat = round(fat, 1) if fat is not None and 0 <= fat <= 600 else None
        if any(v is not None for v in (kcal, carbs, protein, fat)):
            out.nutrition[day] = NutritionIntake(day, kcal, carbs, protein, fat)
    return out


class IntervalsClient:
    def __init__(self, api_key: str, *, transport: httpx.BaseTransport | None = None) -> None:
        if not api_key:
            raise ValueError("api key required")
        self._client = httpx.Client(
            base_url=BASE_URL,
            auth=("API_KEY", api_key),
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=httpx.Timeout(20.0),
            transport=transport,
            follow_redirects=False,
        )

    def __repr__(self) -> str:  # never expose the key
        return "IntervalsClient(<redacted>)"

    def close(self) -> None:
        self._client.close()

    def _get(self, path: str, params: Mapping[str, str]) -> Any:
        resp = self._client.get(path, params=dict(params))
        if resp.status_code == 429:
            ra = resp.headers.get("Retry-After")
            raise RateLimited(int(ra) if ra and ra.isdigit() else None)
        if resp.status_code in (401, 403):
            raise ProviderAuthError("intervals.icu rejected the credentials")
        if resp.status_code >= 400:
            raise ProviderError(f"intervals.icu error {resp.status_code}")
        return resp.json()

    def athlete(self) -> dict[str, Any]:
        """Profile and per-sport settings (FTP, LTHR, max HR, threshold pace in m/s)."""
        data = self._get("/api/v1/athlete/0", {})
        return data if isinstance(data, dict) else {}

    def activities(self, oldest: date, newest: date) -> list[dict[str, Any]]:
        data = self._get(
            "/api/v1/athlete/0/activities",
            {"oldest": oldest.isoformat(), "newest": newest.isoformat()},
        )
        return list(data) if isinstance(data, list) else []

    def wellness(self, oldest: date, newest: date) -> list[dict[str, Any]]:
        data = self._get(
            "/api/v1/athlete/0/wellness",
            {"oldest": oldest.isoformat(), "newest": newest.isoformat()},
        )
        return list(data) if isinstance(data, list) else []
