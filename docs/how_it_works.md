# How it works

The details behind the [README](../README.md): what each pipeline stage does, the gold models, the Airflow DAG, how a projection and a verdict are made, the chips and the tests. The reasons for the main choices are in [design_decisions.md](design_decisions.md).

## The pipeline, stage by stage

1. **Extract.** Updates a local Git checkout of the source (2026-27 season only), hashes every tracked file and compares the hashes with `meta.pipeline_state`. Only new or changed files are copied, unchanged, into `data/raw/season=2026-2027/commit=<sha>/`, with a `_manifest.json`. No changes: the run is logged as `skipped`. A file the watermark knows but the source no longer has is flagged in `meta.missing_files` with a warning; its silver rows stay until the deletion is confirmed for that file (`confirm-deleted`, see the runbook).
2. **Validate and load.** Each changed file is checked against the rules in `ingestion/validate.py`:
   - a missing column stops the run before anything is written;
   - a row that breaks a rule goes to `meta.quarantine_records` with the rule it failed, and the rest continues;
   - if more than 5% of a file fails (20% for shots, where about 12% have no player), the run stops.
   Good rows are upserted into the `silver` tables, one transaction per file, so reruns never create duplicates.
   Rows a revised file no longer contains are deleted from silver in the same transaction, and a file that suddenly lost most of its rows stops the run instead ([design_decisions.md](design_decisions.md#what-happens-to-quarantined-rows-afterwards)).
3. **Transform.** `dbt build` creates the curated (`gold`) layer and runs its tests (see below). This stage runs on every run, even without source changes, because the projection window moves when a deadline passes.
4. **Watermark.** `meta.pipeline_state` is updated only after every stage succeeded, so a failed run is simply redone next time. Each file written to silver is also marked in `meta.pending_files` (same transaction) until the watermark is saved; the next run reprocesses pending files even when their hash matches the watermark, so a source that reverts after a failed run can't leave the failed run's values in silver.

Every stage writes a row to `meta.pipeline_run_log` (times in UTC): status, files and rows read, loaded, quarantined and removed, and the error message if it failed.

To investigate:

- `python -m ingestion status` shows the last runs stage by stage, why a failed stage failed, the last successful run and its source commit.
- `python -m ingestion quarantine` shows the rejected rows per rule and per file, with example rows as they were in the source. Filter with `--rule "shot without player"`, `--file GW14` or `--examples 20`.
- If Postgres isn't running, every command says so in one line (exit code 2) instead of a traceback.

The bookkeeping tables are created on the first database start by `sql/init/01_schemas.sql`: `meta.pipeline_state` (the file hashes), `meta.pending_files` (loaded but not yet confirmed), `meta.missing_files` (files gone from the source whose rows are kept), `meta.pipeline_run_log` and `meta.quarantine_records`.

## The silver and meta tables (Postgres)

Silver is the clean, typed copy of the source, one table per file type. Every row carries `source_commit` (the source commit it came from), `source_file` (the file it was loaded from, used to remove withdrawn rows) and `loaded_at`. Loads are upserts on the natural key.

| Table | Natural key | What a row is |
|---|---|---|
| `silver.players` | `player_id` | a player this season: name, club (`team_code`), position |
| `silver.teams` | `code` | a club: names and FPL strength ratings (fixtures link clubs by code, not id) |
| `silver.gameweeks` | `gw` | a gameweek: deadline, finished or not |
| `silver.team_history` | `player_id`, `gw` | which club a player belonged to in each gameweek (handles mid-season moves) |
| `silver.player_gameweek` | `player_id`, `gw` | a player's FPL stats for one gameweek: minutes, points, goals, xG, price, status, injury news |
| `silver.fixtures` | `match_id` | a match: gameweek, kickoff, home and away club, score |
| `silver.player_match` | `player_id`, `match_id` | a player's detailed stats in one match (used for team xG strength) |
| `silver.shots` | `match_id`, `shot_index` | one shot: player, minute, situation, outcome, xG |

The `meta` schema is the pipeline's own bookkeeping:

| Table | Key | What it holds |
|---|---|---|
| `meta.pipeline_state` | `source_path` | the watermark: the hash and source commit of the last processed version of each file |
| `meta.pending_files` | `source_path` | files written to silver by a run whose watermark isn't saved yet: the next run reprocesses them |
| `meta.missing_files` | `source_path` | files the watermark knows that are gone from the source: their rows are kept until `confirm-deleted` |
| `meta.pipeline_run_log` | `run_id`, `stage` | one row per stage per run: status, files and rows read, loaded, quarantined and removed, the error message |
| `meta.quarantine_records` | `id` (unique on file, rule and row hash) | each rejected row as it was in the source, with the rule it failed, the file and the commit |

## The gold layer (dbt)

| Model | Grain | What it does |
|---|---|---|
| `stg_gameweek_window` | upcoming gameweek | The next 3 gameweeks whose deadline hasn't passed; form uses only gameweeks FPL marked finished |
| `int_player_form` | player | Recency-weighted per-90 rates (half-life 3 gameweeks), expected minutes, points and minutes in the last 3 gameweeks |
| `int_player_availability` | player × upcoming gameweek | FPL status plus injury news parsed into a return date ("Expected back 20 Dec") |
| `int_team_strength` | team | Recency-weighted xG created and conceded per match, from our own player-match data |
| `int_fixture_difficulty` | team × upcoming fixture | Attack and defence multipliers from the opponent's strength, with home advantage |
| `mart_player_projection` | player × upcoming gameweek | Projected points split into routes (appearance, goals, assists, clean sheet, defensive contribution, saves, bonus, deductions) |
| `mart_transfer_candidates` | player | Everything for the transfer decision: price, status, recent points, minutes trend, projections per gameweek, value per £m, rank in position |
| `mart_fixture_ticker` | team × next 6 gameweeks | Fixture difficulty for the heatmap |
| `fct_prediction_history` | player × target gameweek × data state | Projections saved before each deadline (incremental), to measure accuracy later |
| `mart_prediction_accuracy` | player × finished gameweek | Our projection (made the week before), FPL's own forecast (`ep_next`) and the real points, with both errors; flags projections saved after the deadline |
| `mart_prediction_accuracy_gw` | finished gameweek × player group | Mean absolute error and correlation, ours against FPL's, for all players and for those who played |

**How good are the projections?** `select * from gold.mart_prediction_accuracy_gw order by target_gw, players;` compares, for each finished gameweek, our projection made the week before with FPL's own forecast for the same gameweek. Only projections saved before the deadline count. Most players score 0 and are easy to predict, so the "played" rows are the fairer test. With only a few gameweeks measured so far, it shows a trend, not a proof.

Scoring values (goal points, clean-sheet points, defensive-contribution thresholds) live in `dbt/seeds/scoring_rules.csv`, and the model settings (half-life, horizon, home factor) in `dbt/dbt_project.yml`, not in the SQL.

**Design note:** the source's Elo columns are empty this season, so fixture difficulty uses team strength calculated from our own xG data. A dbt warning reports it if Elo is filled again.

To run dbt by hand: `set -a; source .env; set +a; dbt build --project-dir dbt --profiles-dir dbt`

## The Airflow DAG

```
should_run -> extract -> load -> transform -> commit_watermark
```

- **Every hour, `should_run` decides** (`ingestion/schedule.py`): run if the source repo has a new commit (checked with `git ls-remote`, which downloads nothing), if the last successful run is more than 24 hours old (daily refresh), or once in the 3 hours before an FPL deadline. The deadlines come from the FPL API, so midweek gameweeks are handled like weekend ones; if the API is down, the deadlines already in `silver.gameweeks` are used. Otherwise the task exits with code 99 and Airflow marks the rest of the run as skipped.
- **Each stage is its own task** with 2 retries, 2 minutes apart. A failed stage is retried on its own; every stage is safe to repeat (upserts, the run log is an upsert per run and stage).
- **The watermark is the last task.** If a stage fails for good, the file hashes are not saved, and the next run processes the same files again.
- The stages run as separate processes, so extract passes the source commit and the changed files to the next tasks in a small run-state file (`data/runs/<run_id>.json`), removed by the last task.
- **Triggered by hand**, the DAG skips the schedule check. The `full` option (Trigger with config) reprocesses every file.
- One run at a time, no catch-up of missed hours: one up-to-date run is enough.

**How it is set up:** one Airflow container (`airflow standalone`: scheduler, DAG processor and web UI in one, light enough for a laptop), using the LocalExecutor. Airflow keeps its own bookkeeping in a separate `airflow` database of the same Postgres, created on first start by `orchestration/create_airflow_db.py`. The pipeline runs in its own Python environment inside the image (`orchestration/Dockerfile`), so its libraries (pandas, dbt) never conflict with Airflow's. The project folder is shared with the container, so raw files and dbt output land in the same `data/` and `dbt/` folders as when run by hand. The database password in `.env` is part of Airflow's connection address, so keep it to letters and digits.

The same stages can be run by hand, one by one, exactly as Airflow runs them:

```bash
RUN_ID=$(python -m ingestion should-run --force | tail -1)
python -m ingestion extract --run-id $RUN_ID
python -m ingestion load --run-id $RUN_ID
python -m ingestion transform --run-id $RUN_ID
python -m ingestion commit --run-id $RUN_ID
```

## How a projection is made

For every player, each finished gameweek is weighted so that recent games count more (a game three gameweeks old counts half). From that comes how often he scores, assists, keeps a clean sheet, reaches the defensive contribution threshold, makes saves and gets bonus, all per 90 minutes. For each upcoming match these rates are adjusted for the opponent (based on the xG the opponent creates and concedes, with a small home advantage), turned into FPL points with the official scoring rules, and multiplied by the minutes he usually plays and his chance of playing according to the injury news. The total over the next three gameweeks is the number the advisor works with.

The clean sheet chance uses the usual Poisson assumption: a team expected to concede x goals keeps a clean sheet with probability e^-x. The scoring values are in `dbt/seeds/scoring_rules.csv`, and the half-life, horizon and home factor in `dbt/dbt_project.yml`. These values are a starting point and will be checked against the saved predictions.

## How the verdict is decided

The selling price follows the FPL rule: you keep half of any price rise, rounded down, and lose all of a drop. The price paid comes from the transfer history, or from the season-start price for players owned since the start.

For each player in the squad, the five best players in the same position that the manager can afford are tried, keeping the limit of three per club. Only the starting eleven score, so the squad is valued as its best XI (one keeper, at least three defenders, two midfielders and one forward) plus 15% of the bench. A manager picks a new XI every gameweek, so each of the 3 gameweeks gets its own best XI (four defenders one week, three the next), and the three weeks are added up. The gain of a swap is how much that value goes up. Replacing someone who sits on the bench is therefore worth a lot less than replacing a starter.

The rules from the Week 1 plan then decide:

- with a free transfer, the best swap is made if it gains at least 1.5 points, otherwise the transfer is saved (ROLL)
- without one, a swap has to gain at least 6 points, the 4-point hit plus a margin because projections are never exact, otherwise the team stays as it is (KEEP)
- with five saved transfers any gain is taken, since a sixth can't be stored
- with two or more, the best swap is made first, the bank and club counts are updated and the search runs again
- at most one extra transfer with a hit is suggested, and it is shown as optional
- with a wildcard or free hit there is no hit cost

### Free transfers

The FPL API doesn't say how many free transfers a manager has saved, so the advisor works it out from the public history (`entry/{id}/history/`): 1 per gameweek, unused ones saved up to 5, each transfer uses one, Wildcard and Free Hit weeks keep the saved ones as they were (no +1 that week), and a paid hit tells exactly how many were free that week. The output says where the number came from, and `--free-transfers` overrides it (a manual squad assumes 1). When fewer moves are worth making than there are free transfers, the recommendation says how many to keep and why the next best move isn't worth it.

### What the output shows

With `--details`, the output also lists the squad with projected and recent points, who would be on the bench and any injury news. It also shows the best move in each position, so it is clear why one position was picked. For each suggested transfer it shows where the new player's points are expected to come from, his projection for each gameweek, and the bank afterwards, followed by a captain pick.

Before the squad, the output says where the season stands: which finished gameweeks the data covers and when the pipeline last ran, whether a gameweek is being played (the team is then locked for it and its results aren't in the data yet), which deadline the advice is for and how long is left. It warns when the deadline is less than two hours away, when the data is more than a day old, and when the projections were built before a deadline that has since passed.

An invalid squad (not 2/5/5/3, more than three from one club), an unknown player or an unknown team ID stops with a short error message. A chip played in the gameweek that just ended is shown as a note and doesn't affect the advice.

The squad, bank and transfer history are read from the public FPL API and only kept in memory while the command runs. Nothing about the manager is saved or logged.

## The dashboard

`streamlit run app/app.py` (http://localhost:8501). Two pages:

- **Advisor:** a team ID, an optional chip and an optional number of free transfers go into `advise()` in `advisor/service.py`, the same function the command line uses, so both always agree. The page shows the data freshness and deadline first, then the verdict, each move with a chart of where the incoming player's projected points come from, the chips, the XI and bench for the next gameweek (picked on that gameweek's projections; bench goalkeeper first, then by expected points) and, folded away, the full squad.
  **Try a sample squad** needs no team ID: it builds a legal squad from the current projections (the best players under a price cap per position, max 3 per club), so the page also works for someone without an FPL team, or when the FPL API is down.
- **Pipeline:** read-only queries (`app/pipeline_data.py`) on the run log, silver, gold and quarantine: the last successful run and its source commit, recent runs, rows per layer and raw files on disk, quarantine per rule and per file with example rows, and the accuracy check. Cached for a minute.

The team ID is only used to read the squad from the FPL API; nothing the user types is stored. `.streamlit/config.toml` turns off Streamlit's usage statistics.

## Chips

FPL 2026/27 gives two sets of the four chips: one for GW1 to GW19 (it must be used before the GW19 deadline) and one for GW20 to GW38, with only one chip per gameweek. The advisor first reads the chips the manager has already played (FPL history endpoint) and works out which are still available in the current half. Asking for a chip that is already used stops with a clear message. With a wildcard or free hit, transfers have no hit cost and only changes worth at least one point are listed.

Every chip still available then gets timing advice from the same projections (`advisor/chips.py`):

| Chip | Play it now when | Otherwise |
| --- | --- | --- |
| Bench Boost | the bench projects at least 12 points and no later week is 2 or more points better | wait for the better week, or keep it |
| Triple Captain | the captain projects at least 9 points (about a double gameweek) and no later week is 1.5 or more better | wait for the better week, or keep it |
| Free Hit | fewer than 11 of your 15 players are expected to play (a blank gameweek or many injuries) | keep it for the gameweek where that happens |
| Wildcard | it adds at least 12 points over your normal transfers in the next 3 gameweeks | keep it |

Two rules apply across chips: only one chip per gameweek (when two say "play now", the one worth most this week wins), and use it or lose it (when as many chips are left as gameweeks before the GW19 or GW38 deadline, the most valuable one is played now, even over a chip that already said "play now": in GW19 a Triple Captain worth 8 points beats a Bench Boost worth 6, and the Bench Boost expires).

After a Free Hit, the advice uses the normal squad from the gameweek before, which comes back at the next deadline.

## Tests

dbt runs schema tests (unique and not-null keys, accepted positions, team-code relationships) and business-rule tests in `dbt/tests/` (availability between 0 and 1, injured players project 0, plausible projections, exactly 3 upcoming gameweeks, multipliers within limits, every team has a strength). `tests/test_gold_reconciliation.py` recomputes every player's projection independently in pandas and checks that it matches the SQL.

The verdict has its own tests in `tests/test_decide.py` (thresholds, the hit and its margin, budget, club limit, an injured player, a bench upgrade, the XI formation, several free transfers, wildcard, Free Hit counting only the next gameweek, Bench Boost counting the bench fully and finding a move outside the top 5). `tests/test_schedule.py` checks when the pipeline runs (new source commit, daily, before deadlines, midweek), `tests/test_stages.py` the run-state file, `tests/test_recovery.py` what happens when a stage fails and on the rerun (the watermark is only saved at the end, the run-state file is kept for Airflow's retries), `tests/test_corrections.py` that silver follows source corrections (a withdrawn shot, a shot whose player was removed, a broken duplicate in either order, a file that lost most of its rows or became empty, a full reload), and `tests/test_dag.py` the DAG's shape (it runs where Airflow is installed and is skipped elsewhere). `tests/test_timing.py` checks these messages with fixed dates, `tests/test_chips.py` the chip availability, the timing advice for each chip and the rules across chips, and `tests/test_report.py` the short recommendation text. `tests/test_selling.py` checks the selling price and `tests/test_fpl_api.py` reads sample API answers, so no network is needed.

## Week 1 feasibility scripts

```bash
# download only the 2026-27 season of the source data
git clone --depth 1 --filter=blob:none --sparse https://github.com/olbauday/FPL-Core-Insights fpl-src
git -C fpl-src sparse-checkout set data/2026-2027

python scripts/explore_source.py fpl-src/data/2026-2027      # profile the data
python scripts/backtest_score.py fpl-src/data/2026-2027      # projection vs FPL's own forecast
python scripts/window_test.py fpl-src/data/2026-2027         # form window comparison
python scripts/transfer_example.py fpl-src/data/2026-2027    # one real, traceable transfer decision
python scripts/squad_builder_prototype.py fpl-src/data/2026-2027   # needs: pip install pulp highspy
```
