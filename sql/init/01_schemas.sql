-- Layers of the warehouse.
-- Raw files live on disk (data/raw/), not in Postgres.
CREATE SCHEMA IF NOT EXISTS meta;    -- pipeline bookkeeping: state, run log, quarantine
CREATE SCHEMA IF NOT EXISTS silver;  -- clean, typed, Premier League only (loaded by Python)
CREATE SCHEMA IF NOT EXISTS gold;    -- curated tables for the dashboard (built by dbt)

-- One row per source file: what was processed last, so only changed files are reprocessed.
CREATE TABLE IF NOT EXISTS meta.pipeline_state (
    source_path        TEXT PRIMARY KEY,          -- e.g. 'By Gameweek/GW11/player_gameweek_stats.csv'
    last_sha256        TEXT NOT NULL,             -- hash of the last processed version
    last_commit_sha    TEXT NOT NULL,             -- source commit it came from
    last_processed_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_frozen          BOOLEAN NOT NULL DEFAULT FALSE  -- finalised gameweek, no longer re-checked
);

-- One row per stage per run: what happened, how many rows, did it fail.
CREATE TABLE IF NOT EXISTS meta.pipeline_run_log (
    run_id            UUID NOT NULL,
    stage             TEXT NOT NULL,              -- extract / validate / load / transform / test
    source_commit     TEXT,
    started_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at       TIMESTAMPTZ,
    status            TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed', 'skipped')),
    files_checked     INT DEFAULT 0,
    files_changed     INT DEFAULT 0,
    rows_read         INT DEFAULT 0,
    rows_valid        INT DEFAULT 0,
    rows_quarantined  INT DEFAULT 0,
    rows_written      INT DEFAULT 0,
    rows_removed      INT DEFAULT 0,              -- silver rows deleted because the source withdrew them
    error_message     TEXT,
    PRIMARY KEY (run_id, stage)
);

-- Rows that failed validation, kept for investigation instead of entering the clean layer.
-- Files the watermark knows that are gone from the source. Their silver rows are kept (on --full too) until
-- someone confirms the deletion for that one file: python -m ingestion confirm-deleted --path "<path>"
CREATE TABLE IF NOT EXISTS meta.missing_files (
    source_path      TEXT PRIMARY KEY,
    first_missing_at TIMESTAMPTZ DEFAULT now(),
    rows_kept        INTEGER
);

-- files written to silver whose watermark isn't saved yet: reprocessed by the next run (see extract.py)
CREATE TABLE IF NOT EXISTS meta.pending_files (
    source_path TEXT PRIMARY KEY,
    run_id      UUID,
    loaded_at   TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS meta.quarantine_records (
    id              BIGSERIAL PRIMARY KEY,
    run_id          UUID NOT NULL,
    source_file     TEXT NOT NULL,
    commit_sha      TEXT,
    failed_rule     TEXT NOT NULL,
    row_data        JSONB NOT NULL,              -- the original row, unchanged
    quarantined_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_quarantine_run ON meta.quarantine_records (run_id);
