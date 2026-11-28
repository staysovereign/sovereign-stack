from __future__ import annotations

import asyncio
import logging

import aiosqlite

from core import inbox
from core.db import get_db
from core.delivery_queue import DeliveryItem, delivery_queue
from delivery.formatter import format_sms
from delivery.gateway import send, startup_check
from delivery.quiet_hours import record_urgent_delivery, should_deliver

log = logging.getLogger("sovereign.delivery")


async def run() -> None:
    """
    Delivery worker. Runs as a background task for the lifetime of the process.
    Consumes DeliveryItems from the engine and either sends an SMS or holds at delivery.
    Also periodically drains messages held during quiet hours once quiet hours end.
    """
    log.info("Delivery worker started")
    await startup_check()
    async with get_db() as db:
        drain_task = asyncio.create_task(_drain_loop(db), name="delivery_drain")
        try:
            while True:
                item: DeliveryItem = await delivery_queue.get()
                try:
                    await _process(item, db)
                    # Sent, held for quiet hours, or held after a failed send —
                    # either way it's now recorded durably elsewhere.
                    await inbox.mark_done(str(item.message.id), db)
                except Exception:
                    # Left at stage 'delivery' in the inbox: retried on next start.
                    log.exception("Delivery error for message %s", item.message.id)
                finally:
                    delivery_queue.task_done()
        finally:
            drain_task.cancel()


async def _process(item: DeliveryItem, db: aiosqlite.Connection) -> None:
    message = item.message
    result = item.result

    # Look up Council name for this sender (may be None)
    council_row = await (
        await db.execute(
            "SELECT name FROM council WHERE platform = ? AND sender_id = ?",
            (message.platform.value, message.sender.id),
        )
    ).fetchone()
    council_name = council_row["name"] if council_row else None

    if not await should_deliver(message, db):
        log.debug("HELD@delivery (quiet hours) — [%s] %s", message.platform.value, message.sender.id)
        await _hold_at_delivery(item, db)
        return

    message = await _maybe_transcribe(message)
    sms_body = format_sms(message, result, council_name)
    send_result = await send(sms_body)
    record_urgent_delivery()

    await db.execute(
        "INSERT INTO delivery_log (message_id, sms_to, sms_body, gateway, success, error) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            str(message.id),
            "dumb_phone",  # never log the actual number in plaintext
            sms_body,
            send_result.gateway,
            int(send_result.success),
            send_result.error,
        ),
    )
    await db.commit()

    if send_result.success:
        log.info("SMS sent  [%s] %s", message.platform.value, message.sender.id)
        await _create_reply_session(message, sms_body, council_name, db)
    else:
        # Core guardrail: an urgent message that couldn't be delivered must not
        # vanish. It was PASSed, so it isn't in the Vault — hold it now so it
        # stays visible and recoverable instead of being silently dropped.
        if send_result.gateway == "off":
            log.info("SMS paused — holding urgent message in the Vault [%s] %s",
                     message.platform.value, message.sender.id)
            reason = "Urgent — SMS delivery is paused; kept in the Vault until a gateway is active"
        else:
            log.error("SMS FAILED [%s] %s: %s", message.platform.value, message.sender.id, send_result.error)
            reason = f"Urgent, but SMS delivery failed ({send_result.error}); kept here so it isn't lost"
        from engine.result import Decision, EngineResult
        from engine.vault import store
        await store(
            message,
            EngineResult(decision=Decision.HOLD, tier=result.tier, reason=reason),
            db,
        )


# An urgent voice note waits at most this long for its transcript before the
# SMS goes out without it. Measured on CPU (whisper small, 4 threads):
# ~0.7 s per second of audio, so notes longer than URGENT_MAX_AUDIO_SECS
# couldn't make it anyway — they're sent straight away instead of waiting.
URGENT_TRANSCRIBE_TIMEOUT = 30
URGENT_MAX_AUDIO_SECS = 40


async def _maybe_transcribe(message):
    from core.models.message import ContentType
    from voice import transcribe as tx

    if message.content.type != ContentType.VOICE or message.content.body or not tx.enabled():
        return message
    if (message.content.duration_seconds or 0) > URGENT_MAX_AUDIO_SECS:
        log.info("Urgent voice note is %ss — too long to transcribe before the SMS",
                 message.content.duration_seconds)
        return message
    import httpx
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            out = await asyncio.wait_for(
                tx.transcribe(message, client, timeout=URGENT_TRANSCRIBE_TIMEOUT),
                timeout=URGENT_TRANSCRIBE_TIMEOUT,
            )
    except asyncio.TimeoutError:
        log.warning("Urgent voice note not transcribed within %ss — sending without transcript",
                    URGENT_TRANSCRIBE_TIMEOUT)
        return message
    if out.status != "ok":
        log.warning("Urgent voice note not transcribed: %s", out.reason)
        return message
    return tx.with_transcript(message, out.text)


async def _create_reply_session(
    message, sms_body: str, council_name: str | None, db: aiosqlite.Connection
) -> None:
    from reply.session import platform_chat_id_for
    chat_id = platform_chat_id_for(message)
    await db.execute(
        """
        INSERT INTO reply_sessions
            (message_id, platform, sender_id, sender_name, platform_chat_id, sms_body, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, datetime('now', '+15 minutes'))
        """,
        (
            str(message.id),
            message.platform.value,
            message.sender.id,
            council_name or message.sender.name,
            chat_id,
            sms_body,
        ),
    )
    await db.commit()


async def _hold_at_delivery(item: DeliveryItem, db: aiosqlite.Connection) -> None:
    import json
    await db.execute(
        "INSERT OR IGNORE INTO delivery_held (message_id, message_json, result_json) VALUES (?, ?, ?)",
        (
            str(item.message.id),
            item.message.model_dump_json(),
            json.dumps({
                "decision": item.result.decision.value,
                "tier": item.result.tier.value,
                "decree_id": item.result.decree_id,
                "decree_name": item.result.decree_name,
                "reason": item.result.reason,
            }),
        ),
    )
    await db.commit()


async def _drain_loop(db: aiosqlite.Connection) -> None:
    """
    Every 60 seconds: check if quiet hours have ended and release any held messages.
    """
    from core.models.message import NormalizedMessage
    from engine.result import Decision, EngineResult, Tier
    import json

    while True:
        await asyncio.sleep(60)
        try:
            rows = await (
                await db.execute(
                    "SELECT id, message_id, message_json, result_json "
                    "FROM delivery_held WHERE released = 0"
                )
            ).fetchall()

            if not rows:
                continue

            # Re-check quiet hours with a dummy message (just need the time check)
            from core.models.message import NormalizedMessage
            first_msg = NormalizedMessage.model_validate_json(rows[0]["message_json"])
            if not await should_deliver(first_msg, db):
                continue  # still in quiet hours

            for row in rows:
                msg = NormalizedMessage.model_validate_json(row["message_json"])
                raw = json.loads(row["result_json"])
                result = EngineResult(
                    decision=Decision(raw["decision"]),
                    tier=Tier(raw["tier"]),
                    decree_id=raw.get("decree_id"),
                    decree_name=raw.get("decree_name"),
                    reason=raw.get("reason", ""),
                )
                item = DeliveryItem(message=msg, result=result)
                await _process(item, db)

                await db.execute(
                    "UPDATE delivery_held SET released = 1, released_at = datetime('now') WHERE id = ?",
                    (row["id"],),
                )
            await db.commit()

        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Drain loop error")
