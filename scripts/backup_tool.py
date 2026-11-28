#!/usr/bin/env python3
"""Sovereign backup / verify / restore. Runs inside the `backup` compose
service (profile: tools), which mounts every piece of state under /vol:

  /vol/sovereign     sovereign_data volume   (sovereign.db)
  /vol/synapse       synapse_data volume     (homeserver.db, signing.key, media_store, ...)
  /vol/connectors    connector_data volume   (Matrix sync token)
  /vol/mautrix       ./mautrix bind          (WhatsApp bridge DB = login session, config, registration)
  /vol/mautrix-meta  ./mautrix-meta bind     (Instagram bridge DB, config, registration)
  /project           repo root               (.env)
  /out               ./backups

Usage (via the Makefile):
  backup                 snapshot everything into /out/sovereign-<ts>.tar.gz
  verify  <archive>      check an archive is complete and every DB is intact
  restore <archive>      overwrite current state from an archive (stack must be stopped)

SQLite DBs are copied with the online backup API, so a backup is consistent
even while the stack is running (plain file copies of a WAL database aren't).
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import time
from pathlib import Path

VOL = Path("/vol")
OUT = Path("/out")
PROJECT = Path("/project")

KEEP = int(os.environ.get("BACKUP_KEEP", "14"))
INCLUDE_MEDIA = os.environ.get("BACKUP_MEDIA", "0") == "1"
HOST_UID = int(os.environ.get("HOST_UID", "0"))
HOST_GID = int(os.environ.get("HOST_GID", "0"))

# (archive dir, source dir, owner uid:gid to restore with)
AREAS = [
    ("sovereign", VOL / "sovereign", (0, 0)),
    ("synapse", VOL / "synapse", (991, 991)),
    ("connectors", VOL / "connectors", (0, 0)),
    ("mautrix", VOL / "mautrix", (1337, 1337)),
    ("mautrix-meta", VOL / "mautrix-meta", (1337, 1337)),
]

# Files a restore can't work without (relative to the archive root).
REQUIRED = [
    "sovereign/sovereign.db",
    "synapse/homeserver.db",
    "synapse/signing.key",
    "mautrix/mautrix-whatsapp.db",
    "mautrix-meta/mautrix-meta.db",
]

_SKIP_SUFFIXES = ("-wal", "-shm", "-journal")
_SKIP_NAMES = {"logs"}


def _chown(path: Path, uid: int, gid: int) -> None:
    # Only meaningful (and only permitted) when running as root in the container.
    if os.geteuid() == 0:
        os.chown(path, uid, gid)


def log(msg: str) -> None:
    print(f"[backup] {msg}", flush=True)


def _is_db(p: Path) -> bool:
    return p.suffix == ".db" and p.is_file()


def _snapshot_db(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f"file:{src}?mode=ro", uri=True) as s, sqlite3.connect(dst) as d:
        s.backup(d)
    with sqlite3.connect(dst) as d:
        d.execute("PRAGMA journal_mode=DELETE")  # self-contained file, no -wal needed


def _copy_area(name: str, src: Path, stage: Path) -> int:
    if not src.exists():
        log(f"  {name}: not present, skipped")
        return 0
    n = 0
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src)
        if rel.parts and rel.parts[0] in _SKIP_NAMES:
            continue
        if not INCLUDE_MEDIA and name == "synapse" and rel.parts and rel.parts[0] == "media_store":
            continue
        if path.name.endswith(_SKIP_SUFFIXES) or path.name.endswith(".old") or not path.is_file():
            continue
        dst = stage / name / rel
        if _is_db(path):
            _snapshot_db(path, dst)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dst)
        n += 1
    return n


def backup() -> Path:
    ts = time.strftime("%Y%m%d-%H%M%S")
    OUT.mkdir(parents=True, exist_ok=True)
    os.umask(0o077)  # archives hold secrets and live sessions
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / f"sovereign-{ts}"
        stage.mkdir()
        for name, src, _ in AREAS:
            log(f"  {name}: {_copy_area(name, src, stage)} file(s)")
        env = PROJECT / ".env"
        if env.exists():
            (stage / "env").mkdir()
            shutil.copy2(env, stage / "env" / ".env")
        (stage / "MANIFEST.json").write_text(json.dumps({
            "created": ts, "media_included": INCLUDE_MEDIA, "format": 1,
        }, indent=2))

        archive = OUT / f"sovereign-{ts}.tar.gz"
        partial = archive.with_suffix(".partial")
        with tarfile.open(partial, "w:gz") as tar:
            tar.add(stage, arcname=stage.name)
        partial.rename(archive)
    if HOST_UID:
        _chown(archive, HOST_UID, HOST_GID)
    size = archive.stat().st_size / 1e6
    log(f"wrote {archive.name} ({size:.1f} MB)")
    verify(archive)
    _rotate()
    _record_success()
    return archive


def _record_success() -> None:
    """Stamp the time of this good backup into sovereign.db so core's health
    watchdog can alert if backups silently stop (see monitor/checks.py)."""
    db = VOL / "sovereign" / "sovereign.db"
    if not db.exists():
        return
    try:
        with sqlite3.connect(db, timeout=10) as c:
            c.execute(
                "INSERT INTO settings (key, value) VALUES ('last_backup_at', datetime('now')) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            )
    except sqlite3.Error as exc:
        log(f"  (could not record backup time: {exc})")


def _rotate() -> None:
    archives = sorted(OUT.glob("sovereign-*.tar.gz"))
    for old in archives[:-KEEP] if KEEP > 0 else []:
        old.unlink()
        log(f"rotated out {old.name}")


def _extract(archive: Path, into: Path) -> Path:
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(into, filter="data")
    roots = [p for p in into.iterdir() if p.is_dir()]
    if len(roots) != 1:
        raise SystemExit(f"unexpected archive layout in {archive}")
    return roots[0]


def _check_tree(root: Path) -> list[str]:
    problems = [f"missing {r}" for r in REQUIRED if not (root / r).is_file()]
    for db in root.rglob("*.db"):
        try:
            with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as c:
                res = c.execute("PRAGMA integrity_check").fetchone()[0]
            if res != "ok":
                problems.append(f"{db.relative_to(root)}: {res}")
        except sqlite3.Error as exc:
            problems.append(f"{db.relative_to(root)}: {exc}")
    return problems


def _resolve(arg: str) -> Path:
    p = Path(arg)
    for cand in (p, OUT / p.name):
        if cand.is_file():
            return cand
    raise SystemExit(f"archive not found: {arg}")


def verify(archive: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = _extract(archive, Path(tmp))
        problems = _check_tree(root)
        counts = {}
        db = root / "sovereign/sovereign.db"
        if db.is_file():
            with sqlite3.connect(db) as c:
                for t in ("vault", "council", "chronicle"):
                    try:
                        counts[t] = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                    except sqlite3.Error:
                        pass
    if problems:
        for p in problems:
            log(f"  PROBLEM: {p}")
        raise SystemExit(f"verify FAILED for {archive.name}")
    log(f"verify OK: {archive.name} " + " ".join(f"{k}={v}" for k, v in counts.items()))


def restore(archive: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = _extract(archive, Path(tmp))
        problems = _check_tree(root)
        if problems:
            raise SystemExit("refusing to restore a damaged archive: " + "; ".join(problems))
        for name, dst, (uid, gid) in AREAS:
            src = root / name
            if not src.exists():
                continue
            for path in sorted(src.rglob("*")):
                if not path.is_file():
                    continue
                target = dst / path.relative_to(src)
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.suffix == ".db":
                    # Stale WAL/SHM next to a replaced DB would corrupt it.
                    for suffix in _SKIP_SUFFIXES:
                        Path(str(target) + suffix).unlink(missing_ok=True)
                shutil.copy2(path, target)
                _chown(target, uid, gid)
            for d in [dst, *[p for p in dst.rglob("*") if p.is_dir()]]:
                _chown(d, uid, gid)
            log(f"  restored {name}")
        env = root / "env" / ".env"
        if env.is_file():
            live = PROJECT / ".env"
            dest = live if not live.exists() else PROJECT / ".env.from-backup"
            shutil.copy2(env, dest)
            if HOST_UID:
                _chown(dest, HOST_UID, HOST_GID)
            log(f"  .env written to {dest.name}" + ("" if dest == live else " (existing .env kept — diff them)"))
    log(f"restore of {archive.name} complete")


def main(argv: list[str]) -> None:
    if not argv or argv[0] not in {"backup", "verify", "restore"}:
        raise SystemExit(__doc__)
    cmd = argv[0]
    if cmd == "backup":
        backup()
    elif len(argv) < 2:
        raise SystemExit(f"usage: {cmd} <archive>")
    elif cmd == "verify":
        verify(_resolve(argv[1]))
    else:
        restore(_resolve(argv[1]))


if __name__ == "__main__":
    main(sys.argv[1:])
