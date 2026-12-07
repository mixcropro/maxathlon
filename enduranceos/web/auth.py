"""Sign-up (with email verification), login, password reset, account management."""

import json
import os
import secrets

from fastapi import APIRouter, Form, Request
from fastapi.responses import Response

from enduranceos import db
from enduranceos.db import User
from enduranceos.services import account
from enduranceos.services.email import EmailNotConfigured
from enduranceos.web.app import (
    SESSION_COOKIE,
    UnverifiedUserId,
    UserId,
    client_ip,
    redirect,
    render,
    set_session,
)

router = APIRouter()
GENERIC_SIGNUP = "Check your inbox: we sent a link to confirm your email (it may take a minute)."
GENERIC_RESET = "If an account exists for that email, a reset link is on its way (valid 1 hour)."


def _login_page(request: Request, error: str = "", status: int = 200, msg: str = "") -> Response:
    ctx = {"invite": bool(os.environ.get("INVITE_CODE")), "error": error, "msg": msg}
    return render(request, "login.html", ctx, status)


@router.get("/login")
def login_page(request: Request) -> Response:
    return _login_page(request)


@router.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...)) -> Response:
    with db.session() as s:
        try:
            user = account.login(s, email, password, client_ip(request))
        except account.AccountError as exc:
            error = str(exc)
        else:
            target = "/" if user.email_verified_at else "/verify-pending"
            return set_session(redirect(target), user)
    return _login_page(request, error, 401)


@router.post("/register")
def register(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    invite: str = Form(""),
    consent: str = Form(""),
    adult: str = Form(""),
) -> Response:
    required = os.environ.get("INVITE_CODE", "")
    if required and not secrets.compare_digest(required, invite):
        return _login_page(request, "Invalid invite code.", 403)
    with db.session() as s:
        try:
            account.register(
                s,
                email,
                password,
                consent=bool(consent),
                adult=bool(adult),
                ip=client_ip(request),
                base_url=str(request.base_url),
            )
        except account.AccountError as exc:
            error = str(exc)
        except EmailNotConfigured:
            error = "Email sending isn't configured on this server yet; please contact the owner."
        else:
            return _login_page(request, msg=GENERIC_SIGNUP)
    return _login_page(request, error, 400)


@router.get("/verify-email")
def verify_email(request: Request, token: str = "") -> Response:
    with db.session() as s:
        try:
            user = account.verify_email(s, token)
        except account.AccountError as exc:
            return _login_page(request, str(exc), 400)
        return set_session(redirect("/onboarding", "Email confirmed. Let's get to know you."), user)


@router.get("/verify-pending")
def verify_pending(request: Request, user_id: UnverifiedUserId) -> Response:
    with db.session() as s:
        user = s.get(User, user_id)
        if user is not None and user.email_verified_at:
            return redirect("/")
        return render(
            request, "verify_pending.html", {"user": None, "email": user.email if user else ""}
        )


@router.post("/verify-resend")
def verify_resend(request: Request, user_id: UnverifiedUserId) -> Response:
    with db.session() as s:
        user = s.get(User, user_id)
        if user is None:
            return redirect("/login")
        try:
            account.resend_verification(s, user, str(request.base_url))
        except account.AccountError as exc:
            return redirect("/verify-pending", str(exc))
    return redirect("/verify-pending", "A new confirmation link was sent.")


@router.get("/forgot-password")
def forgot_page(request: Request) -> Response:
    return render(request, "forgot.html", {"user": None})


@router.post("/forgot-password")
def forgot(request: Request, email: str = Form(...)) -> Response:
    with db.session() as s:
        try:
            account.request_password_reset(s, email, client_ip(request), str(request.base_url))
        except EmailNotConfigured:
            return render(
                request, "forgot.html", {"user": None, "error": "Email isn't configured."}
            )
    return _login_page(request, msg=GENERIC_RESET)


@router.get("/reset-password")
def reset_page(request: Request, token: str = "") -> Response:
    return render(request, "reset.html", {"user": None, "token": token})


@router.post("/reset-password")
def reset(request: Request, token: str = Form(...), new: str = Form(...)) -> Response:
    with db.session() as s:
        try:
            user = account.reset_password(s, token, new)
        except account.AccountError as exc:
            return render(
                request, "reset.html", {"user": None, "token": token, "error": str(exc)}, 400
            )
        return set_session(
            redirect("/", "Password changed. All other devices were signed out."), user
        )


@router.post("/logout")
def logout() -> Response:
    resp = redirect("/login")
    resp.delete_cookie(SESSION_COOKIE)
    return resp


# ------------------------------------------------------------------ account page


@router.get("/account")
def account_page(request: Request, user_id: UserId, error: str = "") -> Response:
    with db.session() as s:
        return render(request, "account.html", {"user": s.get(User, user_id), "error": error})


@router.post("/account/password")
def change_password(user_id: UserId, current: str = Form(...), new: str = Form(...)) -> Response:
    with db.session() as s:
        user = s.get(User, user_id)
        if user is None:
            return redirect("/login")
        try:
            account.change_password(s, user, current, new)
        except account.AccountError as exc:
            return redirect("/account", str(exc))
        return set_session(
            redirect("/account", "Password changed; other devices signed out."), user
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
            return redirect("/login")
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
            return redirect("/login")
        try:
            account.delete_account(s, user, password, confirm)
        except account.AccountError as exc:
            return redirect("/account", str(exc))
    resp = redirect("/login", "Your account and all data were deleted.")
    resp.delete_cookie(SESSION_COOKIE)
    return resp
