"""
Command line entry point.

    python -m ingestion run       # one pipeline run
    python -m ingestion status    # last runs and state summary
"""
import logging
import sys
import uuid

from . import extract as ex
from .db import connect, log_stage_end, log_stage_start

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s")
log = logging.getLogger("pipeline")


def run() -> int:
    run_id = uuid.uuid4()
    with connect() as conn:
        log.info("run %s started", run_id)
        log_stage_start(conn, run_id, "extract")
        try:
            commit = ex.sync_source()
            changed, checked = ex.extract(conn, commit)
        except Exception as err:
            log_stage_end(conn, run_id, "extract", "failed", error=str(err))
            log.error("extract failed: %s", err)
            return 1

        if not changed:
            log_stage_end(conn, run_id, "extract", "skipped", source_commit=commit, files_checked=checked, files_changed=0)
            log.info("no changed files at commit %s, nothing to do", commit[:12])
            return 0

        rows = sum(c.rows for c in changed)
        log_stage_end(conn, run_id, "extract", "success", source_commit=commit, files_checked=checked,
                      files_changed=len(changed), rows_read=rows)
        log.info("commit %s: %s of %s files changed (%s new), %s rows saved to the raw layer",
                 commit[:12], len(changed), checked, sum(c.is_new for c in changed), rows)

        # Later stages (validate, load, transform) come here in the next steps.
        # The watermark moves only after the last stage succeeded.
        ex.commit_state(conn, changed, commit)
        log.info("run %s finished", run_id)
        return 0


def status() -> int:
    with connect() as conn:
        rows = conn.execute(
            """SELECT started_at, stage, status, files_checked, files_changed, rows_read, left(source_commit, 12)
               FROM meta.pipeline_run_log ORDER BY started_at DESC LIMIT 10""").fetchall()
        print(f"{'started':<20} {'stage':<8} {'status':<8} {'checked':>7} {'changed':>7} {'rows':>7}  commit")
        for r in rows:
            print(f"{r[0]:%Y-%m-%d %H:%M:%S}  {r[1]:<8} {r[2]:<8} {r[3]:>7} {r[4]:>7} {r[5]:>7}  {r[6]}")
        n = conn.execute("SELECT count(*) FROM meta.pipeline_state").fetchone()[0]
        print(f"\nfiles tracked in pipeline_state: {n}")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    sys.exit({"run": run, "status": status}.get(cmd, lambda: print("usage: python -m ingestion [run|status]") or 2)())
