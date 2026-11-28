from fastapi import APIRouter

from core.db import get_db

router = APIRouter(prefix="/api/health", tags=["health"])


@router.get("")
async def health_checks():
    """Latest result of each watchdog check (monitor/watchdog.py)."""
    async with get_db() as db:
        rows = await (
            await db.execute(
                "SELECT name, label, ok, detail, since, alerted, checked_at FROM health_state ORDER BY name"
            )
        ).fetchall()
    return {"checks": [
        {**dict(r), "ok": bool(r["ok"]), "alerted": bool(r["alerted"])} for r in rows
    ]}
