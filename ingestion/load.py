"""
Load stage: raw files of this run -> validation -> clean (silver) tables.

- Reference files (players, teams, gameweeks) load first, so later files can be checked against them.
- Each file loads in ONE transaction: its good rows are upserted and its bad rows quarantined together,
  or nothing at all if something fails.
- Upserts (INSERT ... ON CONFLICT DO UPDATE) on the natural key make reruns safe: loading the same
  file twice gives the same result, and a rewritten old gameweek simply overwrites the old values.
- Corrections: every silver row remembers its source file. When a file is reloaded, its rows that are no
  longer in it as valid rows are deleted: a shot the source withdrew, or one that is now invalid (e.g. its
  player was removed; the new version goes to quarantine). So silver always matches the latest version of
  each file. A file that suddenly lost more than half its rows, or became empty, stops the run instead
  (ShrunkFile): the last good data stays and the watermark doesn't move, so the next run checks it again.
  A future gameweek file that has always been empty is simply skipped.
- A full reload (--full) reads every file, so it also removes rows that have no source file at all (loaded
  before lineage existed). Rows of a file that disappeared from the source are kept and flagged
  (meta.missing_files) until the deletion is confirmed for that file: confirm_deleted.
"""
import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from psycopg.types.json import Jsonb

from .validate import SPECS, Refs, SchemaError, TooManyBadRows, gw_of, kind_of, validate

log = logging.getLogger(__name__)

LOAD_ORDER = ["players", "teams", "gameweeks", "team_history", "fixtures", "player_gameweek", "player_match", "shots"]


@dataclass
class LoadResult:
    rows_read: int = 0
    rows_valid: int = 0
    rows_quarantined: int = 0
    files_loaded: int = 0
    rows_removed: int = 0         # rows deleted from silver because the source withdrew them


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


def mark_pending(conn, path: str, run_id) -> None:
    """Silver now holds this file's rows but the watermark doesn't know it yet (see extract.pending_paths)."""
    conn.execute("""INSERT INTO meta.pending_files (source_path, run_id) VALUES (%s, %s)
                    ON CONFLICT (source_path) DO UPDATE SET run_id = EXCLUDED.run_id, loaded_at = now()""",
                 (path, str(run_id)))


def upsert(conn, table: str, df: pd.DataFrame, key: list, commit_sha: str, source_file: str | None = None) -> None:
    df = df.assign(source_commit=commit_sha, source_file=source_file)
    cols = list(df.columns)
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c not in key) + ", loaded_at = now()"
    sql = (f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
           f"ON CONFLICT ({', '.join(key)}) DO UPDATE SET {updates}")
    with conn.cursor() as cur:
        cur.executemany(sql, _to_db_values(df))


class ShrunkFile(Exception):
    """A revised file lost most of its rows: more likely a broken download than real corrections."""


MIN_KEEP_SHARE = 0.5     # a revised file must keep at least half of its previous rows, or the run stops


def _key_tuples(df: pd.DataFrame, key: list) -> set:
    """Natural keys as plain Python values (int or str), comparable with what Postgres returns."""
    cols = [df[k].map(int) if pd.api.types.is_numeric_dtype(df[k]) else df[k].map(str) for k in key]
    return set(zip(*cols)) if len(df) else set()


def sync_file(conn, table: str, key: list, path: str, good: pd.DataFrame, rows_in_file: int) -> int:
    """Make silver match the latest version of one file: delete the rows this file loaded before
    that are no longer in it as valid rows (withdrawn by the source, or now quarantined).
    Returns the number of rows deleted. Runs inside the file's transaction."""
    existing = {tuple(r) for r in conn.execute(
        f"SELECT {', '.join(key)} FROM {table} WHERE source_file = %s", (path,)).fetchall()}
    if len(existing) >= 20 and rows_in_file < MIN_KEEP_SHARE * len(existing):
        raise ShrunkFile(f"{path}: {rows_in_file} rows now, {len(existing)} before; "
                         f"stopping instead of deleting (a broken download?)")
    gone = existing - _key_tuples(good, key)
    if gone:
        where = " AND ".join(f"{k} = %s" for k in key)
        with conn.cursor() as cur:
            cur.executemany(f"DELETE FROM {table} WHERE source_file = %s AND {where}",
                            [(path, *k) for k in gone])
    return len(gone)


