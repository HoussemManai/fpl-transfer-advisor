"""
Command line entry point.

    python -m ingestion run          # one pipeline run, all stages (only new or changed files)
    python -m ingestion run --full   # reprocess every file (backfill)
    python -m ingestion transform    # only rebuild the gold layer with dbt
    python -m ingestion status       # last runs, why a failed stage failed, last successful run
    python -m ingestion quarantine   # rejected rows per rule and file, with examples [--rule R] [--file F] [--examples N]
    python -m ingestion confirm-deleted --path "<path>"   # the source really withdrew this file: remove its rows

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

import psycopg

from . import load as ld
from . import schedule
from . import stages as st
from .config import settings
from .db import connect, db_down_message
from .load import ensure_schema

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
    """Exit 0 and print a run id when the pipeline should run, exit SKIP otherwise.
    A forced run and the first run ever don't depend on anything outside: not the FPL API (it may be down)
    and not silver.gameweeks (it doesn't exist before the first load)."""
    if force:
        log.info("started by hand")
    else:
        with connect() as conn:
            last = schedule.last_success(conn)
            if last is None:
                go, reason, source = True, "first run", "not needed"
            else:
                times, source = schedule.deadlines(conn)
                go, reason = schedule.decide(datetime.now(timezone.utc), last, times,
                                             schedule.source_commit(settings.source_repo),
                                             schedule.processed_commit(conn))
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


def status(limit: int = 12) -> int:
    """The last runs stage by stage, why a failed stage failed, and what is in quarantine."""
    with connect() as conn:
        ensure_schema(conn)          # adds columns from newer versions (rows_removed) even if no load ran since
        rows = conn.execute(
            """SELECT started_at, stage, status, files_checked, files_changed, rows_read, rows_quarantined,
                      left(source_commit, 12), rows_valid, coalesce(rows_removed, 0), error_message
               FROM meta.pipeline_run_log ORDER BY started_at DESC, stage LIMIT %s""", (limit,)).fetchall()
        print(f"{'started (UTC)':<20} {'stage':<9} {'status':<8} {'checked':>7} {'files':>6} {'rows':>7} "
              f"{'quarant.':>8} {'removed':>7}  commit")
        for r in rows:
            line = f"{r[0]:%Y-%m-%d %H:%M:%S}  {r[1]:<9} {r[2]:<8} "
            if r[1] == "transform":   # dbt has no files or rows: show its test results instead
                line += f"{'dbt: ' + str(r[8] or 0) + ' passed, ' + str(r[6] or 0) + ' warn':>39}"
            else:
                line += f"{r[3] or 0:>7} {r[4] or 0:>6} {r[5] or 0:>7} {r[6] or 0:>8} {r[9]:>7}"
            print(f"{line}  {r[7]}")
        failed = [r for r in rows if r[2] == "failed"]
        if failed:
            print("\nwhy it failed:")
            for r in failed:
                print(f"  {r[0]:%Y-%m-%d %H:%M} {r[1]}: {(r[10] or 'no message')[:300]}")
        last_ok = conn.execute("""SELECT max(finished_at), (array_agg(left(source_commit, 12) ORDER BY finished_at DESC))[1]
                                  FROM meta.pipeline_run_log WHERE stage = 'commit' AND status = 'success'""").fetchone()
        n = conn.execute("SELECT count(*) FROM meta.pipeline_state").fetchone()[0]
        q = conn.execute("SELECT count(*) FROM meta.quarantine_records").fetchone()[0]
        print(f"\nlast successful run: {f'{last_ok[0]:%Y-%m-%d %H:%M} UTC, source commit {last_ok[1]}' if last_ok[0] else 'none yet'}")
        print(f"files tracked: {n} · rows in quarantine: {q} (details: python -m ingestion quarantine)")
        missing = conn.execute("SELECT source_path, rows_kept, first_missing_at FROM meta.missing_files "
                               "ORDER BY 1").fetchall()
        if missing:
            print("\nfiles missing from the source (rows kept until you confirm the deletion):")
            for p, n, since in missing:
                print(f"  {p}: {n} rows kept, missing since {since:%Y-%m-%d %H:%M} UTC")
            print('  if the source really withdrew one: python -m ingestion confirm-deleted --path "<path>"')
    return 0


def quarantine_report(rule: str | None = None, file: str | None = None, examples: int = 5) -> int:
    """What is in quarantine: counts per rule and per file, then a few example rows to investigate."""
    where, params = ["true"], []
    if rule:
        where.append("failed_rule = %s"); params.append(rule)
    if file:
        where.append("source_file ILIKE %s"); params.append(f"%{file}%")
    cond = " AND ".join(where)
    with connect() as conn:
        by_rule = conn.execute(f"""SELECT failed_rule, count(*), count(DISTINCT source_file), min(quarantined_at)
                                   FROM meta.quarantine_records WHERE {cond} GROUP BY 1 ORDER BY 2 DESC""",
                               params).fetchall()
        if not by_rule:
            print("nothing in quarantine" + (" for this filter" if rule or file else ""))
            return 0
        print(f"{'rule':<28} {'rows':>6} {'files':>6}  first seen (UTC)")
        for r in by_rule:
            print(f"{r[0]:<28} {r[1]:>6} {r[2]:>6}  {r[3]:%Y-%m-%d %H:%M}")
        by_file = conn.execute(f"""SELECT source_file, count(*) FROM meta.quarantine_records WHERE {cond}
                                   GROUP BY 1 ORDER BY 2 DESC LIMIT 10""", params).fetchall()
        print(f"\n{'file (top 10)':<60} {'rows':>6}")
        for f, c in by_file:
            print(f"{f[-60:]:<60} {c:>6}")
        sample = conn.execute(f"""SELECT source_file, left(commit_sha, 12), failed_rule, row_data
                                  FROM meta.quarantine_records WHERE {cond}
                                  ORDER BY quarantined_at DESC, id DESC LIMIT %s""", params + [examples]).fetchall()
        if not sample:
            return 0
        print(f"\n{len(sample)} example rows (newest first), as they were in the source:")
        first = ["match_id", "gw", "player_id", "minute", "outcome", "xg"]      # the fields that identify a row
        for f, sha, r, data in sample:
            keys = [k for k in first if k in data] + [k for k in data if k not in first]
            fields = ", ".join(f"{k}={data[k]}" for k in keys)
            print(f"  [{r}] {'/'.join(f.split('/')[-2:])} @ {sha}: {fields[:200]}")
    return 0


def confirm_deleted(path: str | None) -> int:
    """Remove the silver rows of one file the source withdrew. The exact path is the confirmation."""
    if not path:
        print('confirm-deleted needs the exact file path: --path "<path>" (see python -m ingestion status)',
              file=sys.stderr)
        return 2
    if (settings.source_dir / "data" / settings.season / path).exists():
        print(f"{path} is still in the source checkout: not deleting anything", file=sys.stderr)
        return 2
    with connect() as conn:
        try:
            removed = ld.confirm_deleted(conn, path)
        except ld.NotConfirmable as err:
            print(err, file=sys.stderr)
            return 2
    print(f"{path}: {removed} rows removed from silver. Rebuild gold with: python -m ingestion transform")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m ingestion")
    ap.add_argument("command", nargs="?", default="run",
                    choices=["run", "status", "quarantine", "transform", "should-run", "extract", "load", "commit",
                             "confirm-deleted"])
    ap.add_argument("--run-id", help="the run id from should-run (Airflow)")
    ap.add_argument("--full", action="store_true", help="reprocess every file")
    ap.add_argument("--force", action="store_true", help="should-run: run even if the data is up to date")
    ap.add_argument("--rule", help="quarantine: only this rule, e.g. 'shot without player'")
    ap.add_argument("--file", help="quarantine: only files whose path contains this, e.g. GW14")
    ap.add_argument("--path", help="confirm-deleted: the exact path of the file the source withdrew")
    ap.add_argument("--examples", type=int, default=5, help="quarantine: how many example rows to show")
    a = ap.parse_args()
    if a.command == "run":
        return run(full=a.full)
    if a.command == "status":
        return status()
    if a.command == "quarantine":
        if a.examples < 0:                      # checked before connecting to the database
            print("--examples must be zero or greater", file=sys.stderr)
            return 2
        return quarantine_report(a.rule, a.file, a.examples)
    if a.command == "confirm-deleted":
        return confirm_deleted(a.path)
    if a.command == "should-run":
        return should_run(a.force)
    if a.command == "transform" and not a.run_id:
        with connect() as c:
            return transform(c, uuid.uuid4(), None)
    if not a.run_id:
        ap.error(f"{a.command} needs --run-id")
    return stage(a.command, a.run_id, a.full)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except psycopg.OperationalError as err:       # the database is down: one clear line, not a traceback
        print(db_down_message(err), file=sys.stderr)
        sys.exit(2)
