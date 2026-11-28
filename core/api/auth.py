from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel

from core import auth
from core.db import get_db

router = APIRouter(prefix="/api/auth", tags=["auth"])

_MIN_LEN = 6


class PasswordIn(BaseModel):
    password: str


class ChangeIn(BaseModel):
    current_password: str
    new_password: str


def _client_id(request: Request) -> str:
    # Behind nginx the TCP peer is always the proxy; it forwards the real IP.
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")


def _check_lockout(client: str) -> None:
    wait = auth.lockout_remaining(client)
    if wait:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many failed attempts. Try again in {max(1, wait // 60)} minute(s).",
            headers={"Retry-After": str(wait)},
        )


@router.get("/status")
async def status_(authorization: str | None = Header(default=None)):
    """Unauthenticated: tells the UI whether a password is set and whether this
    client's token is currently valid — so it can show Setup, Login, or the app."""
    token = auth.bearer_from_header(authorization)
    async with get_db() as db:
        configured = bool(await auth.get_password_hash(db))
        authenticated = await auth.check_token(db, token)
    return {"configured": configured, "authenticated": authenticated}


@router.post("/setup")
async def setup(body: PasswordIn):
    """First-run: set the password. Only allowed when none is configured yet."""
    async with get_db() as db:
        if await auth.get_password_hash(db):
            raise HTTPException(status.HTTP_409_CONFLICT, "Password already set")
        if len(body.password) < _MIN_LEN:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Password must be at least {_MIN_LEN} characters")
        await auth.set_password_hash(db, auth.hash_password(body.password))
        return {"token": await auth.issue_token(db)}


@router.post("/login")
async def login(body: PasswordIn, request: Request):
    client = _client_id(request)
    _check_lockout(client)
    async with get_db() as db:
        stored = await auth.get_password_hash(db)
        if not auth.verify_password(body.password, stored):
            auth.record_failure(client)
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid password")
        auth.record_success(client)
        return {"token": await auth.issue_token(db)}


@router.post("/change")
async def change(body: ChangeIn, request: Request, authorization: str | None = Header(default=None)):
    client = _client_id(request)
    _check_lockout(client)
    async with get_db() as db:
        if not await auth.check_token(db, auth.bearer_from_header(authorization)):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
        stored = await auth.get_password_hash(db)
        if not auth.verify_password(body.current_password, stored):
            auth.record_failure(client)
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")
        if len(body.new_password) < _MIN_LEN:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Password must be at least {_MIN_LEN} characters")
        await auth.set_password_hash(db, auth.hash_password(body.new_password))
        await auth.revoke_all(db)  # invalidate every existing session…
        return {"token": await auth.issue_token(db)}  # …but keep this client signed in


@router.post("/logout")
async def logout(authorization: str | None = Header(default=None)):
    async with get_db() as db:
        await auth.revoke_token(db, auth.bearer_from_header(authorization))
    return {"status": "ok"}
