"""Generate synthetic FIT files with Garmin's official SDK encoder (tests/demo only)."""

from collections.abc import Sequence
from datetime import datetime, timedelta

from garmin_fit_sdk import Encoder, Profile

MESG = Profile["mesg_num"]


def synthetic_fit(
    start: datetime,
    *,
    sport: str = "cycling",
    seconds: int = 3600,
    power: Sequence[int | None] | None = None,
    heart_rate: Sequence[int | None] | None = None,
    speed_mps: float = 8.0,
    title: str | None = None,
) -> bytes:
    """A minimal activity file: file_id, records (1 Hz), lap, session, activity."""
    enc = Encoder()
    enc.write_mesg(
        {
            "mesg_num": MESG["FILE_ID"],
            "type": "activity",
            "manufacturer": "development",
            "product": 0,
            "time_created": start,
            "serial_number": 1234,
        }
    )
    distance = 0.0
    for i in range(seconds):
        rec: dict[str, object] = {
            "mesg_num": MESG["RECORD"],
            "timestamp": start + timedelta(seconds=i),
            "distance": distance,
            "speed": speed_mps,
        }
        if power is not None and power[i] is not None:
            rec["power"] = power[i]
        if heart_rate is not None and heart_rate[i] is not None:
            rec["heart_rate"] = heart_rate[i]
        enc.write_mesg(rec)
        distance += speed_mps
    end = start + timedelta(seconds=seconds)
    summary = {
        "start_time": start,
        "timestamp": end,
        "total_elapsed_time": float(seconds),
        "total_timer_time": float(seconds),
        "total_distance": distance,
        "sport": sport,
    }
    enc.write_mesg({"mesg_num": MESG["LAP"], **summary})
    session = {"mesg_num": MESG["SESSION"], **summary}
    if title:
        session["sport_profile_name"] = title  # untrusted free text in real files
    enc.write_mesg(session)
    enc.write_mesg(
        {"mesg_num": MESG["ACTIVITY"], "timestamp": end, "num_sessions": 1, "type": "manual"}
    )
    return bytes(enc.close())
