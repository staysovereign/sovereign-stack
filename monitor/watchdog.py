"""Watchdog: runs monitor.checks periodically and texts the dumb phone when
something that would silently stop messages has been broken for a while —
e.g. WhatsApp logging the bridge out, which otherwise just looks like a
quiet day.

Rules (per check):
- A failure must persist FAIL_THRESHOLD consecutive runs before alerting,
  so container restarts and brief reconnects don't page you.
- Alerts respect quiet hours: they're deferred, not dropped.
- While still broken, the alert is repeated every REMIND_HOURS.
- When it recovers after an alert, a short "back online" SMS is sent.
State lives in the `health_state` table, so a core restart doesn't re-alert.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone

import aiosqlite
import httpx

from core.db import get_db
from monitor.checks import CheckResult, configured_checks

log = logging.getLogger("sovereign.monitor")


class _QuietProbes(logging.Filter):
    """httpx logs every request at INFO; drop the watchdog's own periodic
    probes (thousands a day) but keep everything else, e.g. Claude calls."""

    _MARKERS = ("/_matrix/provision/v3/whoami", ":8008/health", ":9000/health")

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        return not any(m in msg for m in self._MARKERS)


logging.getLogger("httpx").addFilter(_QuietProbes())

CHECK_INTERVAL_SECS = int(os.environ.get("HEALTH_CHECK_INTERVAL_SECS", "120"))
FAIL_THRESHOLD = 3            # × CHECK_INTERVAL ≈ 6 minutes of continuous failure
REMIND_HOURS = 24
STARTUP_GRACE_SECS = 90       # let the bridges come up before the first check


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


async def _can_notify(db: aiosqlite.Connection) -> bool:
    from delivery.quiet_hours import in_quiet_window
    return not await in_quiet_window(db)


async def _send(text: str, check_name: str, db: aiosqlite.Connection) -> bool:
    """Send a health notice and record it in delivery_log like any other SMS
    (which also feeds the passive SMS-gateway check)."""
    from delivery.gateway import send
    from reply.sms_text import sanitize_for_sms
    body = sanitize_for_sms(text)[:160]
    result = await send(body)
    await db.execute(
        "INSERT INTO delivery_log (message_id, sms_to, sms_body, gateway, success, error) "
        "VALUES (?, 'dumb_phone', ?, ?, ?, ?)",
        (f"health:{check_name}", body, result.gateway, int(result.success), result.error),
    )
    await db.commit()
    return result.success


def _since_hhmm(since: str | None) -> str:
    return since[11:16] + " UTC" if since else "recently"


async def evaluate(result: CheckResult, db: aiosqlite.Connection) -> str | None:
    """Update state for one check result. Returns the SMS to send, if any
    (the caller sends it and calls mark_notified on success)."""
    row = await (
        await db.execute("SELECT * FROM health_state WHERE name = ?", (result.name,))
    ).fetchone()
    if row is None:
        await db.execute(
            "INSERT INTO health_state (name, label, ok, fail_count, detail, checked_at) VALUES (?, ?, 1, 0, '', ?)",
            (result.name, result.label, _now()),
        )
        row = await (await db.execute("SELECT * FROM health_state WHERE name = ?", (result.name,))).fetchone()

    if result.ok:
        if row["alerted"]:
            # Keep the 'alerted' flag until the recovery notice actually goes out.
            await db.execute(
                "UPDATE health_state SET ok = 1, fail_count = 0, detail = '', checked_at = ? WHERE name = ?",
                (_now(), result.name),
            )
            await db.commit()
            return f"SOVEREIGN: {result.label} back online (was down since {_since_hhmm(row['since'])})."
        await db.execute(
            "UPDATE health_state SET ok = 1, fail_count = 0, since = NULL, detail = '', checked_at = ? WHERE name = ?",
            (_now(), result.name),
        )
        await db.commit()
        return None

    fail_count = row["fail_count"] + 1
    since = row["since"] or _now()
    await db.execute(
        "UPDATE health_state SET ok = 0, fail_count = ?, since = ?, detail = ?, checked_at = ? WHERE name = ?",
        (fail_count, since, result.detail, _now(), result.name),
    )
    await db.commit()
    log.warning("Health check %s failing (%d): %s", result.name, fail_count, result.detail)

    if fail_count < FAIL_THRESHOLD:
        return None
    if row["alerted"] and row["last_alert_at"]:
        due = await (
            await db.execute(
                "SELECT datetime(?, ?) <= datetime('now')", (row["last_alert_at"], f"+{REMIND_HOURS} hours")
            )
        ).fetchone()
        if not due[0]:
            return None
    if result.name == "sms":
        # Can only arrive once the gateway works again, so phrase it as a recap.
        return (f"SOVEREIGN: SMS gateway was failing since {_since_hhmm(since)}. "
                f"Urgent msgs were kept in the Vault - send 'list'.")
    return f"SOVEREIGN ALERT: {result.label} down since {_since_hhmm(since)} - {result.detail}"


async def mark_notified(result: CheckResult, db: aiosqlite.Connection) -> None:
    if result.ok or result.name == "sms":
        # Recovered — or, for the SMS gateway, the notice itself just got
        # through, which proves it's working: reset without a 2nd "back online" SMS.
        await db.execute(
            "UPDATE health_state SET ok = 1, fail_count = 0, alerted = 0, since = NULL, "
            "last_alert_at = NULL, detail = '' WHERE name = ?",
            (result.name,),
        )
    else:
        await db.execute(
            "UPDATE health_state SET alerted = 1, last_alert_at = ? WHERE name = ?",
            (_now(), result.name),
        )
    await db.commit()


async def run_once(db: aiosqlite.Connection, client: httpx.AsyncClient) -> None:
    for check in configured_checks():
        try:
            result = await check.run(client, db)
        except Exception as exc:  # a broken check must not kill the watchdog
            log.exception("Health check %s crashed", check.name)
            result = CheckResult(check.name, check.label, False, f"check error ({type(exc).__name__})")

        message = await evaluate(result, db)
        if message and await _can_notify(db):
            if await _send(message, result.name, db):
                await mark_notified(result, db)
                log.info("Health notice sent: %s", message)
            else:
                log.error("Health notice could not be sent (will retry): %s", message)


async def run() -> None:
    log.info("Health watchdog started (every %ss)", CHECK_INTERVAL_SECS)
    await asyncio.sleep(STARTUP_GRACE_SECS)
    async with get_db() as db, httpx.AsyncClient(timeout=10) as client:
        while True:
            try:
                await run_once(db, client)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Health watchdog loop error")
            await asyncio.sleep(CHECK_INTERVAL_SECS)


async def summary(db: aiosqlite.Connection) -> str | None:
    """One-line status for the 'status' SMS, e.g. 'Links: WhatsApp DOWN, rest ok'."""
    rows = await (await db.execute("SELECT label, ok FROM health_state ORDER BY name")).fetchall()
    if not rows:
        return None
    down = [r["label"] for r in rows if not r["ok"]]
    if not down:
        return "Links: all ok"
    return "Links: " + ", ".join(f"{d} DOWN" for d in down)
