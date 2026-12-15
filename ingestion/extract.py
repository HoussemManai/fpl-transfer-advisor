"""
Extract stage.

1. Sync a local Git checkout of the source (only the season folder).
2. Hash every tracked file and compare with meta.pipeline_state.
3. Copy only new or changed files into the raw layer, unchanged, under the source commit,
   together with a manifest. Writes are atomic: temp file first, then rename.

The state table is updated only after the whole run succeeds (see commit_state),
so a failed run is simply redone next time.
"""
import hashlib
import json
import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, asdict
from pathlib import Path

from .config import settings

log = logging.getLogger(__name__)


@dataclass
class ChangedFile:
    path: str          # relative to the season folder, e.g. "By Gameweek/GW11/player_gameweek_stats.csv"
    sha256: str
    rows: int
    is_new: bool       # first time seen (True) or changed since last run (False)


def _git(args: list[str], cwd: Path | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def sync_source(retries: int = 3) -> str:
    """Clone or update the source checkout. Returns the commit SHA. Retries on network errors."""
    src = settings.source_dir
    for attempt in range(1, retries + 1):
        try:
            if not (src / ".git").exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                _git(["clone", "--depth", "1", "--filter=blob:none", "--sparse", settings.source_repo, str(src)])
                _git(["sparse-checkout", "set", f"data/{settings.season}"], cwd=src)
            else:
                _git(["fetch", "--depth", "1", "origin"], cwd=src)
                _git(["reset", "--hard", "FETCH_HEAD"], cwd=src)
            return _git(["rev-parse", "HEAD"], cwd=src)
        except subprocess.CalledProcessError as err:
            if attempt == retries:
                raise RuntimeError(f"source sync failed after {retries} attempts: {err.stderr.strip()}") from err
            wait = 2 ** attempt
            log.warning("source sync failed (attempt %s/%s), retrying in %ss", attempt, retries, wait)
            time.sleep(wait)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def count_rows(path: Path) -> int:
    with open(path, "rb") as f:
        return max(sum(1 for _ in f) - 1, 0)   # minus the header line


def detect_changes(current: dict[str, str], previous: dict[str, str]) -> list[str]:
    """Files whose hash is new or different. Pure function, so it is easy to test."""
    return sorted(p for p, h in current.items() if previous.get(p) != h)


def load_state(conn) -> dict[str, str]:
    return dict(conn.execute("SELECT source_path, last_sha256 FROM meta.pipeline_state").fetchall())


def copy_atomic(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    shutil.copyfile(src, tmp)
    os.replace(tmp, dst)        # rename is atomic: no half-written files in the raw layer


def raw_commit_dir(commit_sha: str) -> Path:
    return settings.raw_dir / f"commit={commit_sha[:12]}"


def pending_paths(conn) -> set:
    """Files a failed run wrote to silver without saving the watermark."""
    return {r[0] for r in conn.execute("SELECT source_path FROM meta.pending_files").fetchall()}


def files_to_process(current: dict, previous: dict, pending: set) -> list:
    """Changed files by hash, plus pending ones whatever their hash: a source that reverted to the version
    the watermark knows would otherwise look unchanged while silver holds the failed run's values."""
    changed = set(detect_changes(current, previous))
    return sorted(changed | (pending & set(current)))


def flag_missing(conn, current: dict) -> list[str]:
    """Files we have loaded that the source no longer has: flag them (meta.missing_files) and warn.
    "Loaded" means in the watermark (a run finished with them) or pending (a run wrote them to silver, then
    stopped: a first load that never finished still left rows). Their silver rows are kept, on --full too,
    until the deletion is confirmed per file. A file that is back is unflagged. Returns the missing paths."""
    from .load import rows_from_file            # load imports nothing from here; local import keeps it that way
    missing = sorted((set(load_state(conn)) | pending_paths(conn)) - set(current))
    with conn.transaction():
        conn.execute("DELETE FROM meta.missing_files WHERE NOT (source_path = ANY(%s))", (missing,))
        for p in missing:
            n = rows_from_file(conn, p)
            conn.execute("""INSERT INTO meta.missing_files (source_path, rows_kept) VALUES (%s, %s)
                            ON CONFLICT (source_path) DO UPDATE SET rows_kept = EXCLUDED.rows_kept""", (p, n))
            log.warning("%s is missing from the source: its %s silver rows are kept. If the source really "
                        "withdrew it: python -m ingestion confirm-deleted --path \"%s\"", p, n, p)
    return missing


def extract(conn, commit_sha: str, full: bool = False) -> tuple[list[ChangedFile], int]:
    """Copy new/changed files to the raw layer. Returns (changed files, number of files checked).
    full=True ignores the state and reprocesses every file (backfill after a fix or for a new database)."""
    season_dir = settings.source_dir / "data" / settings.season
    current = {}
    for rel in settings.tracked_files():
        f = season_dir / rel
        if f.exists():
            current[rel] = sha256_of(f)
    flag_missing(conn, current)
    previous = {} if full else load_state(conn)
    changed_paths = files_to_process(current, previous, pending_paths(conn))

    commit_dir = raw_commit_dir(commit_sha)
    changed = []
    for rel in changed_paths:
        copy_atomic(season_dir / rel, commit_dir / rel)
        changed.append(ChangedFile(rel, current[rel], count_rows(season_dir / rel), rel not in previous))

    if changed:
        manifest = {"source_repo": settings.source_repo, "commit": commit_sha, "season": settings.season,
                    "files": [asdict(c) for c in changed]}
        tmp = commit_dir / "_manifest.json.tmp"
        tmp.write_text(json.dumps(manifest, indent=2))
        os.replace(tmp, commit_dir / "_manifest.json")
    return changed, len(current)


def commit_state(conn, changed: list[ChangedFile], commit_sha: str) -> None:
    """Move the watermark: remember the new hashes. Called only after the whole run succeeded.
    A changed file is never frozen, so a rewritten old gameweek is automatically reopened."""
    with conn.transaction():
        for c in changed:
            conn.execute(
                """INSERT INTO meta.pipeline_state (source_path, last_sha256, last_commit_sha, last_processed_at, is_frozen)
                   VALUES (%s, %s, %s, now(), FALSE)
                   ON CONFLICT (source_path) DO UPDATE
                   SET last_sha256 = EXCLUDED.last_sha256, last_commit_sha = EXCLUDED.last_commit_sha,
                       last_processed_at = now(), is_frozen = FALSE""",
                (c.path, c.sha256, commit_sha))
        # the watermark now matches silver for these files: no longer pending
        conn.execute("DELETE FROM meta.pending_files WHERE source_path = ANY(%s)", ([c.path for c in changed],))
