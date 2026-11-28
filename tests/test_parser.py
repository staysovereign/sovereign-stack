import pytest

from reply.parser import CommandType, parse


@pytest.mark.parametrize("raw, type_, extra", [
    ("status", CommandType.STATUS, {}),
    ("  LIST ", CommandType.LIST, {}),
    ("read 3", CommandType.READ, {"index": 3}),
    ("ask what time is it", CommandType.ASK, {"text": "what time is it"}),
    ("World weather in Bogota", CommandType.ASK_WORLD, {"text": "weather in Bogota"}),
    ("r 2 on my way", CommandType.REPLY_INDEX, {"index": 2, "text": "on my way"}),
    ("r ana ya voy", CommandType.REPLY_NAME, {"name": "ana", "text": "ya voy"}),
    ("r ok", CommandType.REPLY_LATEST, {"text": "ok"}),
    ("just some text", CommandType.REPLY_LATEST, {"text": "just some text"}),
])
def test_parse(raw, type_, extra):
    cmd = parse(raw)
    assert cmd.type == type_
    for k, v in extra.items():
        assert getattr(cmd, k) == v


def test_reply_index_keeps_number_for_router_fallback():
    # "r 5 minutos" parses as index 5; the router falls back to latest if there's
    # no 5th message and rebuilds "5 minutos" — so both parts must be preserved.
    cmd = parse("r 5 minutos y llego")
    assert (cmd.index, cmd.text) == (5, "minutos y llego")


def test_read_without_number_is_not_read():
    assert parse("read").type == CommandType.REPLY_LATEST
