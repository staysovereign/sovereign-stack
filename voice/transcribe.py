"""Fetch a voice note's audio and transcribe it with the local transcriber
service (transcriber/app.py, faster-whisper). Audio is downloaded from where
the connector left it — Synapse for WhatsApp/Instagram (mxc://), the Telegram
Bot API for Telegram (file_id) — and never sent anywhere but the local service.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass

import httpx

from core.models.message import ContentType, NormalizedMessage, Platform

log = logging.getLogger("sovereign.voice")

NO_SPEECH = "(no speech detected)"


def enabled() -> bool:
    return bool(os.environ.get("TRANSCRIBER_URL"))


@dataclass
class Outcome:
    status: str          # "ok" | "retry" (transient: service down/loading) | "fail" (permanent)
    text: str | None = None
    reason: str = ""


async def _fetch_matrix(mxc: str, client: httpx.AsyncClient) -> bytes:
    server_media = mxc.removeprefix("mxc://")
    hs = os.environ["MATRIX_HOMESERVER_URL"].rstrip("/")
    r = await client.get(
        f"{hs}/_matrix/client/v1/media/download/{server_media}",
        headers={"Authorization": f"Bearer {os.environ['MATRIX_ACCESS_TOKEN']}"},
    )
    r.raise_for_status()
    return r.content


async def _fetch_telegram(file_id: str, client: httpx.AsyncClient) -> bytes:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    r = await client.get(f"https://api.telegram.org/bot{token}/getFile", params={"file_id": file_id})
    r.raise_for_status()
    path = r.json()["result"]["file_path"]
    r = await client.get(f"https://api.telegram.org/file/bot{token}/{path}")
    r.raise_for_status()
    return r.content


async def fetch_audio(message: NormalizedMessage, client: httpx.AsyncClient) -> bytes:
    url = message.content.media_url or ""
    if url.startswith("mxc://"):
        return await _fetch_matrix(url, client)
    if message.platform == Platform.TELEGRAM and url:
        return await _fetch_telegram(url, client)
    raise ValueError(f"don't know how to fetch audio for {message.platform.value}: {url[:20]!r}")


async def transcribe(message: NormalizedMessage, client: httpx.AsyncClient, *, timeout: float) -> Outcome:
    if message.content.type != ContentType.VOICE or not message.content.media_url:
        return Outcome("fail", reason="not a voice note with media")
    try:
        audio = await fetch_audio(message, client)
    except (httpx.HTTPStatusError, ValueError, KeyError) as exc:
        return Outcome("fail", reason=f"fetch failed: {exc}"[:200])
    except httpx.HTTPError as exc:
        return Outcome("retry", reason=f"fetch error: {type(exc).__name__}")

    base = os.environ["TRANSCRIBER_URL"].rstrip("/")
    params = {}
    if lang := os.environ.get("WHISPER_LANGUAGE"):
        params["language"] = lang
    try:
        r = await client.post(
            f"{base}/transcribe", content=audio, params=params or None,
            headers={"Content-Type": "application/octet-stream"}, timeout=timeout,
        )
    except httpx.HTTPError as exc:
        return Outcome("retry", reason=f"transcriber unreachable: {type(exc).__name__}")
    if r.status_code == 503:
        return Outcome("retry", reason="transcriber still loading its model")
    if r.status_code >= 500:
        # Transcriber-side error (not the audio's fault) — don't give up on the note.
        return Outcome("retry", reason=f"transcriber error HTTP {r.status_code}")
    if r.status_code != 200:
        return Outcome("fail", reason=f"transcriber HTTP {r.status_code}")
    text = (r.json().get("text") or "").strip()
    return Outcome("ok", text=text or NO_SPEECH)


def with_transcript(message: NormalizedMessage, text: str) -> NormalizedMessage:
    """Copy of the message with the transcript as its text body."""
    content = message.content.model_copy(update={"body": text})
    return message.model_copy(update={"content": content})
