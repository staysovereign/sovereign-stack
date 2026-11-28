from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from core import auth
from core.api.auth import router as auth_router
from core.api.ingest import router as ingest_router
from core.api.reply import router as reply_router
from core.api.vault import router as vault_router
from core.api.council import router as council_router
from core.api.decrees import router as decrees_router
from core.api.advisor_api import router as advisor_router
from core.api.chronicle import router as chronicle_router
from core.api.settings_api import router as settings_router
from core.api.health_api import router as health_router
from core.db import get_db, init_db

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(name)s  %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()

    from engine.worker import recover as engine_recover, run as engine_run
    from delivery.worker import run as delivery_run
    from advisor.observer import run as advisor_run
    from reply.reminders import run as reminders_run
    from monitor.watchdog import run as watchdog_run
    from voice.worker import run as voice_run

    await engine_recover()

    engine_task    = asyncio.create_task(engine_run(),     name="engine")
    delivery_task  = asyncio.create_task(delivery_run(),   name="delivery")
    advisor_task   = asyncio.create_task(advisor_run(),    name="advisor")
    reminders_task = asyncio.create_task(reminders_run(),  name="reminders")
    watchdog_task  = asyncio.create_task(watchdog_run(),   name="watchdog")
    voice_task     = asyncio.create_task(voice_run(),      name="voice")

    yield

    for task in (engine_task, delivery_task, advisor_task, reminders_task, watchdog_task, voice_task):
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="Sovereign Core", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def require_auth(request: Request, call_next):
    """Protect the dashboard API. Everything under /api/ requires a valid token
    except /api/auth/* (status, setup, login). Internal endpoints used by the
    connectors (/ingest, /reply) and /health are not under /api/ and stay open."""
    path = request.url.path
    if path.startswith("/api/") and not path.startswith("/api/auth/"):
        token = auth.bearer_from_header(request.headers.get("authorization"))
        async with get_db() as db:
            valid = await auth.check_token(db, token)
        if not valid:
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    return await call_next(request)


app.include_router(auth_router)
app.include_router(ingest_router)
app.include_router(reply_router)
app.include_router(vault_router)
app.include_router(council_router)
app.include_router(decrees_router)
app.include_router(advisor_router)
app.include_router(chronicle_router)
app.include_router(settings_router)
app.include_router(health_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
