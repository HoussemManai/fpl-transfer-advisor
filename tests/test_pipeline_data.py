"""
The Pipeline page's queries, against Postgres inside a transaction that is always rolled back.
Skipped without a database (CI starts one).
"""
import uuid

import pytest

from app import pipeline_data as pdata


@pytest.fixture
def conn():
    try:
        from ingestion.db import connect
        from ingestion.load import ensure_schema
        c = connect()
        ensure_schema(c)
    except Exception as err:
        pytest.skip(f"database not available: {err}")
    with c.transaction(force_rollback=True):
        yield c
    c.close()


def log(conn, run_id, stage, status, minutes_ago):
    conn.execute("""INSERT INTO meta.pipeline_run_log (run_id, stage, status, source_commit, started_at)
                    VALUES (%s, %s, %s, 'abc123', now() + interval '1 day' - %s * interval '1 minute')""",
                 (run_id, stage, status, minutes_ago))


def outcome(conn, run_id):
    runs = pdata.recent_runs(conn, limit=5)
    return runs.loc[runs.source_commit == "abc123", "outcome"].iloc[0]


def test_a_run_is_running_until_its_commit_succeeds(conn):
    run = uuid.uuid4()
    for i, stage in enumerate(["extract", "load", "transform"]):
        log(conn, run, stage, "success", 10 - i)
    log(conn, run, "commit", "running", 1)                    # dbt done, the watermark still being saved
    assert outcome(conn, run) == "running"
    conn.execute("UPDATE meta.pipeline_run_log SET status = 'success' WHERE run_id = %s AND stage = 'commit'", (run,))
    assert outcome(conn, run) == "success"


def test_a_failed_commit_is_a_failed_run(conn):
    run = uuid.uuid4()
    for i, stage in enumerate(["extract", "load", "transform"]):
        log(conn, run, stage, "success", 10 - i)
    log(conn, run, "commit", "failed", 1)
    assert outcome(conn, run) == "failed"


def test_the_chart_routes_add_up_to_the_projection(conn):
    from advisor.service import ALL_ROUTES
    cols = " + ".join(ALL_ROUTES)
    try:
        with conn.transaction():              # a savepoint: a missing table doesn't abort the test transaction
            worst = conn.execute(f"""SELECT max(abs(({cols}) - projected_points_total))
                                     FROM gold.mart_transfer_candidates""").fetchone()[0]
    except Exception as err:
        pytest.skip(f"gold not built: {type(err).__name__}")
    if worst is None:
        pytest.skip("gold not built")
    assert float(worst) < 1e-6
