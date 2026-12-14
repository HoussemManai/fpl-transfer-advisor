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


# --- should-run when the FPL API is down -----------------------------------------------------------

from contextlib import contextmanager

import ingestion.__main__ as cli
from ingestion import schedule


def api_down():
    raise ConnectionError("FPL API unreachable")


def test_a_forced_run_needs_neither_the_api_nor_the_database(monkeypatch, capsys):
    monkeypatch.setattr(schedule, "fpl_deadlines", api_down)
    def no_db():
        raise AssertionError("a forced run must not need the database")
    monkeypatch.setattr(cli, "connect", no_db)
    assert cli.should_run(force=True) == 0
    assert len(capsys.readouterr().out.strip().splitlines()[-1]) == 36     # the run id for the next tasks


def test_the_first_run_starts_without_looking_up_deadlines(monkeypatch):
    @contextmanager
    def fake_connect():
        yield object()
    monkeypatch.setattr(cli, "connect", fake_connect)
    monkeypatch.setattr(schedule, "last_success", lambda conn: None)         # nothing has ever run
    def no_deadlines(conn):
        raise AssertionError("the first run must not need deadlines")
    monkeypatch.setattr(schedule, "deadlines", no_deadlines)
    assert cli.should_run(force=False) == 0


def test_no_deadlines_anywhere_falls_back_to_commit_and_clock(monkeypatch):
    class NoSilver:
        @contextmanager
        def transaction(self):
            yield
        def execute(self, *a, **k):
            raise RuntimeError('relation "silver.gameweeks" does not exist')
    monkeypatch.setattr(schedule, "fpl_deadlines", api_down)
    times, source = schedule.deadlines(NoSilver())
    assert times == [] and source.startswith("nowhere")
