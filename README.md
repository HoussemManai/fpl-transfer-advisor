# FPL Transfer Advisor

A data pipeline that helps Fantasy Premier League (FPL) managers answer one question before every gameweek deadline: **should I make a transfer, and if so, who goes out and who comes in?**

The answer is one verdict per gameweek, with the numbers behind it: *transfer X for Y*, *roll the transfer*, or *keep the player*.

Data engineering capstone project · Houssem Manai · Garlic-Runs cohort

![Architecture](docs/architecture.png)

Step-by-step flow, from new data to the verdict: [docs/flow.png](docs/flow.png)

## Status

| Phase | State |
|---|---|
| Week 1: Design and feasibility tests | ✅ done ([plan](docs/capstone_week1_fpl.md), [user research](docs/user_research.md)) |
| Week 2: Ingestion, raw and clean layers | 🔄 in progress |
| Week 3: dbt models, projections, Airflow, tests | ⏳ |
| Week 4: Streamlit app and documentation | ⏳ |

## The main engineering challenge

The source rewrites past gameweeks after publishing them (the GW11 file changed in 10 commits over 3 days). A simple "last gameweek processed" watermark would miss those changes, so the pipeline uses file hashes, idempotent upserts and a freeze-and-reopen rule for old gameweeks. Details in the [Week 1 plan](docs/capstone_week1_fpl.md).

## Repository structure

```
docs/        Week 1 plan, user research, full reference, architecture and flow diagrams
sql/init/    database schemas and bookkeeping tables (run on first start)
scripts/     Week 1 feasibility tests (exploration, backtest, transfer example)
ingestion/   extract, validation, quarantine, silver load   (Week 2)
dbt/         clean and curated models, tests, snapshots      (Week 3)
airflow/     DAGs scheduled from the FPL deadlines           (Week 3)
app/         Streamlit dashboard                             (Week 4)
tests/       pytest tests                                    (Weeks 2–3)
```

## Start the database

Needs Docker Desktop.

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
3. **Watermark.** `meta.pipeline_state` is updated only after every stage succeeded, so a failed run is simply redone next time.

Every stage writes a row to `meta.pipeline_run_log`.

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

## Data and credits

- Player and match data: [FPL-Core-Insights](https://github.com/olbauday/FPL-Core-Insights) by olbauday, used with attribution as the author requests.
- FPL data belongs to the Premier League. This is a non-commercial, educational project.
- The source data is downloaded by the pipeline and is not stored in this repository. No personal data (team IDs, ranks, names) is stored.
