"""Activity file importers: FIT (official Garmin SDK), GPX and TCX (defusedxml).

Security (SECURITY_PRIVACY section 8): size limit, magic-byte sniffing, safe XML parsing
(no entity expansion/DTD), and no trust in file metadata (names are untrusted text).
Output: canonical ``ParsedActivity`` in SI units with provenance of the parser version.
"""

import hashlib
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any
from zoneinfo import ZoneInfo

from defusedxml import ElementTree as SafeET
from garmin_fit_sdk import Decoder, Stream

from enduranceos.domain.activity import ActivitySummary, Sport
from enduranceos.domain.load import aerobic_decoupling, normalized_power

PARSER_VERSION = "file_import_v1"
MAX_FILE_BYTES = 50 * 1024 * 1024


class ImportRejected(ValueError):
    """File rejected before or during parsing (reason is safe to show)."""


@dataclass(frozen=True, slots=True)
class Streams:
    seconds: tuple[float, ...] = ()
    power_w: tuple[float | None, ...] = ()
    heart_rate: tuple[float | None, ...] = ()
    speed_mps: tuple[float | None, ...] = ()


@dataclass(frozen=True, slots=True)
class ParsedActivity:
    summary: ActivitySummary
    streams: Streams
    checksum_sha256: str
    file_format: str
    quality_flags: tuple[str, ...] = field(default_factory=tuple)
    decoupling_percent: float | None = None
    parser_version: str = PARSER_VERSION


FIT_SPORTS = {
    "cycling": Sport.BIKE,
    "e_biking": Sport.OTHER,
    "running": Sport.RUN,
    "swimming": Sport.SWIM,
    "training": Sport.STRENGTH,
    "fitness_equipment": Sport.OTHER,
    "walking": Sport.OTHER,
    "hiking": Sport.OTHER,
}
TEXT_SPORTS = {
    "biking": Sport.BIKE,
    "cycling": Sport.BIKE,
    "ride": Sport.BIKE,
    "running": Sport.RUN,
    "run": Sport.RUN,
    "swimming": Sport.SWIM,
    "swim": Sport.SWIM,
}


def sniff_format(data: bytes) -> str:
    if len(data) > MAX_FILE_BYTES:
        raise ImportRejected("file too large")
    if len(data) >= 12 and data[8:12] == b".FIT":
        return "fit"
    head = data[:512].lstrip(b"\xef\xbb\xbf \r\n\t").lower()
    if b"<gpx" in head:
        return "gpx"
    if b"<trainingcenterdatabase" in head:
        return "tcx"
    raise ImportRejected("unsupported or unrecognised file type")


def _local_date(start_utc: datetime, tz: str) -> datetime:
    return start_utc.astimezone(ZoneInfo(tz))


def _finish(
    *,
    fmt: str,
    data: bytes,
    sport: Sport,
    start: datetime,
    tz: str,
    duration_s: float,
    distance_m: float | None,
    streams: Streams,
    device_np: float | None = None,
    device_avg_power: float | None = None,
    avg_hr: float | None = None,
    ascent: float | None = None,
    indoor: bool = False,
    extra_flags: Sequence[str] = (),
) -> ParsedActivity:
    checksum = hashlib.sha256(data).hexdigest()
    flags = list(extra_flags)
    powers = [p for p in streams.power_w if p is not None]
    hrs = [h for h in streams.heart_rate if h is not None]
    np_ = normalized_power(list(streams.power_w)) if powers else device_np
    if powers and device_np is not None:
        flags.append("np_recomputed_from_stream")
    avg_power = sum(powers) / len(powers) if powers else device_avg_power
    if avg_hr is None and hrs:
        avg_hr = sum(hrs) / len(hrs)
    if not hrs:
        flags.append("no_heart_rate")
    if sport == Sport.BIKE and not powers and device_avg_power is None:
        flags.append("no_power")
    decoupling = None
    output = streams.power_w if sport == Sport.BIKE else streams.speed_mps
    if sport in (Sport.BIKE, Sport.RUN) and hrs and any(v is not None for v in output):
        res = aerobic_decoupling(list(output), list(streams.heart_rate))
        if res.eligible:
            decoupling = res.ef_change_percent
        else:
            flags.extend(f"decoupling_ineligible:{r}" for r in res.reasons)
    local = _local_date(start, tz)
    summary = ActivitySummary(
        id=f"file:{checksum[:16]}",
        sport=sport,
        start_utc=start,
        local_date=local.date(),
        duration_s=duration_s,
        distance_m=distance_m,
        avg_power_w=avg_power,
        normalized_power_w=np_,
        avg_hr_bpm=avg_hr,
        avg_speed_mps=(distance_m / duration_s) if distance_m and duration_s > 0 else None,
        elevation_gain_m=ascent,
        indoor=indoor,
        source=f"upload_{fmt}",
    )
    return ParsedActivity(summary, streams, checksum, fmt, tuple(flags), decoupling)


