from reply import dedup


def setup_function():
    dedup.reset()


def test_same_body_within_window_is_duplicate():
    assert not dedup.is_duplicate("r on my way", now=0)
    assert dedup.is_duplicate("r on my way", now=30)
    assert not dedup.is_duplicate("r on my way", now=30 + dedup.BODY_WINDOW + 1)


def test_message_id_takes_precedence():
    assert not dedup.is_duplicate("r ok", "m1", now=0)
    assert dedup.is_duplicate("r ok", "m1", now=3600)
    # Different gateway id → a genuinely new SMS, even with the same text.
    assert not dedup.is_duplicate("r ok", "m2", now=3601)


def test_different_bodies_are_independent():
    assert not dedup.is_duplicate("status", now=0)
    assert not dedup.is_duplicate("list", now=1)
