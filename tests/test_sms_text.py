from reply.sms_text import sanitize_for_sms


def test_strips_accents_and_symbols():
    assert sanitize_for_sms("Café — 25°C… “ok”") == 'Cafe - 25C... "ok"'


def test_drops_emoji_and_stays_ascii():
    out = sanitize_for_sms("Hola 👋 niño")
    assert out == "Hola  nino"
    out.encode("ascii")
