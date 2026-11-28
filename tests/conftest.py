import os
import tempfile

# core.db reads SOVEREIGN_DB_PATH at import time; point it somewhere harmless
# before anything imports it. Each test then gets its own fresh DB file.
os.environ.setdefault("SOVEREIGN_DB_PATH", os.path.join(tempfile.mkdtemp(), "import.db"))
os.environ.pop("ANTHROPIC_API_KEY", None)

import pytest  # noqa: E402

import core.db  # noqa: E402


@pytest.fixture
async def db(tmp_path, monkeypatch):
    monkeypatch.setattr(core.db, "DB_PATH", str(tmp_path / "sovereign.db"))
    await core.db.init_db()
    async with core.db.get_db() as conn:
        yield conn


@pytest.fixture
def make_message():
    from uuid import uuid4

    from core.models.message import NormalizedMessage

    def _make(platform="telegram", sender_id="42", body="hello", metadata=None):
        return NormalizedMessage.model_validate({
            "id": str(uuid4()),
            "timestamp": "2026-11-28T10:00:00Z",
            "platform": platform,
            "sender": {"id": sender_id, "name": "Ana"},
            "content": {"type": "text", "body": body},
            "metadata": metadata or {},
        })

    return _make