def prune_unseen(conn, tables_and_paths: dict) -> int:
    """Full reload only: removes rows loaded before lineage existed (no source file), which no file can
    correct any more. Rows of a file that is missing from the source are NOT removed: a missing file is more
    often a broken checkout or a renamed folder than a real withdrawal. They stay, flagged in
    meta.missing_files, until confirm_deleted is run for that file."""
    removed = 0
    for table, paths in tables_and_paths.items():
        with conn.transaction():
            cur = conn.execute(f"DELETE FROM {table} WHERE source_file IS NULL")
            removed += cur.rowcount or 0
            kept = conn.execute(f"""SELECT source_file, count(*) FROM {table}
                                    WHERE NOT (source_file = ANY(%s)) GROUP BY 1""", (list(paths),)).fetchall()
        for path, n in kept:
            log.warning("%s: %s rows kept in %s although the file wasn't read (missing from the source?)",
                        path, n, table)
    return removed


def rows_from_file(conn, path: str) -> int:
    """How many silver rows came from this source file (all silver tables)."""
    return sum(conn.execute(f"SELECT count(*) FROM {t} WHERE source_file = %s", (path,)).fetchone()[0]
               for t in sorted({s.table for s in SPECS.values()}))


class NotConfirmable(Exception):
    """confirm_deleted was asked for a file that isn't flagged as missing."""


def confirm_deleted(conn, path: str) -> int:
    """The source really withdrew this file: remove its silver rows and forget its hash, all in one transaction.
    Only for a file flagged in meta.missing_files (the last extract didn't find it). Forgetting the hash means
    that if the identical file comes back, the next run sees it as new and loads its rows again."""
    if not conn.execute("SELECT 1 FROM meta.missing_files WHERE source_path = %s", (path,)).fetchone():
        raise NotConfirmable(f"{path} is not flagged as missing; only a file the last run couldn't find "
                             f"can be confirmed as deleted (see: python -m ingestion status)")
    removed = 0
    with conn.transaction():
        for t in sorted({s.table for s in SPECS.values()}):
            removed += conn.execute(f"DELETE FROM {t} WHERE source_file = %s", (path,)).rowcount or 0
        for meta_table in ("meta.pipeline_state", "meta.pending_files", "meta.missing_files"):
            conn.execute(f"DELETE FROM {meta_table} WHERE source_path = %s", (path,))
    log.info("%s: deletion confirmed, %s silver rows removed", path, removed)
    return removed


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


def load(conn, run_id, raw_commit_dir: Path, changed_paths: list[str], commit_sha: str,
         full: bool = False) -> LoadResult:
    ensure_schema(conn)
    result = LoadResult()
    ordered = sorted((p for p in changed_paths if kind_of(p)),
                     key=lambda p: (LOAD_ORDER.index(kind_of(p)), gw_of(p) or 0))
    seen: dict = {}                                              # table -> files read (for a full reload)
    for path in ordered:
        spec = SPECS[kind_of(path)]
        seen.setdefault(spec.table, set()).add(path)
        raw = pd.read_csv(raw_commit_dir / path, dtype=str)    # read as text; validate decides the types
        if raw.empty:
            # a future gameweek is header only: nothing to load. But a file that HAD rows and is now empty
            # is a broken download, not a real correction: stop, keep the last good data, retry next run
            before = conn.execute(f"SELECT count(*) FROM {spec.table} WHERE source_file = %s", (path,)).fetchone()[0]
            if before:
                raise ShrunkFile(f"{path}: the file is now empty, {before} rows before; "
                                 f"stopping instead of deleting (a broken download?)")
            continue
        try:
            good, bad = validate(raw, spec, current_refs(conn), gw_of(path))
        except (SchemaError, TooManyBadRows) as err:       # say which file: the run log keeps this message
            raise type(err)(f"{path}: {err}") from err
        for c in spec.ints:
            good[c] = good[c].astype("Int64")
        with conn.transaction():
            removed = sync_file(conn, spec.table, spec.key, path, good, len(raw))
            upsert(conn, spec.table, good, spec.key, commit_sha, source_file=path)
            if len(bad):
                quarantine(conn, run_id, path, commit_sha, bad)
            mark_pending(conn, path, run_id)    # same transaction: written to silver <=> marked pending
        result.rows_removed += removed
        if removed:
            log.info("%s: %s rows withdrawn by the source, removed from %s", path, removed, spec.table)
        result.rows_read += len(raw)
        result.rows_valid += len(good)
        result.rows_quarantined += len(bad)
        result.files_loaded += 1
        if len(bad):
            log.info("%s: %s rows loaded, %s quarantined (%s)", path, len(good), len(bad),
                     ", ".join(f"{k}: {v}" for k, v in bad._failed_rule.value_counts().items()))
    if full:
        result.rows_removed += prune_unseen(conn, seen)
    return result
