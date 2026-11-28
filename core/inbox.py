"""Durable inbox backing the in-memory engine/delivery queues.

The asyncio queues are fast but vanish on restart. Every message is written to
the `inbox` table before /ingest acknowledges it, and only marked 'done' once
it has been held in the Vault or handed to the SMS gateway. On startup,
anything not 'done' is re-enqueued — a crash may re-evaluate a message (a
duplicate Chronicle row, at worst a repeated SMS) but never loses one.
"""
from __future__ import annotations

import json
import logging

import aiosqlite

from core.models.message import NormalizedMessage
from engine.result import Decision, EngineResult, Tier

log = logging.getLogger("sovereign.inbox")

# How long finished rows are kept around for de-duplicating late retries.
RETENTION_DAYS = 7


def dedup_key(message: NormalizedMessage) -> str:
    """Stable key for 'the same message arriving twice' (webhook retries,
    connector re-sync after a restart). Uses the platform's own id when the
    connector provides one; otherwise falls back to Sovereign's message id,
    which still catches a connector re-POSTing the same envelope."""
    md = message.metadata or {}
    platform = message.platform.value
    native = (
        md.get("source_id")
        or md.get("event_id")                                   # Matrix (WhatsApp/Instagram)
        or md.get("message_sid")                                # Twilio
        or (f"{md['chat_id']}:{md['message_id']}"               # Telegram
            if md.get("chat_id") and md.get("message_id") else None)
        or md.get("message_id")                                 # email Message-ID, InfiniReach
    )
    return f"{platform}:{native}" if native else f"id:{message.id}"


async def accept(message: NormalizedMessage, db: aiosqlite.Connection) -> bool:
    """Persist a new message. Returns False if it's a duplicate."""
    cur = await db.execute(
        "INSERT OR IGNORE INTO inbox (message_id, dedup_key, message_json) VALUES (?, ?, ?)",
        (str(message.id), dedup_key(message), message.model_dump_json()),
    )
    await db.commit()
    return cur.rowcount == 1


def _result_to_json(result: EngineResult) -> str:
    return json.dumps({
        "decision": result.decision.value,
        "tier": result.tier.value,
        "decree_id": result.decree_id,
        "decree_name": result.decree_name,
        "reason": result.reason,
    })


def result_from_json(raw: str) -> EngineResult:
    d = json.loads(raw)
    return EngineResult(
        decision=Decision(d["decision"]),
        tier=Tier(d["tier"]),
        decree_id=d.get("decree_id"),
        decree_name=d.get("decree_name"),
        reason=d.get("reason", ""),
    )


async def mark_delivery(message_id: str, result: EngineResult, db: aiosqlite.Connection) -> None:
    await db.execute(
        "UPDATE inbox SET stage = 'delivery', result_json = ?, updated_at = datetime('now') "
        "WHERE message_id = ?",
        (_result_to_json(result), message_id),
    )
    await db.commit()


async def mark_done(message_id: str, db: aiosqlite.Connection) -> None:
    await db.execute(
        "UPDATE inbox SET stage = 'done', updated_at = datetime('now') WHERE message_id = ?",
        (message_id,),
    )
    await db.commit()


async def pending(db: aiosqlite.Connection) -> tuple[list[NormalizedMessage], list[tuple[NormalizedMessage, EngineResult]]]:
    """Unfinished work left over from a previous run: (awaiting engine, awaiting delivery)."""
    rows = await (
        await db.execute(
            "SELECT message_json, stage, result_json FROM inbox "
            "WHERE stage != 'done' ORDER BY received_at"
        )
    ).fetchall()
    to_engine: list[NormalizedMessage] = []
    to_delivery: list[tuple[NormalizedMessage, EngineResult]] = []
    for r in rows:
        msg = NormalizedMessage.model_validate_json(r["message_json"])
        if r["stage"] == "delivery" and r["result_json"]:
            to_delivery.append((msg, result_from_json(r["result_json"])))
        else:
            to_engine.append(msg)
    return to_engine, to_delivery


async def prune(db: aiosqlite.Connection) -> None:
    await db.execute(
        "DELETE FROM inbox WHERE stage = 'done' AND updated_at < datetime('now', ?)",
        (f"-{RETENTION_DAYS} days",),
    )
    await db.commit()
