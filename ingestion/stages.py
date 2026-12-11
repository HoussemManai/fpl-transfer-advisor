"""
The pipeline stages, shared by the two ways of running the pipeline:

- all at once, in one process:  python -m ingestion run              (by hand)
- one stage per command:        python -m ingestion extract --run-id <id>   then load, transform, commit
                                (used by Airflow, so each stage is its own task with its own retries)

Each Airflow task is a separate process, so the stages pass on what they need (the source commit, the changed
files) through a small run-state file: data/runs/<run_id>.json. It is removed once the watermark is saved.
"""
import json
import logging
from dataclasses import asdict
from pathlib import Path

from . import extract as ex
from . import load as ld
from . import transform as tf
from .config import settings
from .db import log_stage_end, log_stage_start

log = logging.getLogger("pipeline")


def state_path(run_id) -> Path:
    return settings.data_dir / "runs" / f"{run_id}.json"


def save_state(run_id, commit: str, changed: list, checked: int, full: bool = False) -> None:
    path = state_path(run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"commit": commit, "checked": checked, "full": full,
                               "changed": [asdict(c) for c in changed]}))
    tmp.replace(path)


def read_state(run_id) -> tuple[str, list, int]:
    data = json.loads(state_path(run_id).read_text())
    return data["commit"], [ex.ChangedFile(**c) for c in data["changed"]], data["checked"]


def read_full(run_id) -> bool:
    """Was this run started as a full reload? (Then load also removes rows no current file contains.)"""
    return bool(json.loads(state_path(run_id).read_text()).get("full", False))


def do_extract(conn, run_id, full: bool = False) -> tuple[str, list, int]:
    """Sync the source, hash the files, copy the changed ones to raw. Raises if it fails (logged)."""
    ld.ensure_schema(conn)           # every run brings the tables up to date, even when nothing is loaded
    log_stage_start(conn, run_id, "extract")
    try:
        commit = ex.sync_source()
        changed, checked = ex.extract(conn, commit, full=full)
    except Exception as err:
        log_stage_end(conn, run_id, "extract", "failed", error=str(err))
        log.error("extract failed: %s", err)
        raise
    if not changed:
        log_stage_end(conn, run_id, "extract", "skipped", source_commit=commit, files_checked=checked, files_changed=0)
        log.info("no changed files at commit %s, nothing to load", commit[:12])
    else:
        rows = sum(c.rows for c in changed)
        log_stage_end(conn, run_id, "extract", "success", source_commit=commit, files_checked=checked,
                      files_changed=len(changed), rows_read=rows)
        log.info("commit %s: %s of %s files changed (%s new), %s rows saved to the raw layer",
                 commit[:12], len(changed), checked, sum(c.is_new for c in changed), rows)
    return commit, changed, checked


def do_load(conn, run_id, commit: str, changed: list, full: bool = False):
    """Validate the changed files and upsert them into silver. Returns None when there is nothing to load."""
    if not changed:
        return None
    log_stage_start(conn, run_id, "load", commit)
    try:
        res = ld.load(conn, run_id, ex.raw_commit_dir(commit), [c.path for c in changed], commit, full=full)
    except Exception as err:
        conn.rollback()
        log_stage_end(conn, run_id, "load", "failed", source_commit=commit, error=str(err))
        log.error("load failed, watermark NOT moved (the next run retries these files): %s", err)
        raise
    log_stage_end(conn, run_id, "load", "success", source_commit=commit, files_changed=res.files_loaded,
                  rows_read=res.rows_read, rows_valid=res.rows_valid,
                  rows_quarantined=res.rows_quarantined, rows_written=res.rows_valid, rows_removed=res.rows_removed)
    log.info("load: %s files, %s rows read, %s loaded, %s quarantined, %s withdrawn rows removed",
             res.files_loaded, res.rows_read, res.rows_valid, res.rows_quarantined, res.rows_removed)
    return res


def do_transform(conn, run_id, commit: str | None) -> bool:
    """Build the gold layer with dbt (models + tests)."""
    log_stage_start(conn, run_id, "transform", commit)
    res = tf.run_dbt()
    log_stage_end(conn, run_id, "transform", "success" if res.ok else "failed", source_commit=commit,
                  error=None if res.ok else res.summary,
                  rows_valid=res.passed, rows_quarantined=res.warned)   # for dbt: tests passed / warnings
    (log.info if res.ok else log.error)(res.summary)
    return res.ok


def do_commit(conn, run_id, commit: str, changed: list) -> None:
    """Save the new file hashes (the watermark). Only called after every other stage succeeded.
    Its 'commit' row in the run log is the run's success marker: the scheduler only counts a run as done
    once this row says success, so a run whose watermark failed to save is retried."""
    log_stage_start(conn, run_id, "commit", commit)
    try:
        if changed:
            ex.commit_state(conn, changed, commit)
    except Exception as err:
        conn.rollback()
        log_stage_end(conn, run_id, "commit", "failed", source_commit=commit, error=str(err))
        log.error("watermark NOT saved: %s", err)
        raise
    log_stage_end(conn, run_id, "commit", "success", source_commit=commit, files_changed=len(changed))
    log.info("watermark saved: %s file hashes at commit %s", len(changed), commit[:12])
