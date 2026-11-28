"""Drop duplicate dumb-phone commands caused by SMS-gateway webhook retries.

capcom6 (and others) re-POST the whole webhook if they don't see a 2xx fast
enough; without this, "r on my way" would reach the contact twice.

- If the gateway sends its own message id, that id is remembered for a day.
- Otherwise, an identical body arriving again within BODY_WINDOW seconds is
  treated as a retry. (Deliberately resending the exact same command within
  that window is rare, and the cost of a dropped duplicate is low.)

In-memory on purpose: retries arrive within seconds/minutes of the original.
"""
from __future__ import annotations

import hashlib
import time

ID_WINDOW = 24 * 3600
BODY_WINDOW = 120
_MAX_ENTRIES = 1000

_seen: dict[str, float] = {}


def _key(body: str, message_id: str | None) -> tuple[str, float]:
    if message_id:
        return f"id:{message_id}", ID_WINDOW
    digest = hashlib.sha256(body.strip().encode()).hexdigest()
    return f"body:{digest}", BODY_WINDOW


def is_duplicate(body: str, message_id: str | None = None, *, now: float | None = None) -> bool:
    """Return True if this command was already seen recently; otherwise record it."""
    now = time.monotonic() if now is None else now
    key, window = _key(body, message_id)

    # Expire old entries (cheap: the dict stays tiny).
    for k, ts in list(_seen.items()):
        if now - ts > ID_WINDOW or (k.startswith("body:") and now - ts > BODY_WINDOW):
            del _seen[k]

    seen_at = _seen.get(key)
    if seen_at is not None and now - seen_at <= window:
        return True

    if len(_seen) >= _MAX_ENTRIES:
        _seen.pop(next(iter(_seen)))
    _seen[key] = now
    return False


def reset() -> None:
    _seen.clear()
