"""Garmin Connect Personal API (official, for an athlete's *own* data).

How it works (developer.garmin.com/gc-developer-program/personal, verified 2026-12-07):
1. The athlete creates a Personal API key in Garmin Connect (shown once, has an expiry).
2. POST /personalapitoken-service/personal-api/personal-api-key/token with
   ``Authorization: ApiKey <key>`` returns a JWT bearer token (plain text).
3. Data endpoints are called with ``Authorization: Bearer <token>``.

Personal access is for your own data only. Sharing an app with other athletes requires
Garmin's Business program (each athlete connects via OAuth). See docs/SPEC_CONFLICTS.md.
"""

import base64
import io
import json
import math
import time
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import httpx

from enduranceos.domain.activity import ActivitySummary, Sport

BASE_URL = "https://personal.connectapi.garmin.com"
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"

# Garmin activity type keys -> our sports. Unknown types become OTHER (never dropped).
SPORTS = {
    "cycling": Sport.BIKE,
    "road_biking": Sport.BIKE,
    "indoor_cycling": Sport.BIKE,
    "virtual_ride": Sport.BIKE,
    "gravel_cycling": Sport.BIKE,
    "mountain_biking": Sport.BIKE,
    "running": Sport.RUN,
    "treadmill_running": Sport.RUN,
    "trail_running": Sport.RUN,
    "track_running": Sport.RUN,
    "virtual_run": Sport.RUN,
    "lap_swimming": Sport.SWIM,
    "open_water_swimming": Sport.SWIM,
    "swimming": Sport.SWIM,
    "strength_training": Sport.STRENGTH,
    "yoga": Sport.MOBILITY,
    "pilates": Sport.MOBILITY,
}
INDOOR = {"indoor_cycling", "virtual_ride", "treadmill_running", "virtual_run", "lap_swimming"}


MAX_DOWNLOAD = 30 * 1024 * 1024


def fit_from_zip(blob: bytes) -> bytes | None:
    """Extract one .fit file with zip-bomb limits (few entries, bounded size)."""
    if blob[8:12] == b".FIT":
        return blob
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            entries = archive.infolist()
            if len(entries) > 5:
                return None
            for entry in entries:
                if entry.filename.lower().endswith(".fit") and entry.file_size <= MAX_DOWNLOAD:
                    with archive.open(entry) as fh:
                        data = fh.read(MAX_DOWNLOAD + 1)
                    return data if len(data) <= MAX_DOWNLOAD else None
    except zipfile.BadZipFile:
        return None
    return None


class GarminError(RuntimeError):
    """Safe-to-show error (never contains the key or token)."""


@dataclass(frozen=True, slots=True)
class Token:
    value: str = field(repr=False)
    expires_at: float


def _jwt_expiry(token: str) -> float:
    try:
        payload = token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return float(data["exp"])
    except (IndexError, KeyError, ValueError) as exc:
        raise GarminError("Garmin returned an unexpected token format") from exc


