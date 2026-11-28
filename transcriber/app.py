"""Local speech-to-text for Sovereign's voice notes (faster-whisper).

Runs entirely on this machine, like Ollama does for text: audio never leaves
the host. The model is downloaded once into the `whisper_models` volume, then
works offline.

POST /transcribe   [?language=es] raw audio bytes (any format ffmpeg/PyAV decodes: ogg/opus,
                   m4a, mp3, wav...) -> {"text", "language", "duration"}
GET  /health       200 once the model is loaded, 503 while loading
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import threading

from fastapi import FastAPI, HTTPException, Request

log = logging.getLogger("transcriber")
logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(name)s  %(message)s")

MODEL_SIZE = os.environ.get("WHISPER_MODEL", "small")
LANGUAGE = os.environ.get("WHISPER_LANGUAGE") or None       # None = auto-detect
CPU_THREADS = int(os.environ.get("WHISPER_CPU_THREADS", "4"))  # leave cores for Ollama
MAX_AUDIO_BYTES = 25 * 1024 * 1024

app = FastAPI(title="Sovereign transcriber")
_model = None
_load_error: str | None = None
_lock = threading.Lock()  # one transcription at a time: CPU-bound, avoids thrashing


def _load() -> None:
    global _model, _load_error
    try:
        from faster_whisper import WhisperModel
        log.info("Loading whisper model %r (int8, %d threads)…", MODEL_SIZE, CPU_THREADS)
        opts = dict(device="cpu", compute_type="int8", cpu_threads=CPU_THREADS)
        try:
            # Already downloaded → load offline, no network call at all.
            _model = WhisperModel(MODEL_SIZE, local_files_only=True, **opts)
        except Exception:
            log.info("Model not cached yet — downloading it once from Hugging Face")
            _model = WhisperModel(MODEL_SIZE, **opts)
        log.info("Whisper model ready")
    except Exception as exc:  # surfaced via /health
        _load_error = f"{type(exc).__name__}: {exc}"
        log.exception("Failed to load whisper model")


@app.on_event("startup")
async def _startup() -> None:
    threading.Thread(target=_load, daemon=True).start()


@app.get("/health")
async def health():
    if _model is None:
        raise HTTPException(503, _load_error or "model loading")
    return {"status": "ok", "model": MODEL_SIZE}


def _transcribe(audio: bytes, language: str | None) -> dict:
    with _lock:
        segments, info = _model.transcribe(
            io.BytesIO(audio), language=language or LANGUAGE, beam_size=5, vad_filter=True,
        )
        text = " ".join(s.text.strip() for s in segments).strip()
    return {"text": text, "language": info.language, "duration": round(info.duration, 1)}


@app.post("/transcribe")
async def transcribe(request: Request, language: str | None = None):
    # Note: greedy decoding (beam_size=1) was measured to be ~4x SLOWER here —
    # it falls into repetition loops that trigger whisper's temperature
    # fallback retries — and less accurate. Keep beam 5.
    if _model is None:
        raise HTTPException(503, _load_error or "model loading")
    audio = await request.body()
    if not audio:
        raise HTTPException(400, "empty body")
    if len(audio) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "audio too large")
    import av

    try:
        return await asyncio.to_thread(_transcribe, audio, language)
    except av.error.FFmpegError as exc:
        # The audio itself is unreadable — retrying won't help.
        log.warning("Undecodable audio: %s", exc)
        raise HTTPException(422, f"could not decode audio: {type(exc).__name__}")
    except Exception as exc:
        # Our bug or environment problem — let the caller retry later.
        log.exception("Transcription error")
        raise HTTPException(500, f"transcription error: {type(exc).__name__}")
