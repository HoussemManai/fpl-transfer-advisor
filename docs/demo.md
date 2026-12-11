# Demo: from the source to a transfer recommendation

About ten minutes. Docker Desktop must be running, and the steps in the README's "Start the database" section done once.

```bash
cd fpl-transfer-advisor
source .venv/bin/activate
docker compose up -d
```

## 1. Run the pipeline

```bash
python -m ingestion run
```

Each of the 156 source files is hashed and compared with the last run. Only changed files are copied to raw, validated and loaded, then dbt rebuilds the gold layer and runs its tests. If nothing changed, extract and load are skipped and only dbt runs. The last line should end with `41 passed, 1 warnings, 0 errors` (the warning is the empty Elo column in the source).

## 2. See what happened

```bash
python -m ingestion status
```

One line per stage and run: files checked and changed, rows read, rows quarantined, the source commit. The first full load, later updates with a few changed files, and runs where nothing changed are all visible.

## 3. Look at the quarantine

```bash
docker exec -it fpl-postgres psql -U fpl -d fpl -c \
"select failed_rule, count(*) from meta.quarantine_records group by 1;"

docker exec -it fpl-postgres psql -U fpl -d fpl -c \
"select source_file, failed_rule, left(row_data::text, 90) from meta.quarantine_records limit 3;"
```

So far every quarantined row is a shot with no player in the source. Why these rows are kept, and why they don't affect the predictions, is explained in [design_decisions.md](design_decisions.md).

## 4. Get a recommendation

```bash
python -m advisor verdict --team-id <team id>
python -m advisor verdict --team-id <team id> --details
```

The first lines say which data the advice uses and which deadline it is for. Then comes the recommendation: the transfer (or save it), why, the captain and the Bench Boost advice. `--details` adds the squad, the best move in each position and where the points come from.

Two checks that show the rules at work:

```bash
python -m advisor verdict --team-id <team id> --free-transfers 5    # override the number worked out from the history: explains why a saved transfer is used now
python -m advisor verdict --team-id <team id> --chip wildcard       # stops if the wildcard was already played
```

## 5. Run the tests

```bash
python -m pytest -q -rs     # -rs lists the skipped tests and why
```

The test suite covers hashing, validation, source corrections (withdrawn and broken rows), the reconciliation of the gold projections against an independent pandas calculation, the schedule, recovery after a failed stage, the Airflow DAG, the selling price, the API reader, the transfer rules, the timing messages, the chips, the shared advise() service and the recommendation text. Without Postgres or Airflow running, the tests that need them are skipped. CI starts its own Postgres, so there only the gold reconciliation and the Airflow DAG tests are skipped.
