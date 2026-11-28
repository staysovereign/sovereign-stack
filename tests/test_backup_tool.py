import importlib.util
import sqlite3
import tarfile
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "backup_tool", Path(__file__).resolve().parents[1] / "scripts" / "backup_tool.py"
)


@pytest.fixture
def tool(tmp_path, monkeypatch):
    bt = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(bt)
    vol, out, project = tmp_path / "vol", tmp_path / "out", tmp_path / "project"
    monkeypatch.setattr(bt, "VOL", vol)
    monkeypatch.setattr(bt, "OUT", out)
    monkeypatch.setattr(bt, "PROJECT", project)
    monkeypatch.setattr(bt, "AREAS", [(n, vol / n, o) for n, _, o in bt.AREAS])
    project.mkdir()
    (project / ".env").write_text("SECRET=1\n")
    return bt


def _db(path: Path, rows: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS vault (x)")
    c.executemany("INSERT INTO vault VALUES (?)", [(i,) for i in range(rows)])
    c.commit()
    return c  # keep open: un-checkpointed WAL, like a live service


def _populate(vol: Path):
    live = _db(vol / "sovereign/sovereign.db", 7)
    _db(vol / "synapse/homeserver.db", 1).close()
    (vol / "synapse/signing.key").write_text("key")
    (vol / "synapse/media_store").mkdir()
    (vol / "synapse/media_store/big.bin").write_bytes(b"x" * 10)
    _db(vol / "mautrix/mautrix-whatsapp.db", 1).close()
    (vol / "mautrix/logs").mkdir()
    (vol / "mautrix/logs/a.log").write_text("noise")
    _db(vol / "mautrix-meta/mautrix-meta.db", 1).close()
    (vol / "mautrix-meta/registration.yaml.old").write_text("stale")
    return live


def test_backup_captures_wal_and_skips_noise(tool):
    live = _populate(tool.VOL)
    archive = tool.backup()
    live.close()
    names = tarfile.open(archive).getnames()
    assert any(n.endswith("sovereign/sovereign.db") for n in names)
    assert any(n.endswith("env/.env") for n in names)
    assert not any("media_store" in n or "/logs/" in n or n.endswith(".old") or n.endswith("-wal") for n in names)


def test_verify_rejects_incomplete_archive(tool):
    _populate(tool.VOL).close()
    (tool.VOL / "synapse/signing.key").unlink()
    with pytest.raises(SystemExit, match="verify FAILED"):
        tool.backup()


def test_restore_roundtrip_and_keeps_existing_env(tool):
    live = _populate(tool.VOL)
    archive = tool.backup()
    live.close()

    # Simulate damage: wrong data plus a stale WAL that would corrupt the restore.
    db = tool.VOL / "sovereign/sovereign.db"
    db.unlink()
    _db(db, 1).close()
    Path(str(db) + "-wal").write_bytes(b"garbage")
    (tool.PROJECT / ".env").write_text("NEWER=1\n")

    tool.restore(archive)
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM vault").fetchone()[0] == 7
    assert not Path(str(db) + "-wal").exists()
    assert (tool.PROJECT / ".env").read_text() == "NEWER=1\n"
    assert (tool.PROJECT / ".env.from-backup").read_text() == "SECRET=1\n"


def test_rotation_keeps_newest(tool, monkeypatch):
    _populate(tool.VOL).close()
    tool.OUT.mkdir()
    for ts in ("20260101-000000", "20260102-000000", "20260103-000000"):
        (tool.OUT / f"sovereign-{ts}.tar.gz").write_bytes(b"")
    monkeypatch.setattr(tool, "KEEP", 2)
    tool._rotate()
    assert sorted(p.name for p in tool.OUT.iterdir()) == [
        "sovereign-20260102-000000.tar.gz", "sovereign-20260103-000000.tar.gz"]
