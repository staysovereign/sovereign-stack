from fastapi import APIRouter, HTTPException, status

from core import inbox
from core.db import get_db
from core.models import NormalizedMessage
from core.queue import message_queue

router = APIRouter(prefix="/ingest", tags=["ingest"])


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def ingest(message: NormalizedMessage):
    """
    Receive a normalized message from any connector.
    The connector has already done platform-specific parsing; this endpoint
    validates the schema, persists the message to the durable inbox (so a
    restart can't lose it), and hands it to the urgency engine queue.
    Retries of an already-received message are acknowledged but not re-queued.
    """
    if message.content.body is None and message.content.media_url is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Message must have either a text body or a media_url.",
        )

    async with get_db() as db:
        is_new = await inbox.accept(message, db)
    if not is_new:
        return {"status": "duplicate", "id": str(message.id)}

    message_queue.put_nowait(message)
    return {"status": "accepted", "id": str(message.id)}
