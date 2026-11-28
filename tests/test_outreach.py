import httpx
import pytest

from reply import outreach
from reply.parser import CommandType, parse


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("WHATSAPP_PROVISIONING_SECRET", "psec")
    monkeypatch.setenv("MATRIX_USER_ID", "@sovereign:hs")
    monkeypatch.setenv("MATRIX_HOMESERVER_URL", "http://synapse:8008")
    monkeypatch.setenv("MATRIX_ACCESS_TOKEN", "tok")


async def _council(db, *members):
    for platform, sid, name in members:
        await db.execute("INSERT INTO council (platform, sender_id, name) VALUES (?, ?, ?)", (platform, sid, name))
    await db.commit()


def test_parse_m():
    cmd = parse("M Ana Lopez hola, ya llegué")
    assert cmd.type == CommandType.MESSAGE and cmd.text == "Ana Lopez hola, ya llegué"
    assert parse("r ana hola").type == CommandType.REPLY_NAME     # r unchanged


async def test_name_matching(db):
    await _council(db, ("whatsapp", "+571", "Ana López"), ("whatsapp", "+572", "Ana Ruiz"),
                   ("whatsapp", "+573", "Mamá"), ("whatsapp", "+574", "Mariana"))
    found, body = await outreach.match_council("mama ya voy", db)
    assert [m["name"] for m in found] == ["Mamá"] and body == "ya voy"
    found, _ = await outreach.match_council("ana hola", db)
    assert sorted(m["name"] for m in found) == ["Ana López", "Ana Ruiz"]   # ambiguous; not Mariana
    found, body = await outreach.match_council("ana lopez hola", db)
    assert [m["name"] for m in found] == ["Ana López"] and body == "hola"
    assert (await outreach.match_council("pedro hola", db))[0] == []


async def test_ambiguous_and_unknown_never_send(db, monkeypatch):
    sent = []

    async def fake_send(*a):
        sent.append(a)

    monkeypatch.setattr(outreach, "send_reply", fake_send)
    await _council(db, ("whatsapp", "+571", "Ana López"), ("whatsapp", "+572", "Ana Ruiz"))
    assert (await outreach.send_to_council("ana hola", db)).startswith("SOVEREIGN: Which one?")
    assert "No Council member" in await outreach.send_to_council("pedro hola", db)
    assert "Usage" in await outreach.send_to_council("ana", db)
    assert sent == []


def _bridge(existing_room=None, calls=None):
    def handler(req):
        if calls is not None:
            calls.append((req.method, req.url.path))
        if "resolve_identifier" in req.url.path:
            assert req.headers["authorization"] == "Bearer psec"
            assert req.url.params["user_id"] == "@sovereign:hs"
            body = {"id": "571", "mxid": "@whatsapp_571:hs"}
            if existing_room:
                body["dm_room_mxid"] = existing_room
            return httpx.Response(200, json=body)
        if "create_dm" in req.url.path:
            return httpx.Response(200, json={"dm_room_mxid": "!new:hs"})
        if "/join/" in req.url.path:
            assert req.headers["authorization"] == "Bearer tok"
            return httpx.Response(200, json={"room_id": "x"})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


@pytest.mark.parametrize("existing, expect_room, creates", [("!old:hs", "!old:hs", False), (None, "!new:hs", True)])
async def test_whatsapp_opens_or_reuses_chat(db, monkeypatch, existing, expect_room, creates):
    calls, sent = [], []
    transport = _bridge(existing, calls)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(outreach.httpx, "AsyncClient", lambda **kw: real_client(transport=transport, **kw))

    async def fake_send(platform, chat, text):
        sent.append((platform, chat, text))

    monkeypatch.setattr(outreach, "send_reply", fake_send)
    await _council(db, ("whatsapp", "+571", "Mamá"))

    out = await outreach.send_to_council("mama estoy bien, llego tarde", db)
    assert out == "SOVEREIGN: Sent to [WH] Mamá"
    assert sent == [("whatsapp", expect_room, "estoy bien, llego tarde")]
    assert any("create_dm" in p for _, p in calls) == creates
    assert any("/join/" in p for _, p in calls)

    # A quick 'r ...' afterwards must go to the same person.
    from reply.session import get_active_session
    s = await get_active_session(db)
    assert s["sender_name"] == "Mamá" and s["platform_chat_id"] == expect_room


async def test_telegram_member_uses_user_id(db, monkeypatch):
    sent = []

    async def fake_send(platform, chat, text):
        sent.append((platform, chat, text))

    monkeypatch.setattr(outreach, "send_reply", fake_send)
    await _council(db, ("telegram", "123456", "Pedro Gómez"))
    assert (await outreach.send_to_council("pedro voy en camino", db)) == "SOVEREIGN: Sent to [TE] Pedro Gómez"
    assert sent == [("telegram", "123456", "voy en camino")]
