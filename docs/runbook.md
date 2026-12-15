# Runbook

What to check, what to do when something fails, and which operations are safe. Commands run from the project folder with the virtual environment active.

## Routine checks

| Check | Command | Healthy looks like |
|---|---|---|
| Database up | `docker compose ps` | `fpl-postgres` is `healthy` (and `fpl-airflow` `Up`, if you use Airflow) |
| Recent runs | `python -m ingestion status` | the last run's stages are `success` or `skipped`; "last successful run" is recent |
| Rejected rows | `python -m ingestion quarantine` | only the known rule (`shot without player`) and a stable count |
| Scheduler | http://localhost:8080, DAG `fpl_pipeline` | green runs after new source commits, pink (skipped) checks in between, no red |

## Investigating a failed run

1. **Airflow:** the red task shows which stage failed. Open it, then **Logs**: the last lines say what went wrong.
2. **`python -m ingestion status`:** the "why it failed" section prints the stored error message, and the table shows how far the run got.
3. **`python -m ingestion quarantine`:** shows the rows that were rejected one by one while the rest of their file loaded (which rule, which file, example rows as they were in the source; filter with `--rule`, `--file GW14` or `--examples 20`). A file rejected as a whole (`SchemaError`, `TooManyBadRows`) isn't there: look at the file in `data/raw/season=2026-2027/commit=<sha>/`.

A failed run never moves the watermark, so the next run (hourly in Airflow, or by hand) processes the same files again.

## Troubleshooting

| Symptom | Cause | What to do |
|---|---|---|
| "Postgres isn't reachable" (exit code 2) | Docker or the database container isn't running | `docker compose up -d`, wait for `healthy` in `docker compose ps`, rerun |
| `SchemaError` in load | a source file lost or renamed a column | nothing is written. `python -m ingestion status` names the file and the missing columns; check it in `data/raw/season=2026-2027/commit=<sha>/`. If the source changed for good, update the column list in `ingestion/validate.py` |
| `TooManyBadRows` in load | more than 5% of a file's rows broke a rule (20% for shots) | nothing from that file is written, and its rows are **not** in quarantine (the run stops before that step). `python -m ingestion status` shows the file, how many rows failed and the first rule; the file itself is in `data/raw/season=2026-2027/commit=<sha>/`. Usually a broken upload at the source that a later commit fixes |
| `ShrunkFile` in load | a revised file lost more than half its rows, or became empty | the last good data stays in silver. Wait for the source to publish a complete file; the run goes green by itself then |
| dbt test failure in transform | gold data broke a rule (e.g. availability outside 0 to 1) | the watermark isn't saved. `set -a; source .env; set +a; dbt build --project-dir dbt --profiles-dir dbt` shows which test and model; fix, then rerun |
| FPL API down or 503 | FPL is slow or under maintenance, often near deadlines | the advisor retries 3 times. The scheduler falls back to the deadlines in `silver.gameweeks`. Try again a few minutes later |
| "projections were built before a deadline that has passed" | no run since the last deadline | `python -m ingestion run` (or Trigger in Airflow), then ask for the verdict again |
| Airflow page doesn't open | the container is still starting, or port 8080 is taken | `docker logs -f fpl-airflow`; if 8080 is taken, stop the other app or change the left number in `ports:` |

## Safe operations

- **Rerun anything:** `python -m ingestion run`. Loads are upserts and every stage is safe to repeat, so a rerun never duplicates data.
- **Reprocess every file:** `python -m ingestion run --full`, after changing validation rules or the silver schema. It also removes rows loaded before lineage existed. Rows of a file that disappeared from the source are kept (see below).
- **A source file disappeared:** every run logs a warning and `python -m ingestion status` lists it under "files missing from the source", with the rows kept. Normal and `--full` runs both keep its rows. If the source really withdrew it (check the source repo first), confirm that one file: `python -m ingestion confirm-deleted --path "<path as listed>"`, then `python -m ingestion transform`. That removes its rows and forgets its hash, so if the same file comes back later, the next run loads it again.
- **Rebuild gold only:** `python -m ingestion transform`.
- **Never run `dbt build --full-refresh` on the live database.** `gold.fct_prediction_history` is incremental: it keeps the projection saved before each deadline, and the accuracy check is built on it. A full refresh would rebuild it from today's data only, and the saved history could not be recreated.
