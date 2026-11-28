"""Background transcription of voice notes held in the Vault, so 'read N',
the dashboard and the 'ask' context show what was said.

needs_transcription: 1 = pending, 0 = done (transcript in message_json's
content.body), 2 = gave up after MAX_ATTEMPTS permanent failures.
Transient problems (transcriber down or still loading) don't count as attempts.
"""
from __future__ import annotations

import asyncio
import logging
from collections import Counter

import aiosqlite
import httpx

from core.db import get_db
from core.models.message import NormalizedMessage
from voice import transcribe as tx

log = logging.getLogger("sovereign.voice.worker")

BATCH = 5
IDLE_SECS = 60
MAX_ATTEMPTS = 3
PER_NOTE_TIMEOUT = 300   # long notes on CPU can take a while; this isn't urgent

_attempts: Counter[int] = Counter()


async def run_once(db: aiosqlite.Connection, client: httpx.AsyncClient) -> int:
    """Transcribe up to BATCH pending notes (newest first). Returns how many were handled."""
    rows = await (
        await db.execute(
            "SELECT id, message_json FROM vault WHERE needs_transcription = 1 "
            "ORDER BY held_at DESC LIMIT ?",
            (BATCH,),
        )
    ).fetchall()
    handled = 0
    for row in rows:
        msg = NormalizedMessage.model_validate_json(row["message_json"])
        out = await tx.transcribe(msg, client, timeout=PER_NOTE_TIMEOUT)
        if out.status == "retry":
            log.info("Transcription deferred: %s", out.reason)
            break  # service problem — no point trying the rest now
        if out.status == "ok":
            await db.execute(
                "UPDATE vault SET message_json = ?, needs_transcription = 0 WHERE id = ?",
                (tx.with_transcript(msg, out.text).model_dump_json(), row["id"]),
            )
            _attempts.pop(row["id"], None)
            log.info("Transcribed vault item %s (%d chars)", row["id"], len(out.text))
        else:
            _attempts[row["id"]] += 1
            log.warning("Transcription of vault item %s failed (%d/%d): %s",
                        row["id"], _attempts[row["id"]], MAX_ATTEMPTS, out.reason)
            if _attempts[row["id"]] >= MAX_ATTEMPTS:
                await db.execute("UPDATE vault SET needs_transcription = 2 WHERE id = ?", (row["id"],))
                _attempts.pop(row["id"], None)
        await db.commit()
        handled += 1
    return handled


async def run() -> None:
    if not tx.enabled():
        log.info("TRANSCRIBER_URL not set — voice notes won't be transcribed")
        return
    log.info("Voice transcription worker started")
    await asyncio.sleep(30)  # let the transcriber load its model
    async with get_db() as db, httpx.AsyncClient(timeout=30) as client:
        while True:
            try:
                n = await run_once(db, client)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Transcription worker error")
                n = 0
            await asyncio.sleep(5 if n == BATCH else IDLE_SECS)
