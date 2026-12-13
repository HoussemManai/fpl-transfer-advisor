"""
Read-only queries for the dashboard's Pipeline page: runs, volume per layer, quarantine, accuracy.
Each function takes an open connection and returns plain values or a DataFrame, so it can be tested
without Streamlit.
"""
from pathlib import Path

import pandas as pd

from ingestion.config import settings

SILVER = ["players", "teams", "gameweeks", "team_history", "player_gameweek", "fixtures", "player_match", "shots"]
GOLD = ["mart_player_projection", "mart_transfer_candidates", "mart_fixture_ticker", "fct_prediction_history",
        "mart_prediction_accuracy"]


def frame(conn, sql: str, params: tuple = ()) -> pd.DataFrame:
    """Query result as a DataFrame. Postgres NUMERIC arrives as Decimal: turned into float, counts into Int64."""
    cur = conn.execute(sql, params)
    df = pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])
    for col in df.columns:
        sample = df[col].dropna()
        if sample.empty or isinstance(sample.iloc[0], (str, dict, bool)) or hasattr(sample.iloc[0], "tzinfo"):
            continue
        num = pd.to_numeric(df[col], errors="coerce")
        df[col] = num.astype("Int64") if (num.dropna() % 1 == 0).all() and "mae" not in col \
            and "corr" not in col and "mean" not in col else num.astype(float)
    return df


def last_success(conn) -> tuple:
    """(finished_at, source commit) of the last run whose watermark was saved, or (None, None)."""
    return conn.execute("""SELECT max(finished_at),
                                  (array_agg(left(source_commit, 12) ORDER BY finished_at DESC))[1]
                           FROM meta.pipeline_run_log WHERE stage = 'commit' AND status = 'success'""").fetchone()


def recent_runs(conn, limit: int = 15) -> pd.DataFrame:
    """One row per run: when, the commit, and the outcome of each stage."""
    return frame(conn, """
        SELECT min(started_at) AS started_utc,
               left(max(source_commit), 12) AS source_commit,
               max(files_changed) FILTER (WHERE stage = 'extract') AS files_changed,
               max(rows_read) FILTER (WHERE stage = 'load') AS rows_read,
               max(rows_quarantined) FILTER (WHERE stage = 'load') AS quarantined,
               max(coalesce(rows_removed, 0)) FILTER (WHERE stage = 'load') AS removed,
               max(rows_valid) FILTER (WHERE stage = 'transform') AS dbt_tests_passed,
               CASE WHEN bool_or(status = 'failed') THEN 'failed'
                    WHEN bool_or(status = 'running') THEN 'running'          -- e.g. dbt done, commit still going
                    WHEN bool_and(stage = 'transform') THEN 'dbt only'
                    WHEN bool_or(stage = 'commit' AND status = 'success') THEN 'success'
                    -- runs logged before the commit stage existed (before 11 Dec): no success marker at all
                    WHEN bool_and(stage <> 'commit') AND bool_or(stage = 'transform' AND status = 'success')
                         THEN 'success (old log)'
                    ELSE 'partial' END AS outcome,
               max(error_message) AS error
        FROM meta.pipeline_run_log
        GROUP BY run_id ORDER BY min(started_at) DESC LIMIT %s""", (limit,))


def volume(conn) -> pd.DataFrame:
    """Rows per table in silver and gold, plus the raw files on disk."""
    rows = []
    raw = Path(settings.data_dir) / "raw"
    files = [p for p in raw.rglob("*") if p.is_file()] if raw.exists() else []
    commits = {p.name for p in raw.glob("season=*/commit=*")} if raw.exists() else set()
    rows.append(("raw (files on disk)", f"{len(commits)} source commits", len(files),
                 round(sum(p.stat().st_size for p in files) / 1e6, 1)))
    for layer, tables in (("silver", SILVER), ("gold", GOLD)):
        for t in tables:
            try:
                n = conn.execute(f"SELECT count(*) FROM {layer}.{t}").fetchone()[0]
            except Exception:                           # a model not built yet: show it as missing
                conn.rollback()
                n = None
            rows.append((layer, t, n, None))
    q = conn.execute("SELECT count(*) FROM meta.quarantine_records").fetchone()[0]
    rows.append(("meta", "quarantine_records", q, None))
    df = pd.DataFrame(rows, columns=["layer", "table", "rows", "size_mb"])
    return df.astype({"rows": "Int64", "size_mb": "Float64"})


def quarantine_by_rule(conn) -> pd.DataFrame:
    return frame(conn, """SELECT failed_rule AS rule, count(*) AS rows, count(DISTINCT source_file) AS files
                          FROM meta.quarantine_records GROUP BY 1 ORDER BY 2 DESC""")


def quarantine_by_file(conn) -> pd.DataFrame:
    df = frame(conn, """SELECT source_file, count(*) AS rows FROM meta.quarantine_records
                        GROUP BY 1 ORDER BY 2 DESC""")
    df["file"] = df.source_file.map(lambda f: "/".join(f.split("/")[-2:]))
    return df


def quarantine_examples(conn, limit: int = 5) -> pd.DataFrame:
    return frame(conn, """SELECT source_file, failed_rule, left(commit_sha, 12) AS commit, row_data
                          FROM meta.quarantine_records ORDER BY quarantined_at DESC, id DESC LIMIT %s""", (limit,))


def accuracy(conn) -> pd.DataFrame:
    """Per finished gameweek: our projections against FPL's own forecast. Empty before the first one."""
    try:
        return frame(conn, "SELECT * FROM gold.mart_prediction_accuracy_gw ORDER BY target_gw, players")
    except Exception:
        conn.rollback()
        return pd.DataFrame()