class GarminClient:
    def __init__(
        self,
        api_key: str,
        *,
        cached_token: Token | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise GarminError("Garmin personal API key is missing")
        self._key = api_key
        self.token = cached_token
        self._http = httpx.Client(base_url=BASE_URL, timeout=30.0, transport=transport)

    def __repr__(self) -> str:
        return "GarminClient(<redacted>)"

    def close(self) -> None:
        self._http.close()

    def _ensure_token(self) -> str:
        if self.token and self.token.expires_at - time.time() > 3600:
            return self.token.value
        resp = self._http.post(TOKEN_PATH, headers={"Authorization": f"ApiKey {self._key}"})
        if resp.status_code in (401, 403):
            raise GarminError("Garmin rejected the personal API key (expired or revoked?)")
        if resp.status_code >= 400:
            raise GarminError(f"Garmin token service error ({resp.status_code}); will retry later")
        value = resp.text.strip()
        self.token = Token(value, _jwt_expiry(value))
        return value

    def get(self, path: str, params: Mapping[str, Any] | None = None) -> Any:
        resp = self._http.get(
            path,
            params=dict(params or {}),
            headers={
                "Authorization": f"Bearer {self._ensure_token()}",
                "Accept": "application/json",
            },
        )
        if resp.status_code == 204:
            return None
        if resp.status_code == 429:
            raise GarminError("Garmin rate limit reached; will retry later")
        if resp.status_code in (401, 403):
            self.token = None
            raise GarminError("Garmin authorisation failed; check your personal API key")
        if resp.status_code >= 400:
            raise GarminError(f"Garmin API error ({resp.status_code})")
        return resp.json()

    # ---- endpoints (Garmin Connect Personal API OpenAPI 1.0.0) ----

    def activities(self, start: date, end: date, limit: int = 100) -> list[dict[str, Any]]:
        data = self.get(
            "/activitylist-service/activities/search/activities",
            {"startDate": start.isoformat(), "endDate": end.isoformat(), "limit": limit},
        )
        return list(data or [])

    def hrv(self, start: date, end: date) -> list[dict[str, Any]]:
        data = self.get(f"/hrv-service/hrv/daily/{start.isoformat()}/{end.isoformat()}")
        return list((data or {}).get("hrvSummaries") or [])

    def sleep(self, start: date, end: date) -> list[dict[str, Any]]:
        data = self.get(
            "/sleep-service/sleep/dailySleepSummariesByDate",
            {"startDate": start.isoformat(), "endDate": end.isoformat()},
        )
        return list(data or [])

    def settings(self) -> dict[str, Any]:
        return dict(self.get("/userprofile-service/userprofile/settings") or {})

    def heart_rate_zones(self) -> list[dict[str, Any]]:
        return list(self.get("/biometric-service/heartRateZones/v2") or [])

    def vo2max(self, start: date, end: date) -> list[dict[str, Any]]:
        path = f"/metrics-service/metrics/maxmet/daily/{start.isoformat()}/{end.isoformat()}"
        return list(self.get(path) or [])

    def weights(self, start: date, end: date) -> dict[str, Any]:
        path = f"/weight-service/weight/range/{start.isoformat()}/{end.isoformat()}"
        return dict(self.get(path) or {})

    def activity_fit(self, activity_id: str) -> bytes | None:
        """Original activity file (Garmin returns a ZIP); returns the FIT bytes, safely."""
        resp = self._http.get(
            f"/download-service/files/activity/{int(activity_id)}",
            headers={"Authorization": f"Bearer {self._ensure_token()}"},
        )
        if resp.status_code >= 400 or len(resp.content) > MAX_DOWNLOAD:
            return None
        return fit_from_zip(resp.content)

    def daily_summaries(self, start: date, end: date) -> list[dict[str, Any]]:
        data = self.get(
            "/usersummary-service/v2/dailysummaries",
            {"startDate": start.isoformat(), "endDate": end.isoformat()},
        )
        return list((data or {}).get("data") or [])


# ------------------------------------------------------------------ mapping (pure)


def _num(v: object) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def _parse_dt(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "").replace(" ", "T"))
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class GarminActivity:
    summary: ActivitySummary
    external_id: str
    type_key: str
    provider_tss: float | None
    event_type: str = ""  # e.g. "race" when the athlete marked it as a race
    metrics: dict[str, Any] = field(default_factory=dict)


def _zone_seconds(raw: Mapping[str, Any], prefix: str, count: int) -> list[int] | None:
    vals = [_num(raw.get(f"{prefix}{i}")) for i in range(1, count + 1)]
    if not any(v is not None and v > 0 for v in vals):
        return None
    return [round(v or 0.0) for v in vals]


