"""Registration, login (with lockout), logout, and account management pages."""

import json
import os
import secrets

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response

from enduranceos import db, security
from enduranceos.db import User
from enduranceos.services import account
from enduranceos.web.app import SESSION_COOKIE, UserId, templates

router = APIRouter()


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")


def _login_response(user: User, request: Request, to: str = "/") -> Response:
    resp = RedirectResponse(to, status_code=303)
    resp.set_cookie(
        SESSION_COOKIE,
        security.make_session(user.id, user.session_epoch),
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        max_age=security.SESSION_DAYS * 86400,
    )
    return resp


def _login_page(request: Request, error: str = "", status: int = 200) -> Response:
    ctx = {"invite": bool(os.environ.get("INVITE_CODE")), "error": error}
    return templates.TemplateResponse(request, "login.html", ctx, status_code=status)


@router.get("/login")
def login_page(request: Request) -> Response:
    return _login_page(request)


@router.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...)) -> Response:
    with db.session() as s:
        try:
            user = account.login(s, email, password, _client_ip(request))
        except account.AccountError as exc:
            error = str(exc)
        else:
            return _login_response(user, request)
    return _login_page(request, error, 401)


@router.post("/register")
def register(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    invite: str = Form(""),
    consent: str = Form(""),
) -> Response:
    required = os.environ.get("INVITE_CODE", "")
    if required and not secrets.compare_digest(required, invite):
        return _login_page(request, "Invalid invite code.", 403)
    with db.session() as s:
        try:
            user = account.register(s, email, password, consent=bool(consent))
        except account.AccountError as exc:
            error = str(exc)
        else:
            return _login_response(user, request, "/onboarding")
    return _login_page(request, error, 400)


@router.post("/logout")
def logout() -> Response:
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


# ------------------------------------------------------------------ account page


@router.get("/account")
def account_page(request: Request, user_id: UserId, msg: str = "", error: str = "") -> Response:
    with db.session() as s:
        user = s.get(User, user_id)
        ctx = {"user": user, "msg": msg, "error": error}
        return templates.TemplateResponse(request, "account.html", ctx)


@router.post("/account/password")
def change_password(
    request: Request, user_id: UserId, current: str = Form(...), new: str = Form(...)
) -> Response:
    with db.session() as s:
        user = s.get(User, user_id)
        if user is None:
            return RedirectResponse("/login", status_code=303)
        try:
            account.change_password(s, user, current, new)
        except account.AccountError as exc:
            return RedirectResponse(f"/account?error={exc}", status_code=303)
        return _login_response(
            user, request, "/account?msg=Password changed; other devices signed out."
        )


@router.post("/account/signout-all")
def sign_out_everywhere(user_id: UserId) -> Response:
    with db.session() as s:
        user = s.get(User, user_id)
        if user is not None:
            account.sign_out_everywhere(s, user)
    return logout()


@router.get("/account/export")
def export(user_id: UserId) -> Response:
    with db.session() as s:
        user = s.get(User, user_id)
        if user is None:
            return RedirectResponse("/login", status_code=303)
        payload = json.dumps(account.export_data(s, user), indent=1, default=str)
    return Response(
        payload,
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="enduranceos-export.json"'},
    )


@router.post("/account/delete")
def delete(user_id: UserId, password: str = Form(...), confirm: str = Form("")) -> Response:
    with db.session() as s:
        user = s.get(User, user_id)
        if user is None:
            return RedirectResponse("/login", status_code=303)
        try:
            account.delete_account(s, user, password, confirm)
        except account.AccountError as exc:
            return RedirectResponse(f"/account?error={exc}", status_code=303)
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp
