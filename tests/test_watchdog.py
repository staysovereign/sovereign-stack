import httpx
import pytest

from monitor import checks, watchdog
from monitor.checks import CheckResult


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_bridge_check_states():
    check = checks._bridge_check("bridge:whatsapp", "WhatsApp", "http://wa", "sec", "@me:hs")

    def ok(req):
        assert req.headers["authorization"] == "Bearer sec"
        assert "user_id=%40me%3Ahs" in str(req.url)
        return httpx.Response(200, json={"logins": [{"state_event": "CONNECTED"}]})

    def logged_out(req):
        return httpx.Response(200, json={"logins": [{"state_event": "BAD_CREDENTIALS"}]})

    def no_logins(req):
        return httpx.Response(200, json={"logins": []})

    def down(req):
        raise httpx.ConnectError("refused")

    async with _client(ok) as c:
        assert (await check.run(c, None)).ok
    async with _client(logged_out) as c:
        r = await check.run(c, None)
        assert not r.ok and r.detail == "BAD_CREDENTIALS"
    async with _client(no_logins) as c:
        assert (await check.run(c, None)).detail == "not logged in"
    async with _client(down) as c:
        assert "unreachable" in (await check.run(c, None)).detail


async def test_sms_check_needs_a_run_of_failures(db):
    async def log(success):
        await db.execute(
            "INSERT INTO delivery_log (message_id, sms_to, sms_body, gateway, success, error) "
            "VALUES ('m', 'dumb_phone', 'x', 'android', ?, ?)",
            (int(success), None if success else "timeout"),
        )
        await db.commit()

    assert (await checks._sms_gateway(None, db)).ok          # no data → ok
    for _ in range(checks.SMS_FAILURE_RUN - 1):
        await log(False)
    assert (await checks._sms_gateway(None, db)).ok          # not enough yet
    await log(False)
    assert not (await checks._sms_gateway(None, db)).ok
    await log(True)
    assert (await checks._sms_gateway(None, db)).ok


def test_configured_checks_from_env(monkeypatch):
    for k in ("MATRIX_HOMESERVER_URL", "WHATSAPP_PROVISIONING_SECRET", "INSTAGRAM_PROVISIONING_SECRET"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("MATRIX_USER_ID", "@me:hs")
    assert [c.name for c in checks.configured_checks()] == ["sms", "backup"]

    monkeypatch.setenv("MATRIX_HOMESERVER_URL", "http://synapse:8008")
    monkeypatch.setenv("WHATSAPP_PROVISIONING_SECRET", "s")
    assert [c.name for c in checks.configured_checks()] == ["matrix", "bridge:whatsapp", "sms", "backup"]


FAIL = CheckResult("bridge:whatsapp", "WhatsApp", False, "BAD_CREDENTIALS")
OK = CheckResult("bridge:whatsapp", "WhatsApp", True)


async def test_alerts_only_after_threshold_then_recovers(db):
    for _ in range(watchdog.FAIL_THRESHOLD - 1):
        assert await watchdog.evaluate(FAIL, db) is None
    msg = await watchdog.evaluate(FAIL, db)
    assert msg.startswith("SOVEREIGN ALERT: WhatsApp down since") and "BAD_CREDENTIALS" in msg
    await watchdog.mark_notified(FAIL, db)

    # Still down: no repeat until REMIND_HOURS pass.
    assert await watchdog.evaluate(FAIL, db) is None
    await db.execute("UPDATE health_state SET last_alert_at = datetime('now', '-25 hours')")
    await db.commit()
    assert (await watchdog.evaluate(FAIL, db)).startswith("SOVEREIGN ALERT")
    await watchdog.mark_notified(FAIL, db)

    # Recovery notice, repeated until it's actually sent, then quiet.
    rec = await watchdog.evaluate(OK, db)
    assert "back online" in rec
    assert "back online" in await watchdog.evaluate(OK, db)
    await watchdog.mark_notified(OK, db)
    assert await watchdog.evaluate(OK, db) is None


async def test_brief_blip_never_alerts(db):
    assert await watchdog.evaluate(FAIL, db) is None
    assert await watchdog.evaluate(OK, db) is None          # no recovery SMS either
    for _ in range(watchdog.FAIL_THRESHOLD - 1):
        assert await watchdog.evaluate(FAIL, db) is None     # counter restarted


async def test_sms_alert_doubles_as_recovery(db):
    sms_fail = CheckResult("sms", "SMS gateway", False, "last 3 sends failed")
    for _ in range(watchdog.FAIL_THRESHOLD - 1):
        await watchdog.evaluate(sms_fail, db)
    msg = await watchdog.evaluate(sms_fail, db)
    assert "was failing" in msg and "list" in msg
    await watchdog.mark_notified(sms_fail, db)
    # The notice got through → fully reset, no extra "back online" SMS.
    assert await watchdog.evaluate(CheckResult("sms", "SMS gateway", True), db) is None


async def test_run_once_defers_during_quiet_hours(db, monkeypatch):
    sent = []

    async def fake_send(text, name, db_):
        sent.append(text)
        return True

    async def failing(client, db_):
        return FAIL

    monkeypatch.setattr(watchdog, "_send", fake_send)
    monkeypatch.setattr(watchdog, "configured_checks", lambda: [checks.Check(FAIL.name, FAIL.label, failing)])

    quiet = True

    async def can_notify(db_):
        return not quiet

    monkeypatch.setattr(watchdog, "_can_notify", can_notify)
    for _ in range(watchdog.FAIL_THRESHOLD + 2):
        await watchdog.run_once(db, None)
    assert sent == []                      # deferred, not dropped
    quiet = False
    await watchdog.run_once(db, None)
    assert len(sent) == 1
    await watchdog.run_once(db, None)
    assert len(sent) == 1                  # no spam afterwards


async def test_summary(db):
    assert await watchdog.summary(db) is None
    await watchdog.evaluate(OK, db)
    assert await watchdog.summary(db) == "Links: all ok"
    await watchdog.evaluate(FAIL, db)
    assert await watchdog.summary(db) == "Links: WhatsApp DOWN"


async def test_backup_check(db):
    assert (await checks._backups(None, db)).ok                     # never backed up → silent
    await db.execute("INSERT INTO settings (key, value) VALUES ('last_backup_at', datetime('now', '-1 hour'))")
    await db.commit()
    assert (await checks._backups(None, db)).ok
    await db.execute("UPDATE settings SET value = datetime('now', '-3 days') WHERE key = 'last_backup_at'")
    await db.commit()
    r = await checks._backups(None, db)
    assert not r.ok and "last good backup" in r.detail
