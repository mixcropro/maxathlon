"""Scheduled sync endpoint (Vercel Cron / Schedules, or any external scheduler).

Protected by CRON_SECRET (sent as "Authorization: Bearer <secret>", which Vercel does
automatically for cron jobs). Syncs every user with a connected data source whose last
sync is older than the interval.
"""

import hashlib
import hmac
import math
from datetime import date
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from maxathlon import db
from maxathlon.db import AuditEvent, User
from maxathlon.services import sync
from maxathlon.services.plan import active_plan, ensure_weeks

router = APIRouter()


@router.get("/api/cron/sync")
def cron_sync(request: Request) -> JSONResponse:
    auth = request.headers.get("authorization", "")
    from maxathlon.security import cron_secret_ok

    if not cron_secret_ok(auth.removeprefix("Bearer ").strip()):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    results: dict[str, str] = {}
    with db.session() as s:
        ids = s.scalars(select(User.id)).all()
    for user_id in ids:  # one transaction per user: a failure never blocks others
        with db.session() as s:
            user = s.get(User, user_id)
            if user is None or not sync.sync_due(user, minutes=10):
                continue
            results[str(user_id)] = sync.sync_user(s, user, include_files=True).text()
            plan = active_plan(s, user.id)
            if plan:
                ensure_weeks(s, user, plan, sync.now_local_date(user))
    return JSONResponse({"synced": len(results)})


def _opt_bounded(val: Any, lo: float, hi: float) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        return None
    v = float(val)
    return v if lo <= v <= hi else None


@router.post("/api/nutrition")
async def ingest_nutrition(request: Request) -> JSONResponse:
    """Personal token-protected endpoint for Android Health Connect / automation bridges."""
    auth = request.headers.get("authorization", "")
    token = auth.removeprefix("Bearer ").strip()
    if not token or not auth.lower().startswith("bearer "):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid json"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"error": "invalid payload"}, status_code=400)

    kcal = _opt_bounded(payload.get("kcal"), 1, 15000)
    carbs = _opt_bounded(payload.get("carbs_g"), 0, 2500)
    protein = _opt_bounded(payload.get("protein_g"), 0, 600)
    fat = _opt_bounded(payload.get("fat_g"), 0, 600)
    if all(v is None for v in (kcal, carbs, protein, fat)):
        return JSONResponse(
            {"error": "provide at least one valid nutrition field"}, status_code=400
        )

    with db.session() as s:
        user = s.scalars(select(User).where(User.nutrition_token_hash == digest)).first()
        if user is None or not hmac.compare_digest(user.nutrition_token_hash, digest):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        day_raw = payload.get("day")
        try:
            day = date.fromisoformat(str(day_raw)) if day_raw else sync.now_local_date(user)
        except ValueError:
            return JSONResponse({"error": "invalid day"}, status_code=400)
        sync._upsert_wellness(
            s,
            user.id,
            day,
            "health_connect",
            kcal_consumed=round(kcal, 0) if kcal is not None else None,
            carbs_g=round(carbs, 1) if carbs is not None else None,
            protein_g=round(protein, 1) if protein is not None else None,
            fat_g=round(fat, 1) if fat is not None else None,
        )
        s.add(AuditEvent(user_id=user.id, action="nutrition.ingested", subject=day.isoformat()))
    return JSONResponse({"ok": True, "day": day.isoformat()})
