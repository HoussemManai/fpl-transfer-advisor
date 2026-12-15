-- Clean (silver) layer: typed, Premier League only, one row per natural key.
-- Run at the start of every load, so it works on an existing database too.
CREATE SCHEMA IF NOT EXISTS silver;

CREATE TABLE IF NOT EXISTS silver.players (
    player_id    INT PRIMARY KEY,       -- id within this season
    player_code  INT NOT NULL,          -- stable FPL code across seasons
    first_name   TEXT,
    second_name  TEXT,
    web_name     TEXT NOT NULL,
    team_code    INT NOT NULL,
    position     TEXT NOT NULL CHECK (position IN ('Goalkeeper', 'Defender', 'Midfielder', 'Forward')),
    source_commit TEXT, loaded_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS silver.teams (
    code INT PRIMARY KEY, id INT NOT NULL, name TEXT NOT NULL, short_name TEXT NOT NULL,
    strength INT, strength_attack_home INT, strength_attack_away INT,
    strength_defence_home INT, strength_defence_away INT, elo NUMERIC,
    source_commit TEXT, loaded_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS silver.gameweeks (
    gw INT PRIMARY KEY CHECK (gw BETWEEN 1 AND 38),
    deadline_time TIMESTAMPTZ NOT NULL,
    finished BOOLEAN, data_checked BOOLEAN, is_current BOOLEAN, is_next BOOLEAN,
    source_commit TEXT, loaded_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS silver.team_history (
    player_id INT NOT NULL, gw INT NOT NULL, team_code INT NOT NULL,
    source_commit TEXT, loaded_at TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (player_id, gw)
);

CREATE TABLE IF NOT EXISTS silver.player_gameweek (
    player_id INT NOT NULL, gw INT NOT NULL,
    minutes INT, starts INT, event_points INT, goals_scored INT, assists INT, clean_sheets INT,
    goals_conceded INT, bonus INT, saves INT, yellow_cards INT, red_cards INT,
    expected_goals NUMERIC, expected_assists NUMERIC, expected_goals_conceded NUMERIC,
    defensive_contribution INT,
    now_cost NUMERIC, cost_change_start INT, selected_by_percent NUMERIC,
    transfers_in_event INT, transfers_out_event INT, ep_next NUMERIC,
    status TEXT, news TEXT, chance_of_playing_next_round INT,
    penalties_order INT, corners_and_indirect_freekicks_order INT, direct_freekicks_order INT,
    source_commit TEXT, loaded_at TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (player_id, gw)
);

CREATE TABLE IF NOT EXISTS silver.fixtures (
    match_id TEXT PRIMARY KEY, gw INT NOT NULL, kickoff_time TIMESTAMPTZ,
    home_team_code INT NOT NULL, away_team_code INT NOT NULL,
    home_score INT, away_score INT, finished BOOLEAN,
    source_commit TEXT, loaded_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS silver.player_match (
    player_id INT NOT NULL, match_id TEXT NOT NULL,
    minutes_played INT, goals INT, assists INT, xg NUMERIC, xa NUMERIC,
    accurate_crosses INT, clearances INT, tackles INT, interceptions INT, blocks INT,
    recoveries INT, touches_opposition_box INT,
    source_commit TEXT, loaded_at TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (player_id, match_id)
);

CREATE TABLE IF NOT EXISTS silver.shots (
    match_id TEXT NOT NULL, shot_index INT NOT NULL, player_id INT NOT NULL,
    minute INT, situation TEXT, outcome TEXT, xg NUMERIC,
    source_commit TEXT, loaded_at TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (match_id, shot_index)
);

-- Quarantine is idempotent too: the same bad row from the same file is stored once, even after reruns.
ALTER TABLE meta.quarantine_records ADD COLUMN IF NOT EXISTS row_hash TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS uq_quarantine_row
    ON meta.quarantine_records (source_file, failed_rule, row_hash);

-- Files the watermark knows that are gone from the source. Their silver rows are kept (on --full too) until
-- someone confirms the deletion for that one file: python -m ingestion confirm-deleted --path "<path>"
CREATE TABLE IF NOT EXISTS meta.missing_files (
    source_path      TEXT PRIMARY KEY,
    first_missing_at TIMESTAMPTZ DEFAULT now(),
    rows_kept        INTEGER
);

-- Files written to silver by a run whose watermark wasn't saved yet. The next run reprocesses them whatever
-- their hash: if the source reverted a file to the version the watermark already knows, the hash alone would
-- say "unchanged" and silver would keep the values of the failed run.
CREATE TABLE IF NOT EXISTS meta.pending_files (
    source_path TEXT PRIMARY KEY,
    run_id      UUID,
    loaded_at   TIMESTAMPTZ DEFAULT now()
);

-- How many silver rows a load removed because the source withdrew them (see sync_file in load.py).
ALTER TABLE meta.pipeline_run_log ADD COLUMN IF NOT EXISTS rows_removed INT DEFAULT 0;

-- Lineage per row: the source file it came from. When a file is reloaded, its rows that are no longer in it
-- (withdrawn or now invalid) are deleted, so silver always matches the latest version of each file.
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['players', 'teams', 'gameweeks', 'team_history', 'player_gameweek',
                             'fixtures', 'player_match', 'shots'] LOOP
        EXECUTE format('ALTER TABLE silver.%I ADD COLUMN IF NOT EXISTS source_file TEXT', t);
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON silver.%I (source_file)', t || '_source_file', t);
    END LOOP;
END $$;
