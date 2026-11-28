from __future__ import annotations

import aiosqlite

from reply.session import _normalize, get_session_by_name

# Reminders are sent by SMS, so keep them sane: at least a minute out, at most a week.
MIN_DELAY_MINUTES = 1
MAX_DELAY_MINUTES = 7 * 24 * 60

# Client-side tool definitions for the 'world' command (reply/claude.py).
# Each must have a matching entry in ACTION_HANDLERS below, keyed by name.
TOOLS = [
    {
        "name": "set_reminder",
        "description": (
            "Schedule a reminder that will be sent back to this phone via SMS "
            "after a delay. Use when the user asks to be reminded of something."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "delay_minutes": {
                    "type": "integer",
                    "minimum": MIN_DELAY_MINUTES,
                    "maximum": MAX_DELAY_MINUTES,
                    "description": "Minutes from now to send the reminder (1 to 10080, i.e. one week)",
                },
                "text": {
                    "type": "string",
                    "description": "The reminder text to send back",
                },
            },
            "required": ["delay_minutes", "text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "add_to_council",
        "description": (
            "Mark a contact as VIP (the Council) so their messages always reach "
            "this phone, bypassing quiet hours. Only works for contacts who have "
            "sent at least one urgent message before. Use when the user asks to "
            "add/flag/promote someone as VIP or always-deliver."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "The contact's name, as the user refers to them",
                },
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
]


async def set_reminder(input: dict, db: aiosqlite.Connection) -> str:
    try:
        delay_minutes = int(input["delay_minutes"])
    except (TypeError, ValueError):
        return "Reminder not scheduled: delay_minutes must be a whole number of minutes."
    if not MIN_DELAY_MINUTES <= delay_minutes <= MAX_DELAY_MINUTES:
        return (
            f"Reminder not scheduled: delay must be between {MIN_DELAY_MINUTES} and "
            f"{MAX_DELAY_MINUTES} minutes (one week)."
        )
    text = str(input["text"]).strip()[:200]
    if not text:
        return "Reminder not scheduled: reminder text is empty."
    await db.execute(
        "INSERT INTO reminders (text, due_at) VALUES (?, datetime('now', ? || ' minutes'))",
        (text, str(delay_minutes)),
    )
    await db.commit()
    return f"Reminder scheduled: '{text}' in {delay_minutes} minute(s)."


async def add_to_council(input: dict, db: aiosqlite.Connection) -> str:
    name = str(input["name"])
    row = await get_session_by_name(name, db)
    if row is None:
        return f"No recent contact matching '{name}' found — can't add to the Council."

    # WhatsApp/Instagram contacts can already be on the Council keyed by phone
    # number rather than the Matrix sender id reply_sessions stores (the engine
    # checks both — see engine/tier1_council.py — but inserting here regardless
    # would create a cosmetic duplicate row). Fuzzy-match by name first.
    existing = await (
        await db.execute("SELECT name FROM council WHERE platform = ?", (row["platform"],))
    ).fetchall()
    needle = _normalize(row["sender_name"] or name)
    for e in existing:
        if needle in _normalize(e["name"]):
            return f"{e['name']} is already on the Council."

    await db.execute(
        "INSERT OR IGNORE INTO council (platform, sender_id, name) VALUES (?, ?, ?)",
        (row["platform"], row["sender_id"], row["sender_name"] or name),
    )
    await db.commit()
    return f"{row['sender_name'] or name} added to the Council (always delivers now)."


ACTION_HANDLERS = {
    "set_reminder": set_reminder,
    "add_to_council": add_to_council,
}
