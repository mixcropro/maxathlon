"""Scheduled sync endpoint (Vercel Cron / Schedules, or any external scheduler).

Protected by CRON_SECRET (sent as "Authorization: Bearer <secret>", which Vercel does
automatically for cron jobs). Syncs every user with a connected data source whose last
sync is older than the interval.
"""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from maxathlon import db
from maxathlon.db import User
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
