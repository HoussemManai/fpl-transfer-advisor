"""
Recovery: what happens when a stage fails, and on the rerun. No database, no Docker: the database calls are
replaced with stand-ins (monkeypatch), and the watermark write is replaced with a spy that records each call.

The rule being tested: the watermark (the file hashes) is saved only after every other stage succeeded.
If it isn't saved, the next run sees the same files as changed and processes them again.
"""
from contextlib import contextmanager

import pytest

import ingestion.__main__ as cli
from ingestion import extract as ex
from ingestion import load as ld
from ingestion import stages as st
from ingestion import transform as tf

COMMIT = "c0ffee" * 6 + "abcd"
CHANGED = [ex.ChangedFile("By Gameweek/GW14/shots.csv", "f" * 64, 120, False)]


class FakeConn:
    def rollback(self): pass
    def commit(self): pass


@pytest.fixture
def pipeline(monkeypatch, tmp_path):
    """Every outside effect replaced. Returns the record of what was called."""
    calls = {"load": 0, "watermark": 0, "dbt_ok": True}

    @contextmanager
    def fake_connect():
        yield FakeConn()

    monkeypatch.setattr(cli, "connect", fake_connect)
    monkeypatch.setattr(ld, "ensure_schema", lambda conn: None)
    monkeypatch.setattr(st, "log_stage_start", lambda *a, **k: None)
    monkeypatch.setattr(st, "log_stage_end", lambda *a, **k: None)
    monkeypatch.setattr(st, "state_path", lambda run_id: tmp_path / "runs" / f"{run_id}.json")
    monkeypatch.setattr(ex, "sync_source", lambda: COMMIT)
    monkeypatch.setattr(ex, "extract", lambda conn, commit, full=False: (CHANGED, 156))
    monkeypatch.setattr(ex, "raw_commit_dir", lambda commit: tmp_path / "raw")

    def fake_load(*a, **k):
        calls["load"] += 1
        return ld.LoadResult(rows_read=120, rows_valid=120, files_loaded=1)

    def fake_dbt():
        ok = calls["dbt_ok"]
        return tf.DbtResult(ok, 33 if ok else 30, 1, 0 if ok else 3, "dbt build: test result")

    def fake_watermark(conn, changed, commit):
        calls["watermark"] += 1

    monkeypatch.setattr(ld, "load", fake_load)
    monkeypatch.setattr(tf, "run_dbt", fake_dbt)
    monkeypatch.setattr(ex, "commit_state", fake_watermark)
    return calls


def test_failed_extract_stops_before_load_and_watermark(pipeline, monkeypatch):
    def download_fails():
        raise RuntimeError("GitHub unreachable")
    monkeypatch.setattr(ex, "sync_source", download_fails)
    assert cli.run() == 1
    assert pipeline["load"] == 0
    assert pipeline["watermark"] == 0              # nothing marked as done


def test_failed_dbt_keeps_the_watermark_and_a_rerun_saves_it(pipeline):
    pipeline["dbt_ok"] = False
    assert cli.run() == 1
    assert pipeline["load"] == 1
    assert pipeline["watermark"] == 0              # the files stay "changed" for the next run

    pipeline["dbt_ok"] = True                      # the cause is fixed: rerun
    assert cli.run() == 0
    assert pipeline["load"] == 2                   # the same files are loaded again (upserts: safe)
    assert pipeline["watermark"] == 1


def test_airflow_stages_keep_the_run_state_until_the_watermark_is_saved(pipeline, monkeypatch):
    run_id = "4f3c2b1a-0000-4000-8000-000000000001"
    assert cli.stage("extract", run_id, full=False) == 0
    state = st.state_path(run_id)
    assert state.exists()

    def load_fails(*a, **k):
        raise RuntimeError("database went away")
    monkeypatch.setattr(ld, "load", load_fails)
    assert cli.stage("load", run_id, full=False) == 1
    assert state.exists()                          # kept: Airflow's retry of load needs it
    assert pipeline["watermark"] == 0

    monkeypatch.setattr(ld, "load", lambda *a, **k: ld.LoadResult(files_loaded=1))   # the retry works
    assert cli.stage("load", run_id, full=False) == 0
    assert cli.stage("transform", run_id, full=False) == 0
    assert cli.stage("commit", run_id, full=False) == 0
    assert pipeline["watermark"] == 1
    assert not state.exists()                      # removed once the watermark is saved


def test_failed_watermark_write_is_not_a_success(pipeline, monkeypatch):
    run_id = "4f3c2b1a-0000-4000-8000-000000000002"
    for name in ("extract", "load", "transform"):
        assert cli.stage(name, run_id, full=False) == 0

    def write_fails(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(ex, "commit_state", write_fails)
    logged = []
    monkeypatch.setattr(st, "log_stage_end", lambda conn, rid, stage, status, **k: logged.append((stage, status)))
    assert cli.stage("commit", run_id, full=False) == 1
    assert logged == [("commit", "failed")]        # no success marker: the scheduler won't count this run as done
    assert st.state_path(run_id).exists()          # the commit task can be retried