def _num(v: object) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
        return float(v)
    return None


def parse_fit(data: bytes, tz: str) -> ParsedActivity:
    if sniff_format(data) != "fit":
        raise ImportRejected("not a FIT file")
    decoder = Decoder(Stream.from_byte_array(bytearray(data)))
    if not decoder.is_fit():
        raise ImportRejected("not a FIT file")
    if not decoder.check_integrity():
        raise ImportRejected("FIT file failed integrity check")
    # Integrity checks consume the stream; decode with a fresh decoder.
    decoder = Decoder(Stream.from_byte_array(bytearray(data)))
    messages, errors = decoder.read(convert_datetimes_to_dates=True)
    if errors:
        raise ImportRejected("FIT file could not be decoded")
    sessions = messages.get("session_mesgs", [])
    records = messages.get("record_mesgs", [])
    if not sessions and not records:
        raise ImportRejected("FIT file contains no activity data")
    sess = sessions[0] if sessions else {}
    raw_sport = str(sess.get("sport", "generic"))
    sport = FIT_SPORTS.get(raw_sport, Sport.OTHER)
    flags = [] if raw_sport in FIT_SPORTS else [f"unknown_sport:{raw_sport}"]
    stamps: list[datetime] = [ts for r in records if isinstance(ts := r.get("timestamp"), datetime)]
    start_raw = sess.get("start_time")
    start = start_raw if isinstance(start_raw, datetime) else (stamps[0] if stamps else None)
    if start is None:
        raise ImportRejected("FIT file has no start time")
    start = start if start.tzinfo else start.replace(tzinfo=UTC)
    t0 = stamps[0] if stamps else start
    streams = Streams(
        seconds=tuple((ts - t0).total_seconds() for ts in stamps),
        power_w=tuple(_num(r.get("power")) for r in records),
        heart_rate=tuple(_num(r.get("heart_rate")) for r in records),
        speed_mps=tuple(_num(r.get("enhanced_speed", r.get("speed"))) for r in records),
    )
    duration = _num(sess.get("total_timer_time")) or (
        (stamps[-1] - stamps[0]).total_seconds() if len(stamps) > 1 else 0.0
    )
    sub = str(sess.get("sub_sport", ""))
    return _finish(
        fmt="fit",
        data=data,
        sport=sport,
        start=start,
        tz=tz,
        duration_s=duration,
        distance_m=_num(sess.get("total_distance")),
        streams=streams,
        device_np=_num(sess.get("normalized_power")),
        device_avg_power=_num(sess.get("avg_power")),
        avg_hr=_num(sess.get("avg_heart_rate")),
        ascent=_num(sess.get("total_ascent")),
        indoor=sub in ("indoor_cycling", "virtual_activity", "treadmill", "lap_swimming"),
        extra_flags=flags,
    )


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_time(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _haversine(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * 6_371_000 * math.asin(math.sqrt(h))


_GpxPoint = tuple[datetime, float, float, float | None, float | None]


def _child_values(el: Any) -> dict[str, str]:
    """Last text value per namespace-stripped descendant tag."""
    return {_strip_ns(c.tag): c.text.strip() for c in el.iter() if c.text and c.text.strip()}


def _gpx_point(el: Any) -> _GpxPoint | None:
    vals = _child_values(el)
    t = _parse_time(vals.get("time"))
    if t is None:
        return None
    ele = _num(float(vals["ele"])) if "ele" in vals else None
    hr = _num(float(vals["hr"])) if "hr" in vals else None
    return (t, float(el.get("lat", "nan")), float(el.get("lon", "nan")), ele, hr)


def _tcx_point(el: Any) -> tuple[datetime, float | None, float | None, float | None] | None:
    vals = _child_values(el)
    t = _parse_time(vals.get("Time"))
    if t is None:
        return None
    hr = _num(float(vals["Value"])) if "Value" in vals else None
    watts = _num(float(vals["Watts"])) if "Watts" in vals else None
    speed = _num(float(vals["Speed"])) if "Speed" in vals else None
    return (t, hr, watts, speed)


def parse_gpx(data: bytes, tz: str, sport_hint: Sport | None = None) -> ParsedActivity:
    if sniff_format(data) != "gpx":
        raise ImportRejected("not a GPX file")
    try:
        root = SafeET.fromstring(data)
    except Exception as exc:  # defusedxml raises several types for hostile/invalid XML
        raise ImportRejected("invalid or unsafe XML") from exc
    pts: list[_GpxPoint] = []
    gpx_sport = None
    for el in root.iter():
        tag = _strip_ns(el.tag)
        if tag == "type" and el.text and gpx_sport is None:
            gpx_sport = TEXT_SPORTS.get(el.text.strip().lower())
        if tag == "trkpt" and (pt := _gpx_point(el)) is not None:
            pts.append(pt)
    if len(pts) < 2:
        raise ImportRejected("GPX contains no timed track points")
    pts.sort(key=lambda p: p[0])
    dist = 0.0
    ascent = 0.0
    speeds: list[float | None] = [None]
    for prev, cur in pairwise(pts):
        d = _haversine((prev[1], prev[2]), (cur[1], cur[2]))
        dt = (cur[0] - prev[0]).total_seconds()
        dist += d
        speeds.append(d / dt if dt > 0 else None)
        if prev[3] is not None and cur[3] is not None and cur[3] > prev[3]:
            ascent += cur[3] - prev[3]
    start = pts[0][0]
    streams = Streams(
        seconds=tuple((p[0] - start).total_seconds() for p in pts),
        power_w=tuple(None for _ in pts),
        heart_rate=tuple(p[4] for p in pts),
        speed_mps=tuple(speeds),
    )
    sport = sport_hint or gpx_sport or Sport.OTHER
    flags = ["gps_derived_distance", "no_power"]
    if sport == Sport.OTHER:
        flags.append("sport_unknown_needs_confirmation")
    return _finish(
        fmt="gpx",
        data=data,
        sport=sport,
        start=start,
        tz=tz,
        duration_s=(pts[-1][0] - start).total_seconds(),
        distance_m=dist,
        streams=streams,
        ascent=ascent,
        extra_flags=flags,
    )


def parse_tcx(data: bytes, tz: str) -> ParsedActivity:
    if sniff_format(data) != "tcx":
        raise ImportRejected("not a TCX file")
    try:
        root = SafeET.fromstring(data)
    except Exception as exc:
        raise ImportRejected("invalid or unsafe XML") from exc
    sport = Sport.OTHER
    total_time = 0.0
    total_dist: float | None = None
    rows: list[tuple[datetime, float | None, float | None, float | None]] = []
    for el in root.iter():
        tag = _strip_ns(el.tag)
        if tag == "Activity":
            sport = TEXT_SPORTS.get(el.get("Sport", "").lower(), Sport.OTHER)
        elif tag == "Lap":
            lap = {_strip_ns(c.tag): c.text for c in el if c.text}
            total_time += float(lap.get("TotalTimeSeconds") or 0)
            if lap.get("DistanceMeters"):
                total_dist = (total_dist or 0.0) + float(lap["DistanceMeters"] or 0)
        elif tag == "Trackpoint" and (pt := _tcx_point(el)) is not None:
            rows.append(pt)
    if not rows:
        raise ImportRejected("TCX contains no track points")
    rows.sort(key=lambda r: r[0])
    start = rows[0][0]
    streams = Streams(
        seconds=tuple((r[0] - start).total_seconds() for r in rows),
        power_w=tuple(r[2] for r in rows),
        heart_rate=tuple(r[1] for r in rows),
        speed_mps=tuple(r[3] for r in rows),
    )
    duration = total_time or (rows[-1][0] - start).total_seconds()
    return _finish(
        fmt="tcx",
        data=data,
        sport=sport,
        start=start,
        tz=tz,
        duration_s=duration,
        distance_m=total_dist,
        streams=streams,
    )


def parse_activity_file(data: bytes, tz: str) -> ParsedActivity:
    fmt = sniff_format(data)
    if fmt == "fit":
        return parse_fit(data, tz)
    if fmt == "gpx":
        return parse_gpx(data, tz)
    return parse_tcx(data, tz)
