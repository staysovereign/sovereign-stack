"""'m <name> <message>' — start a conversation from the dumb phone.

Unlike 'r', which can only answer someone who already reached you, this
writes to any **Council** member, opening the chat if needed. Restricted to the
Council on purpose: it's the list of people you've chosen, so a typo can't
message a stranger, and an ambiguous name never guesses.

How the chat is found, per platform:
- WhatsApp / Instagram: the bridge's provisioning API resolves the member's id
  (the Council stores their phone number / account id) to the existing DM
  room, or creates one (create_dm). Falls back to a room seen in past messages.
- Telegram: the member's user id is the private chat id.
- Email / SMS: the stored address / number.
"""
from __future__ import annotations

import logging
import os
import urllib.parse
import uuid

import aiosqlite
import httpx

from reply.sender import send_reply
from reply.session import _normalize

log = logging.getLogger("sovereign.reply.outreach")

_BRIDGES = {
    "whatsapp": ("WHATSAPP", "http://mautrix:29318"),
    "instagram": ("INSTAGRAM", "http://mautrix-meta:29319"),
}
MAX_NAME_WORDS = 3


class OutreachError(Exception):
    """A failure whose message is fit to text back to the dumb phone."""


# ── Who ──────────────────────────────────────────────────────────────────────

def _words(s: str) -> list[str]:
    return _normalize(s).split()


def _name_matches(candidate: list[str], name: str) -> bool:
    """candidate words appear as consecutive whole words in name ('ana' ≠ 'mariana')."""
    words = _words(name)
    n = len(candidate)
    return any(words[i:i + n] == candidate for i in range(len(words) - n + 1))


async def match_council(text: str, db: aiosqlite.Connection) -> tuple[list[aiosqlite.Row], str]:
    """Split 'ana lopez hola que tal' into (matching members, message), preferring
    the longest name prefix that matches anyone."""
    members = await (await db.execute("SELECT * FROM council ORDER BY name")).fetchall()
    raw = text.split()
    for k in range(min(MAX_NAME_WORDS, len(raw) - 1), 0, -1):
        cand = [_normalize(w) for w in raw[:k]]
        found = [m for m in members if _name_matches(cand, m["name"])]
        if found:
            return found, " ".join(raw[k:])
    return [], " ".join(raw[1:])


# ── Where ────────────────────────────────────────────────────────────────────

async def _bridge_dm_room(platform: str, identifier: str, client: httpx.AsyncClient) -> str | None:
    prefix, default_url = _BRIDGES[platform]
    secret = os.environ.get(f"{prefix}_PROVISIONING_SECRET")
    user_id = os.environ.get("MATRIX_USER_ID")
    if not secret or not user_id:
        return None
    base = os.environ.get(f"{prefix}_PROVISIONING_URL", default_url).rstrip("/")
    ident = urllib.parse.quote(identifier, safe="")
    params = {"user_id": user_id}
    headers = {"Authorization": f"Bearer {secret}"}

    r = await client.get(f"{base}/_matrix/provision/v3/resolve_identifier/{ident}", params=params, headers=headers)
    if r.status_code == 404:
        raise OutreachError("not found on the network")
    r.raise_for_status()
    room = r.json().get("dm_room_mxid")
    if room:
        return room
    # No chat yet — have the bridge open one.
    r = await client.post(f"{base}/_matrix/provision/v3/create_dm/{ident}", params=params, headers=headers)
    r.raise_for_status()
    return r.json().get("dm_room_mxid")


async def _join(room_id: str, client: httpx.AsyncClient) -> None:
    """A freshly created DM only *invites* @sovereign; join before sending (idempotent)."""
    hs = os.environ["MATRIX_HOMESERVER_URL"].rstrip("/")
    r = await client.post(
        f"{hs}/_matrix/client/v3/join/{urllib.parse.quote(room_id, safe='')}",
        headers={"Authorization": f"Bearer {os.environ['MATRIX_ACCESS_TOKEN']}"},
        json={},
    )
    r.raise_for_status()


async def _known_room(member: aiosqlite.Row, db: aiosqlite.Connection) -> str | None:
    """A room this member has written from before (sessions keyed by Matrix id,
    so match on name too — the Council may store a phone number instead)."""
    rows = await (
        await db.execute(
            "SELECT sender_id, sender_name, platform_chat_id FROM reply_sessions "
            "WHERE platform = ? ORDER BY created_at DESC LIMIT 200",
            (member["platform"],),
        )
    ).fetchall()
    want = _words(member["name"])
    for r in rows:
        if r["sender_id"] == member["sender_id"] or (r["sender_name"] and _words(r["sender_name"]) == want):
            return r["platform_chat_id"]
    return None


async def resolve_chat(member: aiosqlite.Row, db: aiosqlite.Connection, client: httpx.AsyncClient) -> str:
    platform, sid = member["platform"], member["sender_id"]
    if platform in _BRIDGES:
        try:
            room = await _bridge_dm_room(platform, sid, client)
        except OutreachError:
            room = None
        except httpx.HTTPError as exc:
            log.warning("Bridge lookup for %s failed: %s", platform, exc)
            room = None
        room = room or await _known_room(member, db)
        if not room:
            raise OutreachError(f"couldn't open a {platform} chat with them")
        await _join(room, client)
        return room
    if platform in ("telegram", "email", "sms"):
        return sid
    raise OutreachError(f"can't start {platform} chats")


# ── Send ─────────────────────────────────────────────────────────────────────

async def send_to_council(text: str | None, db: aiosqlite.Connection) -> str:
    if not text or len(text.split()) < 2:
        return "SOVEREIGN: Usage: m <name> <message> (Council members only)"

    members, body = await match_council(text, db)
    if not members:
        return f"SOVEREIGN: No Council member named '{text.split()[0]}'. Only Council members can be messaged first."
    if len(members) > 1:
        names = ", ".join(m["name"] for m in members[:4])
        return f"SOVEREIGN: Which one? {names}. Use more of the name: m <full name> <message>"[:160]
    if not body.strip():
        return "SOVEREIGN: Empty message. Try: m <name> <message>"

    member = members[0]
    tag = member["platform"][:2].upper()
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            chat_id = await resolve_chat(member, db, client)
        await send_reply(member["platform"], chat_id, body)
    except OutreachError as exc:
        return f"SOVEREIGN: Not sent to {member['name']} - {exc}."
    except Exception as exc:
        log.exception("Outreach to %s failed", member["name"])
        return f"SOVEREIGN: Send failed to {member['name']} - {type(exc).__name__}"[:160]

    # Make this the active conversation, so a quick follow-up 'r ...' goes to
    # the same person rather than whoever last texted you.
    await db.execute(
        "INSERT INTO reply_sessions (message_id, platform, sender_id, sender_name, platform_chat_id, "
        "sms_body, expires_at) VALUES (?, ?, ?, ?, ?, ?, datetime('now', '+15 minutes'))",
        (f"outbound:{uuid.uuid4()}", member["platform"], member["sender_id"], member["name"],
         chat_id, f"(you) {body}"[:300]),
    )
    await db.commit()
    log.info("Outreach sent to [%s] %s", member["platform"], member["name"])
    return f"SOVEREIGN: Sent to [{tag}] {member['name']}"
