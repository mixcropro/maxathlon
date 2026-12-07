# Security review (2026-12-07)

Scope: the whole app as it will run on Vercel (FastAPI + Postgres), reviewed against the
OWASP Top 10 and common SaaS account risks. Each item lists the protection and where it lives.

| Risk | Protection | Where |
|---|---|---|
| Account takeover by password guessing | Lockout: 5 failures per account+IP, 20 per IP, 50 per account in 15 min | `services/account.py` |
| Weak passwords | 10+ chars, max 256, common/email-derived passwords rejected | `account.check_password_strength` |
| Password storage | scrypt N=2^17 r=8 p=1 (OWASP), per-user salt, parameters stored, auto-upgrade on login | `security.py` |
| Fake/unowned accounts | Email verification required before any app page | `web/app.py verified_user_id` |
| Account enumeration | Same response for sign-up/reset whether or not the email exists; constant-time login for missing accounts; owner notified of duplicate sign-ups | `account.register`, `request_password_reset`, `security.dummy_verify` |
| Password reset abuse | 32-byte random single-use tokens, only SHA-256 stored, 1 h expiry, rate-limited, all sessions revoked after reset | `account.py` |
| Session theft / reuse | HMAC-signed HttpOnly SameSite=Lax cookies (Secure in production); session epoch invalidates all sessions on password change/reset/"sign out everywhere" | `security.py`, `web/app.py` |
| CSRF | State-changing requests must carry same-site Origin or Referer (missing → rejected); SameSite cookies | `SecurityMiddleware` |
| Open redirect | Only same-site paths (`/x`, not `//x`, `/\x`, absolute URLs) | `web/app.safe_path` |
| Content spoofing via URL | Messages travel in a short-lived HttpOnly flash cookie, never in URLs | `web/app.redirect/render` |
| XSS | Jinja autoescaping everywhere; only bundled knowledge Markdown rendered as HTML; strict CSP (no inline script) | templates, `SecurityMiddleware` |
| Clickjacking, sniffing, referrer leaks | `X-Frame-Options: DENY`, `frame-ancestors 'none'`, `nosniff`, `Referrer-Policy: same-origin` (protects email tokens in URLs) | `SecurityMiddleware` |
| HTTPS downgrade | HSTS in production | `SecurityMiddleware` |
| Cached personal data | `Cache-Control: no-store` on all pages | `SecurityMiddleware` |
| IDOR (another athlete's data) | User id only from the session; every query filtered by owner; end-to-end test proves it | services, `tests/test_app.py` |
| SQL injection | SQLAlchemy ORM / bound parameters only | everywhere |
| SSRF | Fixed provider hosts (Garmin, Intervals, AI presets); custom AI URL must be public https, checked when used; redirects not followed | `ai/providers.py`, integrations |
| Email-link host poisoning | Links built from `PUBLIC_BASE_URL`, never from the Host header (required in production) | `services/email.py` |
| Email header injection | Strict email format (no whitespace/newlines); stdlib email policy | `account.EMAIL_PATTERN` |
| Secrets at rest | Garmin/Intervals/AI keys encrypted (Fernet, key from HKDF(APP_SECRET_KEY)); never returned to the browser; excluded from exports | `security.py`, `account.export_data` |
| Missing production secret | App refuses to run in production without a 32+ char `APP_SECRET_KEY` | `security.app_secret` |
| Malicious uploads / downloads | Size limit, magic-byte sniffing, defusedxml (no entity expansion), parser exceptions caught; Garmin ZIP downloads: max 5 entries, size-capped, `.fit` only (zip-bomb safe) | `integrations/files.py`, `integrations/garmin.fit_from_zip`, `services/sync.py` |
| Abuse / cost | Rate limits on sign-up, reset, verification emails; AI daily message cap; manual sync throttle (2 min) | `account.LIMITS`, `ai/coach.py`, `sync.recently_synced` |
| Prompt injection via data | Activity names/notes/profile text marked as untrusted data; AI can only read and propose; changes need policy validation + athlete confirmation | `ai/coach.py`, `services/coaching.py` |
| Invalid user input in settings | Enumerated values only (sex, diet, work type...), valid IANA time zones only | `web/pages.onboarding_save` |
| Cron endpoint | Constant-time bearer secret check | `web/cron.py` |
| Debug/API exposure | No docs/OpenAPI endpoints; no debug mode | `create_app` |
| Vulnerable dependencies | `pip-audit` on all 84 production packages: **no known vulnerabilities** (2026-12-07); CI runs lint/type/tests | `.github/workflows/ci.yml` |
| Privacy rights | Consent at sign-up, full JSON export, permanent deletion (password + "DELETE") | `account.py` |

## Accepted risks / follow-ups

- Account lockout can be triggered by someone who knows your email (max 15 min); a reset link still works.
- Logging out removes the cookie on that device; use "sign out everywhere" if a device is lost.
- DNS rebinding against a *custom* AI URL is mitigated by checks at use time, not fully prevented;
  preset providers are unaffected.
- No multi-factor authentication yet (recommended next step).
- Add `pip-audit` to CI and review dependencies before each release.
- A professional penetration test before opening registration to the public.
