import json

import httpx
import pytest

from core.models.message import ContentType
from delivery.formatter import format_sms
from engine.result import Decision, EngineResult, Tier
from voice import transcribe as tx
from voice import worker


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("TRANSCRIBER_URL", "http://transcriber:9000")
    monkeypatch.setenv("MATRIX_HOMESERVER_URL", "http://synapse:8008")
    monkeypatch.setenv("MATRIX_ACCESS_TOKEN", "tok")
    monkeypatch.delenv("WHISPER_LANGUAGE", raising=False)
    worker._attempts.clear()


def voice(make_message, media="mxc://sovereign.local/abc", platform="whatsapp"):
    m = make_message(platform)
    return m.model_copy(update={"content": m.content.model_copy(
        update={"type": ContentType.VOICE, "body": None, "media_url": media, "duration_seconds": 12})})


def server(transcript="hola, llego en cinco", status=200, seen=None):
    def handler(req):
        if seen is not None:
            seen.append(req)
        if req.url.host == "synapse":
            assert req.url.path == "/_matrix/client/v1/media/download/sovereign.local/abc"
            assert req.headers["authorization"] == "Bearer tok"
            return httpx.Response(200, content=b"OggS...")
        if req.url.path == "/transcribe":
            assert req.content == b"OggS..."
            if status != 200:
                return httpx.Response(status)
            return httpx.Response(200, json={"text": transcript, "language": "es", "duration": 12})
        return httpx.Response(404)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_transcribe_matrix_voice(make_message):
    async with server() as c:
        out = await tx.transcribe(voice(make_message), c, timeout=5)
    assert (out.status, out.text) == ("ok", "hola, llego en cinco")


async def test_silence_and_errors(make_message):
    async with server(transcript="  ") as c:
        assert (await tx.transcribe(voice(make_message), c, timeout=5)).text == tx.NO_SPEECH
    async with server(status=503) as c:
        assert (await tx.transcribe(voice(make_message), c, timeout=5)).status == "retry"
    async with server(status=500) as c:   # transcriber bug ≠ bad audio: keep the note
        assert (await tx.transcribe(voice(make_message), c, timeout=5)).status == "retry"
    async with server(status=422) as c:
        assert (await tx.transcribe(voice(make_message), c, timeout=5)).status == "fail"
    async with server() as c:
        out = await tx.transcribe(voice(make_message, media="https://elsewhere/x"), c, timeout=5)
        assert out.status == "fail"


def test_sms_shows_transcript_gsm_safe(make_message):
    msg = tx.with_transcript(voice(make_message), "Llegó tarde, ¿qué pasó?")
    res = EngineResult(decision=Decision.PASS, tier=Tier.COUNCIL)
    sms = format_sms(msg, res, "Ana")
    assert sms == "[WA] Ana: Voice 12s: Llego tarde, que paso?"
    sms.encode("ascii")
    # Without a transcript the old format stays.
    assert "Voice note (12s)" in format_sms(voice(make_message), res, "Ana")


async def _hold(db, msg):
    await db.execute(
        "INSERT INTO vault (message_id, message_json, needs_transcription) VALUES (?, ?, 1)",
        (str(msg.id), msg.model_dump_json()),
    )
    await db.commit()


async def test_worker_writes_transcript_into_vault(db, make_message):
    m = voice(make_message)
    await _hold(db, m)
    async with server() as c:
        assert await worker.run_once(db, c) == 1
    row = await (await db.execute("SELECT message_json, needs_transcription FROM vault")).fetchone()
    assert row["needs_transcription"] == 0
    assert json.loads(row["message_json"])["content"]["body"] == "hola, llego en cinco"
    async with server() as c:
        assert await worker.run_once(db, c) == 0      # nothing pending any more


async def test_worker_retry_doesnt_burn_attempts_but_failures_do(db, make_message):
    await _hold(db, voice(make_message))
    for _ in range(5):
        async with server(status=503) as c:
            await worker.run_once(db, c)
    assert (await (await db.execute("SELECT needs_transcription FROM vault")).fetchone())[0] == 1
    for _ in range(worker.MAX_ATTEMPTS):
        async with server(status=422) as c:
            await worker.run_once(db, c)
    assert (await (await db.execute("SELECT needs_transcription FROM vault")).fetchone())[0] == 2


async def test_urgent_voice_gets_transcript_before_sms(make_message, monkeypatch):
    from delivery import worker as dworker

    async def fake(message, client, *, timeout):
        return tx.Outcome("ok", text="ven ya")

    monkeypatch.setattr(tx, "transcribe", fake)
    out = await dworker._maybe_transcribe(voice(make_message))
    assert out.content.body == "ven ya"


async def test_urgent_voice_times_out_gracefully(make_message, monkeypatch):
    import asyncio
    from delivery import worker as dworker

    async def slow(message, client, *, timeout):
        await asyncio.sleep(10)

    monkeypatch.setattr(tx, "transcribe", slow)
    monkeypatch.setattr(dworker, "URGENT_TRANSCRIBE_TIMEOUT", 0.05)
    m = voice(make_message)
    assert (await dworker._maybe_transcribe(m)).content.body is None


async def test_long_urgent_voice_skips_transcription(make_message, monkeypatch):
    from delivery import worker as dworker

    async def never(*a, **k):
        raise AssertionError("should not try to transcribe a long urgent note")

    monkeypatch.setattr(tx, "transcribe", never)
    m = voice(make_message)
    m = m.model_copy(update={"content": m.content.model_copy(update={"duration_seconds": 300})})
    assert (await dworker._maybe_transcribe(m)).content.body is None
