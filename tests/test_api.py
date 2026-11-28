"""HTTP-level checks of the auth middleware and /reply de-dup (no lifespan:
background workers aren't started; the DB is initialised by the `db` fixture)."""
import pytest
from fastapi.testclient import TestClient

from core import auth
from core.main import app


@pytest.fixture
def client(db):
    auth.reset_rate_limits()
    return TestClient(app)


def test_api_requires_token(client):
    assert client.get("/api/council").status_code == 401

    tok = client.post("/api/auth/setup", json={"password": "hunter22"}).json()["token"]
    assert client.get("/api/council", headers={"Authorization": f"Bearer {tok}"}).status_code == 200

    status = client.get("/api/auth/status", headers={"Authorization": f"Bearer {tok}"}).json()
    assert status == {"configured": True, "authenticated": True}

    client.post("/api/auth/logout", headers={"Authorization": f"Bearer {tok}"})
    assert client.get("/api/council", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_login_lockout(client):
    client.post("/api/auth/setup", json={"password": "hunter22"})
    for _ in range(auth.MAX_FAILURES):
        assert client.post("/api/auth/login", json={"password": "nope"}).status_code == 401
    r = client.post("/api/auth/login", json={"password": "hunter22"})
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_reply_dedups_retries(client, monkeypatch):
    from core.api import reply as reply_api
    from reply import dedup

    dedup.reset()
    handled = []

    async def fake_process(body):
        handled.append(body)

    monkeypatch.setattr(reply_api, "_process_and_reply", fake_process)
    monkeypatch.setattr(reply_api, "DUMB_PHONE", "+570000000")
    payload = {"from_number": "+570000000", "body": "r on my way", "message_id": "gw-1"}

    assert client.post("/reply", json=payload).json()["status"] == "ok"
    assert client.post("/reply", json=payload).json()["status"] == "duplicate"
    assert handled == ["r on my way"]

    assert client.post("/reply", json={**payload, "from_number": "+1999"}).status_code == 403
