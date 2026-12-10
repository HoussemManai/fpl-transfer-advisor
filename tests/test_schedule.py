"""When the pipeline runs: on a new source commit, daily, and once in the 3 hours before each FPL deadline.
Fixed dates and commits, no network."""
from datetime import datetime, timedelta, timezone

from ingestion.schedule import decide

UTC = timezone.utc
DEADLINES = [datetime(2026, 12, 12, 13, 30, tzinfo=UTC),   # GW15, Saturday
             datetime(2026, 12, 16, 18, 30, tzinfo=UTC)]   # GW16, a midweek gameweek


def test_first_run_always_runs():
    assert decide(datetime(2026, 12, 10, 9, 0, tzinfo=UTC), None, DEADLINES)[0]


def test_up_to_date_does_not_run():
    now = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    go, reason = decide(now, now - timedelta(hours=5), DEADLINES)
    assert not go and "up to date" in reason


def test_daily_refresh_after_24_hours():
    now = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    go, reason = decide(now, now - timedelta(hours=25), DEADLINES)
    assert go and "daily" in reason


def test_runs_once_in_the_3_hours_before_a_deadline():
    now = datetime(2026, 12, 12, 11, 0, tzinfo=UTC)                        # 2.5 h before the GW15 deadline
    go, reason = decide(now, now - timedelta(hours=6), DEADLINES)          # last run before the window
    assert go and "pre-deadline" in reason
    assert not decide(now, now - timedelta(minutes=30), DEADLINES)[0]      # already ran inside the window


def test_midweek_deadline_is_handled_the_same_way():
    now = datetime(2026, 12, 16, 16, 0, tzinfo=UTC)                        # 2.5 h before a Wednesday deadline
    assert decide(now, now - timedelta(hours=10), DEADLINES)[0]


def test_no_deadline_left_still_refreshes_daily():
    now = datetime(2027, 6, 1, 9, 0, tzinfo=UTC)                           # after the season
    assert not decide(now, now - timedelta(hours=2), DEADLINES)[0]
    assert decide(now, now - timedelta(hours=30), DEADLINES)[0]


def test_new_commit_at_the_source_runs():
    now = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    go, reason = decide(now, now - timedelta(hours=2), DEADLINES, "b" * 40, "a" * 40)
    assert go and "new commit" in reason


def test_same_commit_does_not_run():
    now = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    assert not decide(now, now - timedelta(hours=2), DEADLINES, "a" * 40, "a" * 40)[0]


def test_github_unreachable_falls_back_to_the_clock():
    now = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    assert not decide(now, now - timedelta(hours=2), DEADLINES, None, "a" * 40)[0]
    assert decide(now, now - timedelta(hours=25), DEADLINES, None, "a" * 40)[0]
