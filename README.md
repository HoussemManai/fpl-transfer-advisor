# FPL Transfer Advisor

![CI](https://github.com/HoussemManai/fpl-transfer-advisor/actions/workflows/ci.yml/badge.svg)

A data pipeline that helps Fantasy Premier League (FPL) managers answer one question before every gameweek deadline: **should I make a transfer, and if so, who goes out and who comes in?**

The answer is one verdict per gameweek, with the numbers behind it: *transfer X for Y*, *roll the transfer*, or *keep the player*.

Data engineering capstone project · Houssem Manai · Garlic-Runs cohort

> **Status:** the pipeline runs end to end, from the source files to a transfer verdict for a real FPL team, and Airflow runs it on a schedule (on new source commits, daily and before each FPL deadline). The tests run in CI on every push. A Streamlit dashboard comes next.

## Architecture

```mermaid
flowchart LR
    S[FPL-Core-Insights<br/>CSV files on GitHub] --> E[Extract<br/>hash check per file]
    E --> R[(Raw files<br/>one folder per source commit)]
    R --> V[Validate]
    V -->|bad rows| Q[(Quarantine)]
    V --> SI[(Silver<br/>Postgres)]
    SI --> D[dbt models and tests]
    D --> G[(Gold<br/>projections)]
    G --> A[Advisor<br/>transfer verdict]
    F[FPL API<br/>squad by team ID] --> A
    AF[Airflow<br/>hourly check: new commit, daily, pre-deadline] --> E
    G -.-> ST[Streamlit app]
```

A ten-minute walkthrough of the whole flow is in [docs/demo.md](docs/demo.md), and the reasons behind the main choices in [docs/design_decisions.md](docs/design_decisions.md).

Solid arrows are built and working. The dashed arrow is planned (the Streamlit dashboard). The original design diagrams are in [docs/architecture.png](docs/architecture.png) and [docs/flow.png](docs/flow.png).

## Tech stack

| Tool | Used for | Status |
|---|---|---|
| Python 3.13 | extract, validation, load, advisor | built |
| Docker Compose, Postgres 16 | database for the bookkeeping, silver and gold layers | built |
| psycopg 3, pandas | loading data and reading results | built |
| dbt (dbt-postgres) | gold models, scoring rules as a seed, data tests | built |
| pytest | unit, rule, recovery, correction and reconciliation tests | built |
| FPL public API | reading a squad from a team ID | built |
| Airflow 3.4 (Docker Compose) | scheduled runs: on new source commits, daily and before each FPL deadline | built |
| GitHub Actions | running the tests on every push and pull request, against a real Postgres | built |
| Streamlit | user-facing app | Week 4 |

## Roadmap

- [x] Design, user survey and feasibility scripts (Week 1, [plan](docs/capstone_week1_fpl.md), [user research](docs/user_research.md))
- [x] Incremental extract with file hashes, raw layer kept per source commit
- [x] Validation with quarantine, silver layer with upserts and run log
- [x] Gold layer in dbt: form, availability, team strength, fixtures, projections, prediction history
- [x] Transfer verdict from a team ID, with timing and data freshness messages ([Week 2 status](docs/week2_status.md))
- [x] Chips: availability checked first, Bench Boost timing advice, short recommendation with the reasons ([design decisions](docs/design_decisions.md))
- [x] Timing advice for all four chips, with one chip per gameweek and use-it-or-lose-it
- [x] Airflow: one task per stage, runs on new source commits, daily and before each deadline (FPL API), retries
- [x] Recovery tests (failed download, failed dbt build, failed load and watermark, rerun) and a test for source corrections
- [x] CI: GitHub Actions runs the tests on every push and pull request, with its own Postgres for the database tests
- [x] Accuracy check: saved projections against real points and FPL's own forecast (`mart_prediction_accuracy_gw`)
- [ ] Streamlit app: verdict, squad, points breakdown, fixture heatmap
- [ ] Final documentation and presentation (18 December)

## The main engineering challenge

The source rewrites past gameweeks after publishing them (the GW11 file changed in 10 commits over 3 days). A simple "last gameweek processed" watermark would miss those changes, so the pipeline compares a hash of every file with the one from the last run and reprocesses any file that changed, old gameweeks included. Upserts make that safe to repeat. Details in the [Week 1 plan](docs/capstone_week1_fpl.md) and the [Week 2 status](docs/week2_status.md).

## Repository structure

```
docs/        Week 1 plan, user research, design decisions, Week 2 status, diagrams
sql/init/    database schemas and bookkeeping tables (run on first start)
scripts/     Week 1 feasibility tests (exploration, backtest, transfer example)
ingestion/   extract, validation, quarantine, silver load   (Week 2)
dbt/         gold models, scoring rules, tests              (Week 2)
advisor/     team-ID import and transfer verdict; service.py = advise(), shared by the CLI and the app (Week 2)
orchestration/  Airflow: the DAG, its Docker image, the setup of its database
app/         Streamlit dashboard                             (Week 4, planned)
tests/       pytest tests                                    (Weeks 2–3)
.github/     CI: the tests on every push (GitHub Actions)
```

## Start the database

Needs Docker Desktop and Python 3.13.

```bash
cp .env.example .env          # then change the password in .env
docker compose up -d          # starts Postgres on localhost:5433
docker compose ps             # should show fpl-postgres as "healthy"
```

On the first start, `sql/init/01_schemas.sql` creates the schemas `meta`, `silver` and `gold`, and the bookkeeping tables `meta.pipeline_state`, `meta.pipeline_run_log` and `meta.quarantine_records`.

## Run the pipeline

```bash
pip install -r requirements.txt
python -m ingestion run          # one run: only new or changed source files
python -m ingestion run --full   # reprocess every file (first load, or after fixing a bug)
python -m ingestion transform    # only rebuild the gold layer (dbt models + tests)
python -m ingestion status       # last runs, rows loaded and quarantined
python -m pytest -q              # tests
```

**What a run does:**

1. **Extract.** Updates a local Git checkout of the source (2026-27 season only), hashes every tracked file and compares the hashes with `meta.pipeline_state`. Only new or changed files are copied, unchanged, into `data/raw/season=2026-2027/commit=<sha>/`, with a `_manifest.json`. No changes: the run is logged as `skipped`.
2. **Validate and load.** Each changed file is checked against the rules in `ingestion/validate.py`:
   - a missing column stops the run before anything is written;
   - a row that breaks a rule goes to `meta.quarantine_records` with the rule it failed, and the rest continues;
   - if more than 5% of a file fails (20% for shots, where about 12% have no player), the run stops.
   Good rows are upserted into the `silver` tables, one transaction per file, so reruns never create duplicates.
3. **Transform.** `dbt build` creates the curated (`gold`) layer and runs its tests (see below). This stage runs on every run, even without source changes, because the projection window moves when a deadline passes.
4. **Watermark.** `meta.pipeline_state` is updated only after every stage succeeded, so a failed run is simply redone next time.

Every stage writes a row to `meta.pipeline_run_log` (times in UTC).

### The gold layer (dbt)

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

**Tests:** dbt runs schema tests (unique and not-null keys, accepted positions, team-code relationships) and business-rule tests in `dbt/tests/` (availability between 0 and 1, injured players project 0, plausible projections, exactly 3 upcoming gameweeks, multipliers within limits, every team has a strength). `tests/test_gold_reconciliation.py` recomputes every player's projection independently in pandas and checks that it matches the SQL.

The verdict has its own tests in `tests/test_decide.py` (thresholds, the hit and its margin, budget, club limit, an injured player, a bench upgrade, the XI formation, several free transfers, wildcard, Free Hit counting only the next gameweek, Bench Boost counting the bench fully and finding a move outside the top 5). `tests/test_schedule.py` checks when the pipeline runs (new source commit, daily, before deadlines, midweek), `tests/test_stages.py` the run-state file, `tests/test_recovery.py` what happens when a stage fails and on the rerun (the watermark is only saved at the end, the run-state file is kept for Airflow's retries), `tests/test_corrections.py` that silver follows source corrections (a withdrawn shot, a shot whose player was removed, a broken duplicate in either order, a file that lost most of its rows or became empty, a full reload), and `tests/test_dag.py` the DAG's shape (it runs where Airflow is installed and is skipped elsewhere). `tests/test_timing.py` checks these messages with fixed dates, `tests/test_chips.py` the chip availability, the timing advice for each chip and the rules across chips, and `tests/test_report.py` the short recommendation text. `tests/test_selling.py` checks the selling price and `tests/test_fpl_api.py` reads sample API answers, so no network is needed.

**Design note:** the source's Elo columns are empty this season, so fixture difficulty uses team strength calculated from our own xG data. A dbt warning reports it if Elo is filled again.

To run dbt by hand: `set -a; source .env; set +a; dbt build --project-dir dbt --profiles-dir dbt`

## Run it on a schedule with Airflow

```bash
docker compose --profile airflow up -d --build     # first time: builds the image (a few minutes)
```

Then open http://localhost:8080 (no login locally) and switch on the `fpl_pipeline` DAG. To stop Airflow and keep only the database: `docker compose stop airflow`. Once started, it comes back by itself whenever Docker starts, until you stop it. Airflow needs a few GB of memory; close other heavy apps while it runs. If port 8080 is taken (for example by another Airflow), stop that one or change the left number in `ports:`.

**How the DAG works** (`orchestration/dags/fpl_pipeline.py`):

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

## Get a transfer verdict

```bash
python -m advisor verdict --team-id <your FPL team id>
python -m advisor verdict --team-id <your FPL team id> --details             # with the full breakdown
python -m advisor verdict --team-id <your FPL team id> --free-transfers 2   # override the worked-out number
python -m advisor verdict --squad 1,2,...,15 --bank 0.5      # without an FPL account: 15 player ids
```

The team ID is the number in the address of your team's points page. The FPL API doesn't say how many free transfers a manager has saved, so the advisor works it out from the public transfer history (`entry/{id}/history/`): 1 per gameweek, unused ones saved up to 5, each transfer uses one, Wildcard and Free Hit weeks keep the saved ones as they were (no +1 that week), and a paid hit tells exactly how many were free that week. The output says where the number came from; `--free-transfers` overrides it (a manual squad assumes 1). When fewer moves are worth making than you have free transfers, the recommendation says how many to keep and why the next best move isn't worth it. A chip you plan to play at the next deadline can be given with `--chip wildcard`, `freehit`, `bboost` or `3xc`.

The output starts with a short recommendation: the transfer to make (or to save it), a "why" line with the new player's main sources of points and his next opponents, the captain, the Bench Boost advice and the chips still available. Example:

```
RECOMMENDATION FOR THE GW14 DEADLINE
  Transfer:  João Pedro → Evanilson  (free transfer, +10.8 pts over the next 3 gameweeks)
             why: goals 6.6 · bonus 4.3 · assists 0.8  ·  next: HUL (H), ARS (A), COV (H)
  Captain:   Tavernier
  Chip:      Keep Bench Boost: your bench projects only 10.2 pts in GW14 (worth playing from about 12).
  Chips left this half: Wildcard, Free Hit, Bench Boost, Triple Captain
```

The squad, bank and transfer history are read from the public FPL API and only kept in memory while the command runs. Nothing about the manager is saved or logged.

### How a projection is made

For every player, each finished gameweek is weighted so that recent games count more (a game three gameweeks old counts half). From that comes how often he scores, assists, keeps a clean sheet, reaches the defensive contribution threshold, makes saves and gets bonus, all per 90 minutes. For each upcoming match these rates are adjusted for the opponent (based on the xG the opponent creates and concedes, with a small home advantage), turned into FPL points with the official scoring rules, and multiplied by the minutes he usually plays and his chance of playing according to the injury news. The total over the next three gameweeks is the number the advisor works with.

The clean sheet chance uses the usual Poisson assumption: a team expected to concede x goals keeps a clean sheet with probability e^-x. The scoring values are in `dbt/seeds/scoring_rules.csv`, and the half-life, horizon and home factor in `dbt/dbt_project.yml`. These values are a starting point and will be checked against the saved predictions.

### How the verdict is decided

The selling price follows the FPL rule: you keep half of any price rise, rounded down, and lose all of a drop. The price paid comes from the transfer history, or from the season-start price for players owned since the start.

For each player in the squad, the five best players in the same position that the manager can afford are tried, keeping the limit of three per club. Only the starting eleven score, so the squad is valued as its best XI (one keeper, at least three defenders, two midfielders and one forward) plus 15% of the bench. The gain of a swap is how much that value goes up. Replacing someone who sits on the bench is therefore worth a lot less than replacing a starter.

The rules from the Week 1 plan then decide:

- with a free transfer, the best swap is made if it gains at least 1.5 points, otherwise the transfer is saved (ROLL)
- without one, a swap has to gain at least 6 points, the 4-point hit plus a margin because projections are never exact, otherwise the team stays as it is (KEEP)
- with five saved transfers any gain is taken, since a sixth can't be stored
- with two or more, the best swap is made first, the bank and club counts are updated and the search runs again
- at most one extra transfer with a hit is suggested, and it is shown as optional
- with a wildcard or free hit there is no hit cost

With `--details`, the output also lists the squad with projected and recent points, who would be on the bench and any injury news. It also shows the best move in each position, so it is clear why one position was picked. For each suggested transfer it shows where the new player's points are expected to come from, his projection for each gameweek, and the bank afterwards, followed by a captain pick.

Before the squad, the output says where the season stands: which finished gameweeks the data covers and when the pipeline last ran, whether a gameweek is being played (the team is then locked for it and its results aren't in the data yet), which deadline the advice is for and how long is left. It warns when the deadline is less than two hours away, when the data is more than a day old, and when the projections were built before a deadline that has since passed.

An invalid squad (not 2/5/5/3, more than three from one club), an unknown player or an unknown team ID stops with a short error message. A chip played in the gameweek that just ended is shown as a note and doesn't affect the advice.

### Chips

FPL 2026/27 gives two sets of the four chips: one for GW1 to GW19 (it must be used before the GW19 deadline) and one for GW20 to GW38, with only one chip per gameweek. The advisor first reads the chips the manager has already played (FPL history endpoint) and works out which are still available in the current half. Asking for a chip that is already used stops with a clear message. With a wildcard or free hit, transfers have no hit cost and only changes worth at least one point are listed.

Every chip still available then gets timing advice from the same projections (`advisor/chips.py`):

| Chip | Play it now when | Otherwise |
| --- | --- | --- |
| Bench Boost | the bench projects at least 12 points and no later week is 2 or more points better | wait for the better week, or keep it |
| Triple Captain | the captain projects at least 9 points (about a double gameweek) and no later week is 1.5 or more better | wait for the better week, or keep it |
| Free Hit | fewer than 11 of your 15 players are expected to play (a blank gameweek or many injuries) | keep it for the gameweek where that happens |
| Wildcard | it adds at least 12 points over your normal transfers in the next 3 gameweeks | keep it |

Two rules apply across chips: only one chip per gameweek (when two say "play now", the one worth most this week wins), and use it or lose it (when as many chips are left as gameweeks before the GW19 or GW38 deadline, the most valuable one is played now, even over a chip that already said "play now": in GW19 a Triple Captain worth 8 points beats a Bench Boost worth 6, and the Bench Boost expires).

Current limits: swaps are one for one (no selling two players to afford one expensive one), the best XI is picked on the three-gameweek total rather than week by week, and a wildcard is handled with the same step-by-step search instead of building a new squad from scratch. After a free hit, the API returns the temporary squad.

## Run the Week 1 feasibility tests

```bash
# Python 3.13
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# download only the 2026-27 season of the source data
git clone --depth 1 --filter=blob:none --sparse https://github.com/olbauday/FPL-Core-Insights fpl-src
git -C fpl-src sparse-checkout set data/2026-2027

python scripts/explore_source.py fpl-src/data/2026-2027      # profile the data
python scripts/backtest_score.py fpl-src/data/2026-2027      # projection vs FPL's own forecast
python scripts/window_test.py fpl-src/data/2026-2027         # form window comparison
python scripts/transfer_example.py fpl-src/data/2026-2027    # one real, traceable transfer decision
python scripts/squad_builder_prototype.py fpl-src/data/2026-2027   # needs: pip install pulp highspy
```

## Known limitations

- The verdict only suggests one-for-one swaps, so it never sells two players to afford one expensive one.
- Money left in the bank has no value in the verdict, and the best XI is chosen on the three-gameweek total, not week by week.
- With a wildcard, the squad is improved one swap at a time instead of being rebuilt from scratch.
- FPL hides a manager's transfers for the coming gameweek until its deadline, so the advice is on the squad and free transfers as they were at the last deadline. Run it before making this week's transfers (or pass the free transfers left with `--free-transfers`, knowing the squad shown is the old one).
- Free transfers are worked out from the history, not read: a one-off top-up FPL might give during the season (as in 2025/26) isn't in the history, so the number can be too low then. `--free-transfers` corrects it.
- Airflow runs locally, so it only runs while the laptop and Docker are on. Missed hours are not replayed (`catchup=False`): the next check refreshes once if the data is old.
- The projection parameters (half-life, horizon, home advantage) are starting values. They will be checked against real points once enough predictions are saved.

## Data and credits

- Player and match data: [FPL-Core-Insights](https://github.com/olbauday/FPL-Core-Insights) by olbauday, used with attribution as the author requests.
- FPL data belongs to the Premier League. This is a non-commercial, educational project.
- The source data is downloaded by the pipeline and is not stored in this repository. No personal data (team IDs, ranks, names) is stored.
