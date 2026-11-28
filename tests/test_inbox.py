import asyncio

from core import inbox
from core.queue import message_queue
from engine.result import Decision, EngineResult, Tier


def _drain(q):
    items = []
    while not q.empty():
        items.append(q.get_nowait())
        q.task_done()
    return items


def test_dedup_key_uses_native_ids(make_message):
    assert inbox.dedup_key(make_message("whatsapp", metadata={"event_id": "$ev"})) == "whatsapp:$ev"
    assert inbox.dedup_key(make_message("telegram", metadata={"chat_id": "7", "message_id": 9})) == "telegram:7:9"
    assert inbox.dedup_key(make_message("sms", metadata={"message_sid": "SM1"})) == "sms:SM1"
    assert inbox.dedup_key(make_message("sms", metadata={"source_id": "abc"})) == "sms:abc"
    m = make_message("sms")
    assert inbox.dedup_key(m) == f"id:{m.id}"


async def test_accept_rejects_duplicates(db, make_message):
    a = make_message("whatsapp", metadata={"event_id": "$1"})
    b = make_message("whatsapp", metadata={"event_id": "$1"})  # retry: new uuid, same event
    assert await inbox.accept(a, db)
    assert not await inbox.accept(b, db)
    assert not await inbox.accept(a, db)


async def test_pending_tracks_stages(db, make_message):
    m1, m2, m3 = make_message(sender_id="1"), make_message(sender_id="2"), make_message(sender_id="3")
    for m in (m1, m2, m3):
        await inbox.accept(m, db)
    res = EngineResult(decision=Decision.PASS, tier=Tier.COUNCIL, reason="vip")
    await inbox.mark_delivery(str(m2.id), res, db)
    await inbox.mark_done(str(m3.id), db)

    to_engine, to_delivery = await inbox.pending(db)
    assert [m.id for m in to_engine] == [m1.id]
    assert [(m.id, r.tier) for m, r in to_delivery] == [(m2.id, Tier.COUNCIL)]


async def test_ingest_persists_then_queues_once(db, make_message):
    from core.api.ingest import ingest

    _drain(message_queue)
    m = make_message("telegram", metadata={"chat_id": "1", "message_id": 5})
    assert (await ingest(m))["status"] == "accepted"
    retry = make_message("telegram", metadata={"chat_id": "1", "message_id": 5})
    assert (await ingest(retry))["status"] == "duplicate"
    assert [x.id for x in _drain(message_queue)] == [m.id]


async def test_engine_holds_and_marks_done(db, make_message):
    from engine import worker

    _drain(message_queue)
    m = make_message(body="see you tomorrow")
    await inbox.accept(m, db)
    task = asyncio.create_task(worker.run())
    try:
        message_queue.put_nowait(m)
        await asyncio.wait_for(message_queue.join(), timeout=5)
    finally:
        task.cancel()

    row = await (await db.execute("SELECT stage FROM inbox WHERE message_id = ?", (str(m.id),))).fetchone()
    assert row["stage"] == "done"
    held = await (await db.execute("SELECT 1 FROM vault WHERE message_id = ?", (str(m.id),))).fetchone()
    assert held is not None


async def test_recover_requeues_unfinished(db, make_message):
    from core.delivery_queue import delivery_queue
    from engine import worker

    _drain(message_queue)
    _drain(delivery_queue)
    a, b = make_message(sender_id="a"), make_message(sender_id="b")
    await inbox.accept(a, db)
    await inbox.accept(b, db)
    await inbox.mark_delivery(str(b.id), EngineResult(decision=Decision.PASS, tier=Tier.DECREE), db)

    await worker.recover()
    assert [x.id for x in _drain(message_queue)] == [a.id]
    assert [x.message.id for x in _drain(delivery_queue)] == [b.id]
