"""FastAPI application: pages, auth, and the scheduled sync endpoint."""

import os
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from enduranceos import db, security
from enduranceos.domain.explain import describe

WEB_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=WEB_DIR / "templates")
templates.env.filters["reason"] = describe
templates.env.filters["minutes"] = lambda s: f"{round((s or 0) / 60)} min"
SESSION_COOKIE = "eos_session"


class NotLoggedIn(Exception):
    pass


class SameOriginMiddleware(BaseHTTPMiddleware):
    """Blocks cross-site form posts (CSRF) by checking Origin on state-changing requests."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method in ("POST", "PUT", "DELETE") and not request.url.path.startswith(
            "/api/cron"
        ):
            origin = request.headers.get("origin")
            if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
                return JSONResponse({"error": "cross-site request blocked"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; "
            "script-src 'self'; form-action 'self'; frame-ancestors 'none'"
        )
        return response


def current_user_id(request: Request) -> int:
    """The logged-in user's id from a valid session cookie (never from request input)."""
    found = security.read_session(request.cookies.get(SESSION_COOKIE))
    if found is None:
        raise NotLoggedIn
    user_id, epoch = found
    with db.session() as s:
        user = s.get(db.User, user_id)
        if user is None or user.session_epoch != epoch:  # deleted or signed out everywhere
            raise NotLoggedIn
    return user_id


UserId = Annotated[int, Depends(current_user_id)]


def create_app() -> FastAPI:
    app = FastAPI(title="EnduranceOS", docs_url=None, redoc_url=None)
    app.add_middleware(SameOriginMiddleware)
    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")

    @app.exception_handler(NotLoggedIn)
    async def _login_redirect(request: Request, exc: NotLoggedIn) -> Response:
        return RedirectResponse("/login", status_code=303)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    from enduranceos.web import auth, calendar_routes, cron, pages

    app.include_router(auth.router)
    app.include_router(pages.router)
    app.include_router(calendar_routes.router)
    app.include_router(cron.router)
    if os.environ.get("APP_ENV") != "test":
        db.engine()  # create tables on startup (idempotent)
    return app
