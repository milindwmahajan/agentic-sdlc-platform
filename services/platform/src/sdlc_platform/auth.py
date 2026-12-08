"""Operator sessions. Only hashed credentials are persisted; shared tokens are not RBAC."""

import hashlib
import hmac
import os
import secrets
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .storage import connection

COOKIE = "sdlc_session"
actor = ContextVar("operator_actor", default=None)
router = APIRouter(prefix="/v1/auth")


def mode():
    value = os.environ.get("SDLC_AUTH_MODE", "local")
    if value not in {"local", "token"}:
        raise HTTPException(503, "Invalid authentication configuration")
    return value


def hashed(value):
    return hashlib.sha256(value.encode()).hexdigest()


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS operator_sessions (
        digest text PRIMARY KEY, csrf text NOT NULL, actor_label text NOT NULL,
        credential_digest text NOT NULL, expires_at timestamptz NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS operator_login_limits (
        bucket text PRIMARY KEY, attempts integer NOT NULL, until_at timestamptz NOT NULL)""")
    c.execute("INSERT INTO schema_versions VALUES (11) ON CONFLICT DO NOTHING")


def session(request):
    token = request.cookies.get(COOKIE, "")
    secret = os.environ.get("SDLC_OPERATOR_TOKEN", "")
    if not token or len(token) > 128 or not secret:
        return None
    with connection() as c:
        row = c.execute(
            "SELECT csrf,actor_label,credential_digest FROM operator_sessions WHERE digest=%s AND expires_at>now()",
            (hashed(token),),
        ).fetchone()
    if not row or not hmac.compare_digest(row[2], hashed(secret)):
        return None
    return {"csrf": row[0], "actor": {"label": row[1], "session": hashed(token)}}


@router.get("/status")
def status(request: Request):
    if mode() == "local":
        return {"mode": "local", "authenticated": True, "actor": {"label": "local-owner"}}
    value = session(request)
    return {"mode": "token", "authenticated": bool(value), **(value or {})}


class Login(BaseModel):
    token: str = Field(min_length=1, max_length=512)


@router.post("/session")
def login(body: Login, request: Request, response: Response):
    if mode() != "token":
        raise HTTPException(409, "Operator sign-in is disabled in local mode")
    secret = os.environ.get("SDLC_OPERATOR_TOKEN", "")
    # Global rate limit: proxy-provided addresses cannot evade the limit.
    with connection() as c:
        row = c.execute("""INSERT INTO operator_login_limits VALUES ('login',1,now()+interval '1 minute')
            ON CONFLICT(bucket) DO UPDATE SET
            attempts=CASE WHEN operator_login_limits.until_at<now() THEN 1 ELSE operator_login_limits.attempts+1 END,
            until_at=CASE WHEN operator_login_limits.until_at<now() THEN now()+interval '1 minute' ELSE operator_login_limits.until_at END
            RETURNING attempts""").fetchone()
    if row[0] > 20:
        raise HTTPException(429, "Too many sign-in attempts; retry in one minute")
    if not secret or not hmac.compare_digest(body.token.encode(), secret.encode()):
        raise HTTPException(401, "Invalid operator token")
    secure = os.environ.get("SDLC_COOKIE_SECURE", "true").lower() != "false"
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    label = os.environ.get("SDLC_OPERATOR_LABEL", "operator")[:120]
    with connection() as c:
        c.execute(
            "DELETE FROM operator_sessions WHERE expires_at<=now() OR digest=%s",
            (hashed(request.cookies.get(COOKIE, "")),),
        )
        c.execute(
            "INSERT INTO operator_sessions VALUES (%s,%s,%s,%s,%s)",
            (hashed(token), csrf, label, hashed(secret), datetime.now(UTC) + timedelta(hours=8)),
        )
    response.set_cookie(
        COOKIE, token, max_age=28800, httponly=True, secure=secure, samesite="strict", path="/"
    )
    return {
        "mode": "token",
        "authenticated": True,
        "csrf": csrf,
        "actor": {"label": label, "session": hashed(token)},
    }


@router.delete("/session")
def logout(request: Request, response: Response):
    with connection() as c:
        c.execute("DELETE FROM operator_sessions WHERE digest=%s", (hashed(request.cookies.get(COOKIE, "")),))
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")
    return {"authenticated": False}
