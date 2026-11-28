import pytest

from reply import actions


@pytest.mark.parametrize("delay", [0, -5, actions.MAX_DELAY_MINUTES + 1, "soon"])
async def test_set_reminder_rejects_bad_delay(db, delay):
    out = await actions.set_reminder({"delay_minutes": delay, "text": "call mom"}, db)
    assert out.startswith("Reminder not scheduled")
    count = (await (await db.execute("SELECT COUNT(*) FROM reminders")).fetchone())[0]
    assert count == 0


async def test_set_reminder_schedules(db):
    out = await actions.set_reminder({"delay_minutes": 10, "text": "  call mom  "}, db)
    assert "call mom" in out
    row = await (await db.execute(
        "SELECT text, due_at > datetime('now') AS future FROM reminders"
    )).fetchone()
    assert row["text"] == "call mom" and row["future"] == 1


def test_tool_schema_declares_bounds():
    schema = actions.TOOLS[0]["input_schema"]["properties"]["delay_minutes"]
    assert schema["minimum"] == actions.MIN_DELAY_MINUTES
    assert schema["maximum"] == actions.MAX_DELAY_MINUTES
