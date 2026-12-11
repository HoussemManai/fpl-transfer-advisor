"""
Command line entry point.

    python -m ingestion run          # one pipeline run, all stages (only new or changed files)
    python -m ingestion run --full   # reprocess every file (backfill)
    python -m ingestion transform    # only rebuild the gold layer with dbt
    python -m ingestion status       # last runs and state summary

Used by Airflow, one stage per task (each with its own retries):

    python -m ingestion should-run [--force]       # exit 0 + prints a new run id, or exit 99 = skip this hour
    python -m ingestion extract   --run-id <id> [--full]
    python -m ingestion load      --run-id <id>
    python -m ingestion transform --run-id <id>
    python -m ingestion commit    --run-id <id>    # save the watermark (file hashes): the last step
"""
import argparse
import logging
import sys
import uuid
from datetime import datetime, timezone

from . import schedule
from . import stages as st
from .config import settings
from .db import connect

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s")
log = logging.getLogger("pipeline")

SKIP = 99   # Airflow's BashOperator marks a task as skipped when it exits with 99


def run(full: bool = False) -> int:
    """All stages in one process. The watermark is saved only after the last stage succeeded."""
    run_id = uuid.uuid4()
    with connect() as conn:
        log.info("run %s started", run_id)
        try:
            commit, changed, _ = st.do_extract(conn, run_id, full)
            st.do_load(conn, run_id, commit, changed, full)
        except Exception:
            return 1
        if not st.do_transform(conn, run_id, commit):
            log.error("watermark NOT moved: the next run retries these files")
            return 1
        try:
            st.do_commit(conn, run_id, commit, changed)
        except Exception:
            return 1
        log.info("run %s finished", run_id)
        return 0


def transform(conn, run_id, commit) -> int:
    return 0 if st.do_transform(conn, run_id, commit) else 1


def should_run(force: bool) -> int:
    with connect() as conn:
        now = datetime.now(timezone.utc)
        times, source = schedule.deadlines(conn)
        latest = None if force else schedule.source_commit(settings.source_repo)
        go, reason = (True, "started by hand") if force else schedule.decide(
            now, schedule.last_success(conn), times, latest, schedule.processed_commit(conn))
    log.info("%s (deadlines from %s)", reason, source)
    if not go:
        return SKIP
    print(uuid.uuid4(), flush=True)   # the last line of output: the run id the next tasks use (XCom)
    return 0


def stage(name: str, run_id: str, full: bool) -> int:
    with connect() as conn:
        try:
            if name == "extract":
                commit, changed, checked = st.do_extract(conn, run_id, full)
                st.save_state(run_id, commit, changed, checked, full)
                return 0
            commit, changed, _ = st.read_state(run_id)
            if name == "load":
                st.do_load(conn, run_id, commit, changed, st.read_full(run_id))
                return 0
            if name == "transform":
                return 0 if st.do_transform(conn, run_id, commit) else 1
            if name == "commit":
                st.do_commit(conn, run_id, commit, changed)
                st.state_path(run_id).unlink(missing_ok=True)
                return 0
        except Exception:
            return 1
    return 2


def status() -> int:
    with connect() as conn:
        rows = conn.execute(
            """SELECT started_at, stage, status, files_checked, files_changed, rows_read, rows_quarantined,
                      left(source_commit, 12), rows_valid
               FROM meta.pipeline_run_log ORDER BY started_at DESC, stage LIMIT 12""").fetchall()
        print(f"{'started (UTC)':<20} {'stage':<9} {'status':<8} {'checked':>7} {'files':>6} {'rows':>7} {'quarant.':>8}  commit")
        for r in rows:
            line = f"{r[0]:%Y-%m-%d %H:%M:%S}  {r[1]:<9} {r[2]:<8} "
            if r[1] == "transform":   # dbt has no files or rows: show its test results instead
                line += f"{'dbt: ' + str(r[8] or 0) + ' passed, ' + str(r[6] or 0) + ' warn':>31}"
            else:
                line += f"{r[3] or 0:>7} {r[4] or 0:>6} {r[5] or 0:>7} {r[6] or 0:>8}"
            print(f"{line}  {r[7]}")
        n = conn.execute("SELECT count(*) FROM meta.pipeline_state").fetchone()[0]
        print(f"\nfiles tracked in pipeline_state: {n}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m ingestion")
    ap.add_argument("command", nargs="?", default="run",
                    choices=["run", "status", "transform", "should-run", "extract", "load", "commit"])
    ap.add_argument("--run-id", help="the run id from should-run (Airflow)")
    ap.add_argument("--full", action="store_true", help="reprocess every file")
    ap.add_argument("--force", action="store_true", help="should-run: run even if the data is up to date")
    a = ap.parse_args()
    if a.command == "run":
        return run(full=a.full)
    if a.command == "status":
        return status()
    if a.command == "should-run":
        return should_run(a.force)
    if a.command == "transform" and not a.run_id:
        with connect() as c:
            return transform(c, uuid.uuid4(), None)
    if not a.run_id:
        ap.error(f"{a.command} needs --run-id")
    return stage(a.command, a.run_id, a.full)


if __name__ == "__main__":
    sys.exit(main())