def map_activity(raw: Mapping[str, Any]) -> GarminActivity | None:
    ext = raw.get("activityId")
    start_gmt = _parse_dt(raw.get("startTimeGMT"))
    start_local = _parse_dt(raw.get("startTimeLocal"))
    timer_s = _num(raw.get("duration"))
    moving_s = _num(raw.get("movingDuration"))
    type_key = str((raw.get("activityType") or {}).get("typeKey") or "other")
    sport = SPORTS.get(type_key, Sport.OTHER)
    # Strength, mobility, swim, and general activities include rest intervals in session time.
    if sport in (Sport.STRENGTH, Sport.MOBILITY, Sport.SWIM, Sport.OTHER):
        duration = timer_s or moving_s
    else:
        duration = moving_s or timer_s
    if ext is None or start_gmt is None or duration is None:
        return None
    summary = ActivitySummary(
        id=f"garmin:{ext}",
        sport=sport,
        start_utc=start_gmt.replace(tzinfo=UTC),
        local_date=(start_local or start_gmt).date(),
        duration_s=duration,
        distance_m=_num(raw.get("distance")),
        avg_power_w=_num(raw.get("avgPower")),
        normalized_power_w=_num(raw.get("normPower")),
        avg_hr_bpm=_num(raw.get("averageHR")),
        avg_speed_mps=_num(raw.get("averageSpeed")),
        elevation_gain_m=_num(raw.get("elevationGain")),
        indoor=type_key in INDOOR,
        source="garmin",
        title=str(raw.get("activityName") or "")[:200],
    )
    event = str((raw.get("eventType") or {}).get("typeKey") or "")
    cadence = (
        _num(raw.get("averageBikingCadenceInRevPerMinute"))
        or _num(raw.get("averageRunningCadenceInStepsPerMinute"))
        or _num(raw.get("averageSwimCadenceInStrokesPerMinute"))
    )
    raw_metrics: dict[str, Any] = {
        "calories": _num(raw.get("calories")),
        "max_hr_bpm": _num(raw.get("maxHR")),
        "garmin_load": _num(raw.get("activityTrainingLoad")),
        "aerobic_te": _num(raw.get("aerobicTrainingEffect")),
        "anaerobic_te": _num(raw.get("anaerobicTrainingEffect")),
        "te_label": str(raw.get("trainingEffectLabel") or "")[:40] or None,
        "moving_duration_s": moving_s,
        "elapsed_duration_s": _num(raw.get("elapsedDuration")) or timer_s,
        "max_power_w": _num(raw.get("maxPower")),
        "max_speed_mps": _num(raw.get("maxSpeed")),
        "elevation_loss_m": _num(raw.get("elevationLoss")),
        "avg_cadence": cadence,
        "swolf": _num(raw.get("averageSwolf")),
        "active_lengths": _num(raw.get("activeLengths")),
        "pool_length_m": _num(raw.get("poolLength")),
        "total_sets": _num(raw.get("totalSets")),
        "active_sets": _num(raw.get("activeSets")),
        "total_reps": _num(raw.get("totalReps")),
        "vo2max": _num(raw.get("vO2MaxValue")),
        "hr_zones_s": _zone_seconds(raw, "hrTimeInZone_", 5),
        "power_zones_s": _zone_seconds(raw, "powerTimeInZone_", 7),
    }
    metrics = {k: v for k, v in raw_metrics.items() if v is not None}
    return GarminActivity(
        summary, str(ext), type_key, _num(raw.get("trainingStressScore")), event, metrics
    )


@dataclass(slots=True)
class GarminDay:
    day: date
    hrv_ms: float | None = None  # last-night average (rMSSD-based), ms
    resting_hr: float | None = None
    sleep_s: float | None = None
    sleep_score: float | None = None
    body_battery_high: float | None = None
    stress_avg: float | None = None
    kcal_consumed: float | None = None


def map_wellness(
    hrv: list[dict[str, Any]], sleep: list[dict[str, Any]], summaries: list[dict[str, Any]]
) -> dict[date, GarminDay]:
    days: dict[date, GarminDay] = {}

    def day_for(text: object) -> GarminDay | None:
        try:
            d = date.fromisoformat(str(text))
        except ValueError:
            return None
        return days.setdefault(d, GarminDay(d))

    for h in hrv:
        if (g := day_for(h.get("calendarDate"))) is not None:
            g.hrv_ms = _num(h.get("lastNightAvg"))
    for s in sleep:
        if (g := day_for(s.get("calendarDate"))) is not None:
            g.sleep_s = _num(s.get("sleepTimeSeconds"))
            scores = s.get("sleepScores") or {}
            overall = scores.get("overall") if isinstance(scores, dict) else None
            g.sleep_score = _num(overall.get("value")) if isinstance(overall, dict) else None
    for d in summaries:
        if (g := day_for(d.get("calendarDate"))) is not None:
            g.resting_hr = _num((d.get("heartRate") or {}).get("restingValue"))
            g.stress_avg = _num((d.get("stress") or {}).get("avgLevel"))
            g.body_battery_high = _num((d.get("bodyBattery") or {}).get("maxValue"))
            kcal = _num(d.get("consumedKilocalories")) or _num(d.get("caloriesConsumed"))
            if kcal is not None and 0 < kcal <= 15000:
                g.kcal_consumed = round(kcal, 0)
    return days
