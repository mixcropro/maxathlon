"""FastAPI application: middleware, auth dependencies, flash messages, routers."""

import os
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote, unquote, urlparse

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from maxathlon import db, security
from maxathlon.domain.explain import describe
from maxathlon.services.calendar import activity_highlights

WEB_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=WEB_DIR / "templates")  # autoescaping is on for .html
templates.env.filters["reason"] = describe
templates.env.filters["minutes"] = lambda s: f"{round((s or 0) / 60)} min"
templates.env.filters["num"] = lambda v: "" if v is None else f"{round(float(v), 2):g}"
templates.env.filters["activity_summary"] = activity_highlights
SESSION_COOKIE = "maxathlon_session"
FLASH_COOKIE = "maxathlon_flash"
# Paths that can't carry a session yet, or are machine-to-machine.
CSRF_EXEMPT_PREFIXES = ("/api/cron",)


class NotLoggedIn(Exception):
    pass


class NotVerified(Exception):
    pass


def _same_site(request: Request, header_value: str) -> bool:
    return urlparse(header_value).netloc == request.headers.get("host")


class SecurityMiddleware(BaseHTTPMiddleware):
    """CSRF defence (Origin/Referer must match) and security headers on every response."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method not in ("GET", "HEAD", "OPTIONS") and not request.url.path.startswith(
            CSRF_EXEMPT_PREFIXES
        ):
            origin = request.headers.get("origin")
            referer = request.headers.get("referer")
            source = origin if origin and origin != "null" else referer
            if not source or not _same_site(request, source):
                return JSONResponse({"error": "cross-site request blocked"}, status_code=403)
        response = await call_next(request)
        headers = response.headers
        headers["X-Content-Type-Options"] = "nosniff"
        headers["X-Frame-Options"] = "DENY"
        headers["Referrer-Policy"] = "same-origin"
        headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
        )
        if security.is_production():
            headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        if request.url.path not in ("/static/style.css", "/static/app.js", "/static/sw.js"):
            headers.setdefault("Cache-Control", "no-store")  # personal data: never cache
        return response


def logged_in_user_id(request: Request) -> int:
    """The user id from a valid session cookie (never from request input)."""
    found = security.read_session(request.cookies.get(SESSION_COOKIE))
    if found is None:
        raise NotLoggedIn
    user_id, epoch = found
    with db.session() as s:
        user = s.get(db.User, user_id)
        if user is None or user.session_epoch != epoch:  # deleted or signed out everywhere
            raise NotLoggedIn
    return user_id


def verified_user_id(request: Request) -> int:
    user_id = logged_in_user_id(request)
    with db.session() as s:
        user = s.get(db.User, user_id)
        if user is None or user.email_verified_at is None:
            raise NotVerified
    return user_id


UserId = Annotated[int, Depends(verified_user_id)]
UnverifiedUserId = Annotated[int, Depends(logged_in_user_id)]


# ------------------------------------------------------------------ redirects, flash, cookies


def safe_path(url: str, default: str = "/") -> str:
    """Only same-site paths (prevents open redirects like //evil.com or /\\evil.com)."""
    if not url.startswith("/") or url.startswith(("//", "/\\")) or any(c in url for c in "\r\n\\"):
        return default
    return url


def redirect(url: str, msg: str = "") -> Response:
    resp = RedirectResponse(safe_path(url), status_code=303)
    if msg:
        resp.set_cookie(
            FLASH_COOKIE,
            quote(msg[:500]),
            max_age=60,
            httponly=True,
            samesite="lax",
            secure=security.is_production(),
        )
    return resp


def render(request: Request, name: str, ctx: dict[str, Any], status: int = 200) -> Response:
    """Render a template, showing (and clearing) any flash message."""
    flash = request.cookies.get(FLASH_COOKIE)
    if flash and not ctx.get("msg"):
        ctx["msg"] = unquote(flash)
    resp = templates.TemplateResponse(request, name, ctx, status_code=status)
    if flash:
        resp.delete_cookie(FLASH_COOKIE)
    return resp


def set_session(resp: Response, user: db.User) -> Response:
    resp.set_cookie(
        SESSION_COOKIE,
        security.make_session(user.id, user.session_epoch),
        httponly=True,
        samesite="lax",
        secure=security.is_production(),
        max_age=security.SESSION_DAYS * 86400,
    )
    return resp


def client_ip(request: Request) -> str:
    # Vercel sets x-forwarded-for; locally fall back to the socket address.
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")


def create_app() -> FastAPI:
    app = FastAPI(title="Maxathlon", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SecurityMiddleware)
    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")

    @app.exception_handler(NotLoggedIn)
    async def _login_redirect(request: Request, exc: NotLoggedIn) -> Response:
        return RedirectResponse("/login", status_code=303)

    @app.exception_handler(NotVerified)
    async def _verify_redirect(request: Request, exc: NotVerified) -> Response:
        return RedirectResponse("/verify-pending", status_code=303)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    from maxathlon.web import (
        auth,
        calendar_routes,
        cron,
        pages,
        profile_routes,
        strength_routes,
    )

    app.include_router(auth.router)
    app.include_router(pages.router)
    app.include_router(calendar_routes.router)
    app.include_router(profile_routes.router)
    app.include_router(strength_routes.router)
    app.include_router(cron.router)
    if os.environ.get("APP_ENV") != "test":
        db.engine()  # create tables on startup (idempotent)
    return app
