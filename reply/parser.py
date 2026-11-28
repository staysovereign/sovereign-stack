from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Literal


class CommandType(str, Enum):
    REPLY_LATEST = "reply_latest"    # r [text]  — reply to most recent session
    REPLY_NAME   = "reply_name"      # r name [text]  — reply to contact by name
    REPLY_INDEX  = "reply_index"     # r N [text]  — reply to Nth recent message
    LIST        = "list"            # list
    READ         = "read"            # read N
    STATUS       = "status"          # status
    ASK          = "ask"             # ask [question]  — ask the local AI agent (Ollama)
    ASK_WORLD    = "ask_world"       # world [question]  — ask Claude (cloud, opt-in)
    MESSAGE      = "message"         # m name [text]  — start a conversation with a Council member


@dataclass
class ParsedCommand:
    type: CommandType
    text: str | None = None    # reply body
    name: str | None = None    # for REPLY_NAME
    index: int | None = None   # for REPLY_INDEX / READ


def parse(raw: str) -> ParsedCommand:
    s = raw.strip()

    if s.lower() == "status":
        return ParsedCommand(type=CommandType.STATUS)

    if s.lower() == "list":
        return ParsedCommand(type=CommandType.LIST)

    # read N
    m = re.match(r"^read\s+(\d+)$", s, re.IGNORECASE)
    if m:
        return ParsedCommand(type=CommandType.READ, index=int(m.group(1)))

    # ask [question]  — local AI agent (Ollama)
    m = re.match(r"^ask\s+(.+)$", s, re.IGNORECASE)
    if m:
        return ParsedCommand(type=CommandType.ASK, text=m.group(1))

    # world [question]  — explicit opt-in to Claude (cloud), for questions
    # that need live/current information Ollama's offline model can't have.
    m = re.match(r"^world\s+(.+)$", s, re.IGNORECASE)
    if m:
        return ParsedCommand(type=CommandType.ASK_WORLD, text=m.group(1))

    # m name [text]  — write first to a Council member (name may be several
    # words; reply/outreach.py splits name from message against the Council).
    m = re.match(r"^m\s+(.+)$", s, re.IGNORECASE)
    if m:
        return ParsedCommand(type=CommandType.MESSAGE, text=m.group(1))

    # r N [text]
    m = re.match(r"^r\s+(\d+)\s+(.+)$", s, re.IGNORECASE)
    if m:
        return ParsedCommand(type=CommandType.REPLY_INDEX, index=int(m.group(1)), text=m.group(2))

    # r name [text]  — name is a single word that is NOT a number.
    # This is only a *candidate*: the first word is ambiguous (a contact name vs
    # the start of the message). The router confirms it against real sessions and
    # falls back to REPLY_LATEST if no contact matches, so "r ya te llamo" still
    # works. Keep original case so that fallback can reconstruct the message.
    m = re.match(r"^r\s+([A-Za-z]\w*)\s+(.+)$", s, re.IGNORECASE)
    if m:
        return ParsedCommand(type=CommandType.REPLY_NAME, name=m.group(1), text=m.group(2))

    # r [text]
    m = re.match(r"^r\s+(.+)$", s, re.IGNORECASE)
    if m:
        return ParsedCommand(type=CommandType.REPLY_LATEST, text=m.group(1))

    # Bare text with no prefix → treat as reply to most recent active session
    return ParsedCommand(type=CommandType.REPLY_LATEST, text=s)
