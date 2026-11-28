from core import auth


def test_password_hash_roundtrip():
    h = auth.hash_password("s3cret!")
    assert auth.verify_password("s3cret!", h)
    assert not auth.verify_password("wrong", h)
    assert not auth.verify_password("s3cret!", None)
    assert not auth.verify_password("s3cret!", "garbage")


async def test_sessions_persist_and_revoke(db):
    t1 = await auth.issue_token(db)
    t2 = await auth.issue_token(db)
    assert await auth.check_token(db, t1)
    assert not await auth.check_token(db, "nope")
    assert not await auth.check_token(db, None)

    # Only the hash is stored, never the token itself.
    rows = await (await db.execute("SELECT token_hash FROM auth_sessions")).fetchall()
    assert t1 not in [r["token_hash"] for r in rows]

    await auth.revoke_token(db, t1)
    assert not await auth.check_token(db, t1)
    assert await auth.check_token(db, t2)

    await auth.revoke_all(db)
    assert not await auth.check_token(db, t2)


async def test_expired_session_rejected(db):
    t = await auth.issue_token(db)
    await db.execute("UPDATE auth_sessions SET expires_at = datetime('now', '-1 minute')")
    await db.commit()
    assert not await auth.check_token(db, t)


def test_login_rate_limit():
    auth.reset_rate_limits()
    for _ in range(auth.MAX_FAILURES - 1):
        auth.record_failure("1.2.3.4", now=100.0)
    assert auth.lockout_remaining("1.2.3.4", now=100.0) == 0
    auth.record_failure("1.2.3.4", now=100.0)
    assert auth.lockout_remaining("1.2.3.4", now=100.0) > 0
    assert auth.lockout_remaining("5.6.7.8", now=100.0) == 0  # per client
    assert auth.lockout_remaining("1.2.3.4", now=100.0 + auth.LOCKOUT_SECS + 1) == 0


def test_success_clears_failures():
    auth.reset_rate_limits()
    for _ in range(auth.MAX_FAILURES - 1):
        auth.record_failure("c", now=1.0)
    auth.record_success("c")
    auth.record_failure("c", now=1.0)
    assert auth.lockout_remaining("c", now=1.0) == 0
