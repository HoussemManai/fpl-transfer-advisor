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
ingestion/   download, hashing, validation, quarantine      (Week 2)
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
python -m ingestion run       # fetch the source, copy new/changed files to the raw layer
python -m ingestion status    # last runs and how many files are tracked
python -m pytest -q           # tests
```

**What a run does so far (extract stage):** it updates a local Git checkout of the source (only the 2026-27 season), hashes every tracked file and compares the hashes with `meta.pipeline_state`. Only new or changed files are copied, unchanged, into `data/raw/season=2026-2027/commit=<sha>/`, with a `_manifest.json`. A run with no changes is logged as `skipped`. The state (watermark) is updated only after the run succeeds, so a failed run is simply redone next time.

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
