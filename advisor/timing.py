"""
Where the season stands when a verdict is asked for, in plain words for the user.

- which gameweeks the data covers (only finished ones are used)
- whether a gameweek is being played right now (deadline passed, not finished):
  the team is locked for it, its results are not in the data yet
- which deadline the advice is for, and how long is left
- whether the data is old (the pipeline has not run for a while)
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

STALE_AFTER = timedelta(hours=24)
DEADLINE_SOON = timedelta(hours=2)


@dataclass
class Timing:
    last_finished_gw: int | None
    in_progress_gw: int | None        # deadline passed, matches not finished
    next_gw: int | None               # the next deadline the manager can still act on
    next_deadline: datetime | None
    last_run: datetime | None         # last successful pipeline run


def timing_from(gameweeks: list, now: datetime, last_run: datetime | None) -> Timing:
    """gameweeks: (gw, deadline_time, finished) tuples. Pure function, so it can be tested with fixed dates."""
    finished = [gw for gw, _, done in gameweeks if done]
    started = [gw for gw, deadline, done in gameweeks if deadline <= now and not done]
    upcoming = sorted((deadline, gw) for gw, deadline, _ in gameweeks if deadline > now)
    return Timing(
        last_finished_gw=max(finished) if finished else None,
        in_progress_gw=max(started) if started else None,
        next_gw=upcoming[0][1] if upcoming else None,
        next_deadline=upcoming[0][0] if upcoming else None,
        last_run=last_run,
    )


def _when(dt: datetime) -> str:
    return dt.astimezone().strftime("%a %d %b %H:%M")      # the user's local time


def _left(delta: timedelta) -> str:
    hours = int(delta.total_seconds() // 3600)
    if hours >= 24:
        days = hours // 24
        return f"{days} day{'s' if days > 1 else ''} {hours % 24} h"
    return f"{hours} h {int(delta.total_seconds() // 60) % 60} min"


def messages(t: Timing, now: datetime, projected_from_gw: int | None = None) -> list:
    lines = []
    if projected_from_gw and t.next_gw and projected_from_gw < t.next_gw:
        lines.append(f"⚠ The projections start at GW{projected_from_gw}, but that deadline has passed. "
                     f"Run `python -m ingestion run` to move them to GW{t.next_gw}.")
    if t.last_finished_gw:
        lines.append(f"Data: finished gameweeks up to GW{t.last_finished_gw}"
                     + (f" · pipeline last run {_when(t.last_run)}" if t.last_run else ""))
    if t.in_progress_gw:
        lines.append(f"GW{t.in_progress_gw} is being played: its deadline has passed, so your team is locked for it "
                     f"and its results are not in the data yet.")
        lines.append(f"Run the pipeline again once GW{t.in_progress_gw} is finished for advice that includes it.")
    if t.next_gw:
        lines.append(f"This advice is for the GW{t.next_gw} deadline: {_when(t.next_deadline)} "
                     f"({_left(t.next_deadline - now)} left).")
        if t.next_deadline - now < DEADLINE_SOON:
            lines.append("⚠ The deadline is very close: make the transfer in the FPL app now if you agree with it.")
    else:
        lines.append("No deadline left this season.")
    if t.last_run and now - t.last_run > STALE_AFTER:
        lines.append(f"⚠ The data is more than {int(STALE_AFTER.total_seconds() // 3600)} hours old: "
                     f"run `python -m ingestion run` (or trigger the Airflow DAG) first for up-to-date advice.")
    return lines


def load_timing(conn, now: datetime) -> Timing:
    gameweeks = conn.execute("select gw, deadline_time, finished from silver.gameweeks").fetchall()
    # a run counts once its last step (saving the watermark) succeeded: the same marker the scheduler reads
    last_run = conn.execute("""select max(finished_at) from meta.pipeline_run_log
                               where stage = 'commit' and status = 'success'""").fetchone()[0]
    return timing_from(gameweeks, now, last_run)
