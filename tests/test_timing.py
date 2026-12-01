"""The timing messages, tested with fixed dates (no database)."""
from datetime import datetime, timedelta, timezone

from advisor.timing import messages, timing_from

UTC = timezone.utc
GAMEWEEKS = [
    (12, datetime(2026, 11, 27, 18, 30, tzinfo=UTC), True),
    (13, datetime(2026, 12, 1, 18, 30, tzinfo=UTC), False),
    (14, datetime(2026, 12, 5, 11, 0, tzinfo=UTC), False),
    (15, datetime(2026, 12, 12, 13, 30, tzinfo=UTC), False),
]


def test_before_a_deadline_nothing_is_in_progress():
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)          # Monday, before the GW13 deadline
    t = timing_from(GAMEWEEKS, now, last_run=now - timedelta(hours=1))
    assert (t.last_finished_gw, t.in_progress_gw, t.next_gw) == (12, None, 13)
    assert not any("being played" in m for m in messages(t, now))


def test_during_a_gameweek_the_user_is_told():
    now = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)          # Tuesday night, GW13 being played
    t = timing_from(GAMEWEEKS, now, last_run=now - timedelta(hours=2))
    assert (t.last_finished_gw, t.in_progress_gw, t.next_gw) == (12, 13, 14)
    text = " ".join(messages(t, now))
    assert "GW13 is being played" in text and "GW14 deadline" in text


def test_deadline_close_gives_a_warning():
    now = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)           # one hour before the GW14 deadline
    t = timing_from(GAMEWEEKS, now, last_run=now - timedelta(hours=1))
    assert any("very close" in m for m in messages(t, now))


def test_old_data_gives_a_warning():
    now = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
    t = timing_from(GAMEWEEKS, now, last_run=now - timedelta(days=3))
    assert any("more than 24 hours old" in m for m in messages(t, now))


def test_projections_from_before_the_deadline_are_flagged():
    now = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)          # GW13 deadline passed, gold still built for GW13
    t = timing_from(GAMEWEEKS, now, last_run=now - timedelta(hours=6))
    assert any("projections start at GW13" in m for m in messages(t, now, projected_from_gw=13))
    assert not any("projections start" in m for m in messages(t, now, projected_from_gw=14))
