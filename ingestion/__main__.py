"""
Command line entry point.

    python -m ingestion run        # one pipeline run (only new or changed files)
    python -m ingestion run --full # reprocess every file (backfill)
    python -m ingestion transform  # only rebuild the gold layer with dbt
    python -m ingestion status     # last runs and state summary
"""
import logging
import sys
import uuid

from . import extract as ex
from . import load as ld
from . import transform as tf
from .db import connect, log_stage_end, log_stage_start

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s")
log = logging.getLogger("pipeline")


def run(full: bool = False) -> int:
    run_id = uuid.uuid4()
    with connect() as conn:
        log.info("run %s started", run_id)
        log_stage_start(conn, run_id, "extract")
        try:
            commit = ex.sync_source()
            changed, checked = ex.extract(conn, commit, full=full)
        except Exception as err:
            log_stage_end(conn, run_id, "extract", "failed", error=str(err))
            log.error("extract failed: %s", err)
            return 1

        if not changed:
            log_stage_end(conn, run_id, "extract", "skipped", source_commit=commit, files_checked=checked, files_changed=0)
            log.info("no changed files at commit %s, nothing to load", commit[:12])
            return transform(conn, run_id, commit)

        rows = sum(c.rows for c in changed)
        log_stage_end(conn, run_id, "extract", "success", source_commit=commit, files_checked=checked,
                      files_changed=len(changed), rows_read=rows)
        log.info("commit %s: %s of %s files changed (%s new), %s rows saved to the raw layer",
                 commit[:12], len(changed), checked, sum(c.is_new for c in changed), rows)

        # validate + load into the clean (silver) layer
        log_stage_start(conn, run_id, "load")
        try:
            res = ld.load(conn, run_id, ex.raw_commit_dir(commit), [c.path for c in changed], commit)
        except Exception as err:
            conn.rollback()
            log_stage_end(conn, run_id, "load", "failed", source_commit=commit, error=str(err))
            log.error("load failed, watermark NOT moved (next run retries these files): %s", err)
            return 1
        log_stage_end(conn, run_id, "load", "success", source_commit=commit, files_changed=res.files_loaded,
                      rows_read=res.rows_read, rows_valid=res.rows_valid,
                      rows_quarantined=res.rows_quarantined, rows_written=res.rows_valid)
        log.info("load: %s files, %s rows read, %s loaded, %s quarantined",
                 res.files_loaded, res.rows_read, res.rows_valid, res.rows_quarantined)

        if transform(conn, run_id, commit) != 0:
            log.error("watermark NOT moved: the next run retries these files")
            return 1

        # The watermark moves only after the last stage succeeded.
        ex.commit_state(conn, changed, commit)
        log.info("run %s finished", run_id)
        return 0


def transform(conn, run_id, commit) -> int:
    """Build the gold layer with dbt (models + tests)."""
    log_stage_start(conn, run_id, "transform", commit)
    res = tf.run_dbt()
    log_stage_end(conn, run_id, "transform", "success" if res.ok else "failed", source_commit=commit,
                  error=None if res.ok else res.summary,
                  rows_valid=res.passed, rows_quarantined=res.warned)   # for dbt: tests passed / warnings
    (log.info if res.ok else log.error)(res.summary)
    return 0 if res.ok else 1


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


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "run":
        sys.exit(run(full="--full" in sys.argv))
    if cmd == "status":
        sys.exit(status())
    if cmd == "transform":
        with connect() as c:
            sys.exit(transform(c, uuid.uuid4(), None))
    print("usage: python -m ingestion [run [--full] | transform | status]")
    sys.exit(2)
