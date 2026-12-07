"""Registration, login, logout. Registration can be limited with an invite code."""

import os
import secrets

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select

from enduranceos import db, security
from enduranceos.db import AuditEvent, User
from enduranceos.web.app import SESSION_COOKIE, templates

router = APIRouter()


def _login_response(user_id: int, request: Request, to: str = "/") -> Response:
    resp = RedirectResponse(to, status_code=303)
    resp.set_cookie(
        SESSION_COOKIE,
        security.make_session(user_id),
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        max_age=security.SESSION_DAYS * 86400,
    )
    return resp


@router.get("/login")
def login_page(request: Request) -> Response:
    return templates.TemplateResponse(
        request, "login.html", {"invite": bool(os.environ.get("INVITE_CODE"))}
    )


@router.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...)) -> Response:
    with db.session() as s:
        user = s.scalars(select(User).where(User.email == email.strip().lower())).first()
        if user is None or not security.verify_password(password, user.password_hash):
            return templates.TemplateResponse(
                request,
                "login.html",
                {
                    "error": "Wrong email or password.",
                    "invite": bool(os.environ.get("INVITE_CODE")),
                },
                status_code=401,
            )
        s.add(AuditEvent(user_id=user.id, action="login"))
        return _login_response(user.id, request)


@router.post("/register")
def register(
    request: Request, email: str = Form(...), password: str = Form(...), invite: str = Form("")
) -> Response:
    required = os.environ.get("INVITE_CODE", "")
    ctx = {"invite": bool(required)}
    if required and not secrets.compare_digest(required, invite):
        return templates.TemplateResponse(
            request, "login.html", {**ctx, "error": "Invalid invite code."}, 403
        )
    if len(password) < 10:
        return templates.TemplateResponse(
            request,
            "login.html",
            {**ctx, "error": "Use at least 10 characters for the password."},
            400,
        )
    with db.session() as s:
        email_norm = email.strip().lower()
        if s.scalars(select(User).where(User.email == email_norm)).first():
            return templates.TemplateResponse(
                request, "login.html", {**ctx, "error": "Account exists; log in."}, 400
            )
        user = User(email=email_norm, password_hash=security.hash_password(password))
        s.add(user)
        s.flush()
        s.add(AuditEvent(user_id=user.id, action="registered"))
        return _login_response(user.id, request, "/onboarding")


@router.post("/logout")
def logout() -> Response:
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp
