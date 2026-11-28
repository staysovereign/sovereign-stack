"""Health checks for the parts of the stack whose silent failure means missed
messages: the Matrix homeserver, each mautrix bridge's login, and the SMS
gateway. Each check returns a CheckResult; monitor.watchdog decides when a
failure has lasted long enough to text the user about it.
"""
from __future__ import annotations

import os
import urllib.parse
from dataclasses import dataclass
from typing import Awaitable, Callable

import aiosqlite
import httpx

# bridgev2 login states (mautrix bridge_state).
_OK_STATES = {"CONNECTED", "BACKFILLING"}


@dataclass
class CheckResult:
    name: str          # stable id, e.g. "bridge:whatsapp"
    label: str         # short human label for SMS, e.g. "WhatsApp"
    ok: bool
    detail: str = ""   # why it failed (short, SMS-safe)


@dataclass
class Check:
    name: str
    label: str
    run: Callable[[httpx.AsyncClient, aiosqlite.Connection], Awaitable[CheckResult]]


def _bridge_check(name: str, label: str, url: str, secret: str, user_id: str) -> Check:
    async def run(client: httpx.AsyncClient, db: aiosqlite.Connection) -> CheckResult:
        endpoint = f"{url.rstrip('/')}/_matrix/provision/v3/whoami?user_id={urllib.parse.quote(user_id)}"
        try:
            r = await client.get(endpoint, headers={"Authorization": f"Bearer {secret}"})
        except httpx.HTTPError as exc:
            return CheckResult(name, label, False, f"bridge unreachable ({type(exc).__name__})")
        if r.status_code != 200:
            return CheckResult(name, label, False, f"bridge API HTTP {r.status_code}")
        logins = r.json().get("logins") or []
        if not logins:
            return CheckResult(name, label, False, "not logged in")
        bad = [l.get("state_event", "UNKNOWN") for l in logins if l.get("state_event") not in _OK_STATES]
        if bad:
            return CheckResult(name, label, False, ", ".join(sorted(set(bad))))
        return CheckResult(name, label, True)

    return Check(name, label, run)


def _synapse_check(url: str) -> Check:
    async def run(client: httpx.AsyncClient, db: aiosqlite.Connection) -> CheckResult:
        try:
            r = await client.get(f"{url.rstrip('/')}/health")
        except httpx.HTTPError as exc:
            return CheckResult("matrix", "Matrix server", False, f"unreachable ({type(exc).__name__})")
        if r.status_code != 200:
            return CheckResult("matrix", "Matrix server", False, f"HTTP {r.status_code}")
        return CheckResult("matrix", "Matrix server", True)

    return Check("matrix", "Matrix server", run)


def _transcriber_check(url: str) -> Check:
    async def run(client: httpx.AsyncClient, db: aiosqlite.Connection) -> CheckResult:
        try:
            r = await client.get(f"{url.rstrip('/')}/health")
        except httpx.HTTPError as exc:
            return CheckResult("transcriber", "Voice transcription", False, f"unreachable ({type(exc).__name__})")
        if r.status_code != 200:
            return CheckResult("transcriber", "Voice transcription", False, f"HTTP {r.status_code}")
        return CheckResult("transcriber", "Voice transcription", True)

    return Check("transcriber", "Voice transcription", run)


# How many of the most recent SMS sends must all have failed to call the
# gateway "down". One failure can be a blip; several in a row is a pattern.
SMS_FAILURE_RUN = 3


async def _sms_gateway(client: httpx.AsyncClient, db: aiosqlite.Connection) -> CheckResult:
    """Passive: looks at the last few real send attempts. (The alert itself goes
    out by SMS, so it can only arrive once the gateway works again — at which
    point it doubles as a 'this was down, check the Vault' notice.)"""
    rows = await (
        await db.execute(
            "SELECT success, error FROM delivery_log "
            "WHERE gateway NOT IN ('off', 'none') AND sent_at > datetime('now', '-1 day') "
            "ORDER BY id DESC LIMIT ?",
            (SMS_FAILURE_RUN,),
        )
    ).fetchall()
    if len(rows) == SMS_FAILURE_RUN and all(not r["success"] for r in rows):
        err = (rows[0]["error"] or "send failed")[:60]
        return CheckResult("sms", "SMS gateway", False, f"last {SMS_FAILURE_RUN} sends failed: {err}")
    return CheckResult("sms", "SMS gateway", True)


BACKUP_MAX_AGE_HOURS = 48


async def _backups(client: httpx.AsyncClient, db: aiosqlite.Connection) -> CheckResult:
    """Backups write `last_backup_at` (scripts/backup_tool.py). Only checked
    once a backup has ever run, so installs without backups don't nag."""
    row = await (
        await db.execute(
            "SELECT value, value < datetime('now', ?) AS stale FROM settings WHERE key = 'last_backup_at'",
            (f"-{BACKUP_MAX_AGE_HOURS} hours",),
        )
    ).fetchone()
    if row is None or not row["stale"]:
        return CheckResult("backup", "Backups", True)
    return CheckResult("backup", "Backups", False, f"last good backup {row['value'][:16]} UTC")


def configured_checks() -> list[Check]:
    """Checks enabled by the current environment. Bridges are only checked when
    their provisioning secret is set (it's in each bridge's config.yaml)."""
    checks: list[Check] = []
    user_id = os.environ.get("MATRIX_USER_ID", "")
    hs = os.environ.get("MATRIX_HOMESERVER_URL", "")
    if hs:
        checks.append(_synapse_check(hs))

    bridges = [
        ("bridge:whatsapp", "WhatsApp", "WHATSAPP", "http://mautrix:29318"),
        ("bridge:instagram", "Instagram", "INSTAGRAM", "http://mautrix-meta:29319"),
    ]
    for name, label, prefix, default_url in bridges:
        secret = os.environ.get(f"{prefix}_PROVISIONING_SECRET", "")
        if secret and user_id:
            url = os.environ.get(f"{prefix}_PROVISIONING_URL", default_url)
            checks.append(_bridge_check(name, label, url, secret, user_id))

    tr = os.environ.get("TRANSCRIBER_URL", "")
    if tr:
        checks.append(_transcriber_check(tr))

    checks.append(Check("sms", "SMS gateway", _sms_gateway))
    checks.append(Check("backup", "Backups", _backups))
    return checks
