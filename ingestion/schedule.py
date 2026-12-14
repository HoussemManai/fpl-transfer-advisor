"""
When should the pipeline run? Airflow checks every hour and asks this module.

Rules:
- daily refresh: the last successful run is more than 24 hours old (new results, prices, injury news,
  late corrections)
- before each deadline: in the 3 hours before an FPL deadline, run once if no run happened in that window,
  so the last advice before a deadline uses the freshest data. Midweek gameweeks work the same way,
  because the deadlines come from FPL itself.
- new data at the source: the source repo has a commit the pipeline hasn't processed yet. A cheap check
  (git ls-remote: one line of text, nothing downloaded), so new data arrives within the hour.
- the first run ever: always.

The deadlines come from the FPL API (bootstrap-static, the list of gameweeks). If the API can't be reached,
the deadlines already loaded in silver.gameweeks are used instead.
"""
import json
import logging
import subprocess
import urllib.request
from datetime import datetime, timedelta

log = logging.getLogger("pipeline")

DAILY_EVERY = timedelta(hours=24)
BEFORE_DEADLINE = timedelta(hours=3)
FPL_BOOTSTRAP = "https://fantasy.premierleague.com/api/bootstrap-static/"


def decide(now: datetime, last_success: datetime | None, deadlines: list,
           source_commit: str | None = None, processed_commit: str | None = None) -> tuple[bool, str]:
    """Pure function: (run or not, the reason in plain words).
    source_commit: the source repo's latest commit (None if GitHub couldn't be reached).
    processed_commit: the commit of the last successful run."""
    if last_success is None:
        return True, "first run"
    if source_commit and processed_commit and source_commit != processed_commit:
        return True, f"new commit in the source: {source_commit[:12]} (last processed {processed_commit[:12]})"
    upcoming = sorted(d for d in deadlines if d > now)
    next_deadline = upcoming[0] if upcoming else None
    if next_deadline and next_deadline - now <= BEFORE_DEADLINE and last_success < next_deadline - BEFORE_DEADLINE:
        return True, f"pre-deadline refresh: deadline at {next_deadline:%a %d %b %H:%M} UTC"
    if now - last_success >= DAILY_EVERY:
        return True, f"daily refresh: last successful run {now - last_success} ago"
    return False, (f"up to date: last successful run {now - last_success} ago"
                   + (f", next deadline {next_deadline:%a %d %b %H:%M} UTC" if next_deadline else ""))


def fpl_deadlines(timeout: int = 20) -> list:
    req = urllib.request.Request(FPL_BOOTSTRAP, headers={"User-Agent": "fpl-transfer-advisor"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        events = json.load(resp)["events"]
    return [datetime.fromisoformat(e["deadline_time"].replace("Z", "+00:00")) for e in events if e.get("deadline_time")]


def deadlines(conn) -> tuple[list, str]:
    """Deadlines from the FPL API, or from silver.gameweeks if the API is unreachable."""
    try:
        return fpl_deadlines(), "FPL API"
    except Exception as err:
        log.warning("FPL API unreachable (%s), using the deadlines in silver.gameweeks", err)
        try:
            with conn.transaction():            # a savepoint: a missing table doesn't break the connection
                rows = conn.execute("SELECT deadline_time FROM silver.gameweeks "
                                    "WHERE deadline_time IS NOT NULL").fetchall()
        except Exception as err2:
            log.warning("no deadlines available (%s): deciding on the source commit and the clock only", err2)
            return [], "nowhere (FPL API down, no silver.gameweeks yet)"
        return [r[0] for r in rows], "silver.gameweeks"


def source_commit(repo: str, timeout: int = 30) -> str | None:
    """The latest commit of the source repo, without downloading anything. None if GitHub can't be reached."""
    try:
        out = subprocess.run(["git", "ls-remote", repo, "HEAD"], capture_output=True, text=True,
                             timeout=timeout, check=True).stdout.split()
        return out[0] if out else None
    except Exception as err:
        log.warning("could not read the source's latest commit (%s), deciding on the clock only", err)
        return None


def processed_commit(conn) -> str | None:
    """The source commit of the last successful run (its watermark saved)."""
    row = conn.execute("""SELECT source_commit FROM meta.pipeline_run_log
                          WHERE stage = 'commit' AND status = 'success' AND source_commit IS NOT NULL
                          ORDER BY finished_at DESC LIMIT 1""").fetchone()
    return row[0] if row else None


def last_success(conn) -> datetime | None:
    """When the last run finished: its last step (saving the watermark) succeeded."""
    return conn.execute("""SELECT max(finished_at) FROM meta.pipeline_run_log
                           WHERE stage = 'commit' AND status = 'success'""").fetchone()[0]
