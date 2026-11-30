"""
Load stage: raw files of this run -> validation -> clean (silver) tables.

- Reference files (players, teams, gameweeks) load first, so later files can be checked against them.
- Each file loads in ONE transaction: its good rows are upserted and its bad rows quarantined together,
  or nothing at all if something fails.
- Upserts (INSERT ... ON CONFLICT DO UPDATE) on the natural key make reruns safe: loading the same
  file twice gives the same result, and a rewritten old gameweek simply overwrites the old values.
"""
import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from psycopg.types.json import Jsonb

from .validate import SPECS, Refs, gw_of, kind_of, validate

log = logging.getLogger(__name__)

LOAD_ORDER = ["players", "teams", "gameweeks", "team_history", "fixtures", "player_gameweek", "player_match", "shots"]


@dataclass
class LoadResult:
    rows_read: int = 0
    rows_valid: int = 0
    rows_quarantined: int = 0
    files_loaded: int = 0


def ensure_schema(conn) -> None:
    conn.execute((Path(__file__).parent / "silver_schema.sql").read_text())
    conn.commit()


def current_refs(conn) -> Refs:
    q = lambda sql: {r[0] for r in conn.execute(sql).fetchall()}
    return Refs(player_ids=q("SELECT player_id FROM silver.players"),
                team_codes=q("SELECT code FROM silver.teams"),
                match_ids=q("SELECT match_id FROM silver.fixtures"))


def _to_db_values(df: pd.DataFrame) -> list[tuple]:
    """NaN/NaT -> None, so Postgres gets NULL."""
    return [tuple(None if pd.isna(v) else v for v in row) for row in df.astype(object).itertuples(index=False)]


def upsert(conn, table: str, df: pd.DataFrame, key: list, commit_sha: str) -> None:
    df = df.assign(source_commit=commit_sha)
    cols = list(df.columns)
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c not in key) + ", loaded_at = now()"
    sql = (f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
           f"ON CONFLICT ({', '.join(key)}) DO UPDATE SET {updates}")
    with conn.cursor() as cur:
        cur.executemany(sql, _to_db_values(df))


def quarantine(conn, run_id, source_file: str, commit_sha: str, bad: pd.DataFrame) -> None:
    """Store bad rows with the rule they failed. A row already in quarantine is not stored again."""
    rows = []
    for r in bad.astype(object).where(bad.notna(), None).to_dict("records"):
        rule = r.pop("_failed_rule")
        payload = json.dumps(r, default=str, sort_keys=True)
        rows.append((run_id, source_file, commit_sha, rule, Jsonb(json.loads(payload)),
                     hashlib.sha256(payload.encode()).hexdigest()))
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO meta.quarantine_records (run_id, source_file, commit_sha, failed_rule, row_data, row_hash) "
                        "VALUES (%s, %s, %s, %s, %s, %s) "
                        "ON CONFLICT (source_file, failed_rule, row_hash) DO NOTHING", rows)


def load(conn, run_id, raw_commit_dir: Path, changed_paths: list[str], commit_sha: str) -> LoadResult:
    ensure_schema(conn)
    result = LoadResult()
    ordered = sorted((p for p in changed_paths if kind_of(p)),
                     key=lambda p: (LOAD_ORDER.index(kind_of(p)), gw_of(p) or 0))
    for path in ordered:
        spec = SPECS[kind_of(path)]
        raw = pd.read_csv(raw_commit_dir / path, dtype=str)    # read as text; validate decides the types
        if raw.empty:                                            # future gameweek: header only
            continue
        good, bad = validate(raw, spec, current_refs(conn), gw_of(path))
        for c in spec.ints:
            good[c] = good[c].astype("Int64")
        with conn.transaction():
            upsert(conn, spec.table, good, spec.key, commit_sha)
            if len(bad):
                quarantine(conn, run_id, path, commit_sha, bad)
        result.rows_read += len(raw)
        result.rows_valid += len(good)
        result.rows_quarantined += len(bad)
        result.files_loaded += 1
        if len(bad):
            log.info("%s: %s rows loaded, %s quarantined (%s)", path, len(good), len(bad),
                     ", ".join(f"{k}: {v}" for k, v in bad._failed_rule.value_counts().items()))
    return result
