"""Dashboard authentication: a single password (set via the UI), stored hashed.

- Password is hashed with PBKDF2-HMAC-SHA256 (stdlib, no extra deps).
- Sessions are opaque bearer tokens; only their SHA-256 is stored (table
  `auth_sessions`). They survive restarts, expire after SESSION_TTL_DAYS, and
  are all revoked on password change.
- Failed logins are rate-limited per client IP (MAX_FAILURES per window, then
  a temporary lockout).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

import aiosqlite

_ALGO = "pbkdf2_sha256"
_ITERATIONS = 200_000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return f"{_ALGO}${_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algo, iters, salt_hex, hash_hex = stored.split("$")
        if algo != _ALGO:
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


# ── Session tokens (persisted, hashed, expiring) ───────────────────────────
SESSION_TTL_DAYS = 30


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def issue_token(db: aiosqlite.Connection) -> str:
    token = secrets.token_urlsafe(32)
    await db.execute(
        "INSERT INTO auth_sessions (token_hash, expires_at) VALUES (?, datetime('now', ?))",
        (_hash_token(token), f"+{SESSION_TTL_DAYS} days"),
    )
    await db.execute("DELETE FROM auth_sessions WHERE expires_at <= datetime('now')")
    await db.commit()
    return token


async def check_token(db: aiosqlite.Connection, token: str | None) -> bool:
    if not token:
        return False
    row = await (
        await db.execute(
            "SELECT 1 FROM auth_sessions WHERE token_hash = ? AND expires_at > datetime('now')",
            (_hash_token(token),),
        )
    ).fetchone()
    return row is not None


async def revoke_token(db: aiosqlite.Connection, token: str | None) -> None:
    if token:
        await db.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (_hash_token(token),))
        await db.commit()


async def revoke_all(db: aiosqlite.Connection) -> None:
    await db.execute("DELETE FROM auth_sessions")
    await db.commit()


# ── Login rate limiting (in-memory, per client IP) ──────────────────────────
MAX_FAILURES = 5
FAILURE_WINDOW_SECS = 15 * 60
LOCKOUT_SECS = 15 * 60

_failures: dict[str, list[float]] = {}
_locked_until: dict[str, float] = {}


def lockout_remaining(client: str, now: float | None = None) -> int:
    """Seconds this client must wait before trying again (0 = not locked)."""
    now = time.monotonic() if now is None else now
    until = _locked_until.get(client, 0.0)
    if until <= now:
        _locked_until.pop(client, None)
        return 0
    return int(until - now) + 1


def record_failure(client: str, now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    recent = [t for t in _failures.get(client, []) if now - t < FAILURE_WINDOW_SECS]
    recent.append(now)
    if len(recent) >= MAX_FAILURES:
        _locked_until[client] = now + LOCKOUT_SECS
        recent = []
    _failures[client] = recent


def record_success(client: str) -> None:
    _failures.pop(client, None)
    _locked_until.pop(client, None)


def reset_rate_limits() -> None:
    _failures.clear()
    _locked_until.clear()


def bearer_from_header(authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


# ── Password hash storage (single-row `auth` table) ──────────────────────────
async def get_password_hash(db: aiosqlite.Connection) -> str | None:
    row = await (await db.execute("SELECT password_hash FROM auth WHERE id = 1")).fetchone()
    return row["password_hash"] if row else None


async def set_password_hash(db: aiosqlite.Connection, password_hash: str) -> None:
    await db.execute(
        "INSERT INTO auth (id, password_hash, updated_at) VALUES (1, ?, datetime('now')) "
        "ON CONFLICT(id) DO UPDATE SET password_hash = excluded.password_hash, "
        "updated_at = excluded.updated_at",
        (password_hash,),
    )
    await db.commit()
