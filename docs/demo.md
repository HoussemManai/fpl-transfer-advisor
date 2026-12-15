# Demo: from the source to a transfer recommendation

About ten minutes. Docker Desktop must be running, and the steps in the README's "Quickstart" section done once.

```bash
cd fpl-transfer-advisor
source .venv/bin/activate
docker compose up -d
```

## 1. Run the pipeline

```bash
python -m ingestion run
```

Each of the 156 source files is hashed and compared with the last run. Only changed files are copied to raw, validated and loaded, then dbt rebuilds the gold layer and runs its tests. If nothing changed, extract and load are skipped and only dbt runs. The last line should end with `43 passed, 1 warnings, 0 errors`: 15 models, 1 seed and 28 tests, one of which warns about the empty Elo column in the source.

## 2. See what happened

```bash
python -m ingestion status
```

One line per stage and run: files checked and changed, rows read, quarantined and removed, the source commit. Below it: why a failed stage failed, and the last successful run. The first full load, later updates with a few changed files, and runs where nothing changed are all visible.

## 3. Look at the quarantine

```bash
python -m ingestion quarantine                          # rows per rule and per file, 5 example rows
python -m ingestion quarantine --file GW14 --examples 3   # one gameweek's file, 3 examples
```

So far every quarantined row is a shot with no player in the source. Why these rows are kept, and why they don't affect the predictions, is explained in [design_decisions.md](design_decisions.md).

## 4. Get a recommendation

```bash
python -m advisor verdict --team-id <team id>
python -m advisor verdict --team-id <team id> --details
```

The first lines say which data the advice uses and which deadline it is for. Then comes the recommendation: the transfer (or save it), why, the captain and advice on all four chips. `--details` adds the squad, the best move in each position and where the points come from.

Two checks that show the rules at work:

```bash
python -m advisor verdict --team-id <team id> --free-transfers 5    # override the number worked out from the history: explains why a saved transfer is used now
python -m advisor verdict --team-id <team id> --chip wildcard       # stops if the wildcard was already played
```

## 5. The dashboard

```bash
streamlit run app/app.py
```

Open http://localhost:8501 and enter a team ID. The **Advisor** page shows the verdict first, then each move with where the incoming player's points come from, the chips, and the XI and bench for the next gameweek. The **Pipeline** page shows the last successful run and its source commit, recent runs, rows per layer, the quarantine per file, and how the projections compared with real points and FPL's own forecast.

## 6. Run the tests

```bash
python -m pytest -q -rs     # -rs lists the skipped tests and why
```

The test suite covers hashing, validation, source corrections (withdrawn and broken rows), the reconciliation of the gold projections against an independent pandas calculation, the schedule, recovery after a failed stage, the Airflow DAG, the selling price, the API reader, the transfer rules, the timing messages, the chips, the shared advise() service, the dashboard and the recommendation text. Without Postgres or Airflow running, the tests that need them are skipped. CI starts its own Postgres, so there only the gold reconciliation and the Airflow DAG tests are skipped.
