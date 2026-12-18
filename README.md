# FPL Transfer Advisor

![CI](https://github.com/HoussemManai/fpl-transfer-advisor/actions/workflows/ci.yml/badge.svg)

Every week before the Fantasy Premier League deadline I have the same question: should I make a transfer, and if so, who goes out and who comes in? This project answers it from data. You give it your FPL team ID and it tells you whether to transfer, roll the transfer or keep the team, with the points behind the advice, plus the captain and when to play your chips.

Data engineering capstone · Houssem Manai · Garlic-Runs cohort

## What it does

- **Advice for one squad.** The transfer (or not), captain and vice-captain, when to play each of the 4 chips, and the lineup for the next gameweek. An optional −4 hit is shown only if you switch it on. The dashboard and the command line call the same code (`advisor/service.py`), so they always agree. No FPL team ID, or the FPL API is down? **Try a sample squad** gives the same advice for a demo squad.
- **A source that changes under you, handled safely.** If the source corrects, removes or brings back a file, silver follows it. Nothing is deleted without your confirmation, and a run that stops halfway is fixed by the next one.
- **A pipeline you can watch.** The Pipeline page shows how fresh the data is, the last runs, how much data each layer holds, the rejected rows with examples, and how accurate the projections were compared with FPL's own forecast.

## Architecture

```mermaid
flowchart LR
    S[FPL-Core-Insights<br/>156 CSV files on GitHub] --> E[Extract<br/>hash check per file]
    E --> R[(Raw files<br/>one folder per source commit)]
    R --> V[Validate]
    V -->|bad rows| Q[(Quarantine)]
    V --> SI[(Silver<br/>8 tables in Postgres)]
    SI --> D[dbt<br/>15 models, 28 tests]
    D --> G[(Gold<br/>projections)]
    G --> A[Advisor<br/>transfer verdict]
    F[FPL API<br/>squad by team ID] --> A
    AF[Airflow<br/>hourly check] --> E
    A --> ST[Streamlit dashboard<br/>Advisor and Pipeline pages]
    G --> ST
```

ELT in batches, with a medallion layout: raw files on disk, silver and gold in Postgres. The dashboard shows the advice and the pipeline's health from the same tables and the same advisor code as the command line.

The hard part is the source itself: it rewrites old gameweeks after publishing them (the GW11 file changed 10 times in 3 days). So the pipeline doesn't track "the last gameweek loaded". It hashes every file, reprocesses any file that changed, and upserts, so running it twice gives the same result. When a corrected file drops or breaks a row, that row is removed from silver too.

## Quickstart

Needs Docker Desktop and Python 3.13.

```bash
cp .env.example .env                # set a password (letters and digits)
docker compose up -d                # Postgres on localhost:5433
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements-app.txt   # the pipeline, plus Streamlit for the dashboard

python -m ingestion run             # load new or changed source files, build gold with dbt
streamlit run app/app.py            # the dashboard: http://localhost:8501
```

In the dashboard, enter your team ID (the number in the address of your team's Points page on the FPL website), or click **Try a sample squad**. The same advice is available in the terminal: `python -m advisor verdict --team-id <your FPL team id>`, with `--details` for the full breakdown.

To run the pipeline on a schedule instead of by hand:

```bash
docker compose --profile airflow up -d --build    # first time takes a few minutes
```

Then open http://localhost:8080 (only reachable from this computer) and switch on `fpl_pipeline`. Every hour it checks whether there's anything to do: a new commit in the source, an FPL deadline less than 3 hours away (deadlines come from the FPL API), or data older than a day. Otherwise it skips.

| Command | What it does |
|---|---|
| `python -m ingestion run` | load new or changed source files, build gold with dbt |
| `python -m ingestion run --full` | reprocess every file (after changing a validation rule) |
| `python -m ingestion status` | last runs, why a failed one failed, files missing from the source |
| `python -m ingestion quarantine` | rejected rows per rule and file, with examples |
| `python -m ingestion confirm-deleted --path "<path>"` | the source really withdrew a file: remove its rows |
| `python -m advisor verdict --team-id <id>` | the advice in the terminal (`--details` for the breakdown) |
| `python -m pytest -q -rs` | the tests |

## Example

```
RECOMMENDATION FOR THE GW16 DEADLINE
  Transfer:  Tavernier → Gibbs-White  (free transfer, +3.2 pts over the next 3 gameweeks)
             why: goals 7.5 · bonus 2.3 · assists 2.1  ·  next: EVE (H) 6.3, MUN (A) 6.5, NEW (A) 5.3
  Captain:   Gibbs-White (vice Barnes)
  Chips:     Keep Triple Captain: your captain projects 6.3 pts in GW16 (worth playing from about 9, e.g. a double gameweek).
```

## How it works, in short

- **Projections** (dbt): recent form per 90 minutes, weighted towards the last few games, adjusted for each opponent's xG and turned into FPL points with the official scoring rules, for the next 3 gameweeks.
- **Verdict**: a transfer is suggested when it adds at least 1.5 points to your team (6 if it costs a −4 hit). The team is valued week by week, with a new best XI each gameweek, as a manager would pick it. Free transfers are worked out from your transfer history.

## Data quality and volume

| | |
|---|---|
| Volume | 156 source files per season (about 680 players), 8 silver tables, 15 dbt models and 1 seed (the scoring rules) in gold |
| Validation | a missing column stops the run before anything is saved; a row that breaks a rule goes to quarantine with the reason; a file with more than 5% bad rows (20% for shots) stops the run |
| Corrections | a corrected file replaces its old rows, including rows the source removed; a file that suddenly loses most of its rows stops the run instead of deleting them; a file gone from the source keeps its rows until you confirm |
| Recovery | a run that fails anywhere is redone by the next one, even if the source changed back in between |
| Tests | about 170 pytest tests, run by GitHub Actions (with Postgres 16) on every push and pull request; 27 dbt data tests and 1 dbt unit test, run by the pipeline in every `dbt build` |
| Accuracy | each projection is saved before the deadline (`gold.fct_prediction_history`) and compared with the real points and FPL's forecast (`gold.mart_prediction_accuracy_gw`) |

The details are in [docs/how_it_works.md](docs/how_it_works.md), the reasons for the main choices in [docs/design_decisions.md](docs/design_decisions.md), a 10-minute walkthrough in [docs/demo.md](docs/demo.md), and what to do when something goes wrong in the [runbook](docs/runbook.md).

## Project timeline

- **Week 1:** the [plan](docs/capstone_week1_fpl.md), a [survey of 8 FPL managers](docs/user_research.md) and feasibility scripts.
- **Week 2:** the pipeline end to end, from the source files to a verdict for a real team ([status at the end of Week 2](docs/week2_status.md)).
- **Week 3:** Airflow, CI, recovery and correction tests, all four chips, free transfers from the history, the accuracy check (described in [how_it_works.md](docs/how_it_works.md) and [design_decisions.md](docs/design_decisions.md)).
- **Week 4:** the Streamlit dashboard (advice by team ID, pipeline health), the runbook, and the final presentation on 18 December.

## Tech stack

Python 3.13 · Postgres 16 in Docker Compose · dbt · Airflow 3.4 · pytest and dbt tests · GitHub Actions (with its own Postgres) · FPL public API · Streamlit

## Repository

```
app/            Streamlit dashboard: Advisor and Pipeline pages
ingestion/      extract, validation, quarantine, silver load, schedule
dbt/            gold models, scoring rules, data tests
advisor/        squad from the FPL API, verdict, chips; service.py is shared by the CLI and the app
orchestration/  Airflow DAG and its Docker image
tests/          pytest
docs/           plan, user research, design decisions, how it works, runbook, demo
scripts/        Week 1 feasibility tests
```

## Known limitations

- Transfers are one for one: it never sells two players to afford one expensive one, and it doesn't save money for a later week.
- FPL hides this week's transfers until the deadline, so the advice uses your squad as it was at the last deadline. Run it before you make your transfers.
- Free transfers are worked out from the history. A one-off top-up from FPL wouldn't show there; `--free-transfers` corrects it.
- Airflow runs on my laptop, so it only runs while the laptop and Docker are on.
- A player added mid-season with no match yet has no projection. In your squad he is kept and labelled "Insufficient history", never suggested as a sale or captain, and counts as 0 in the lineup and Bench Boost sums. He is never suggested as a buy. If his first price hasn't arrived either, he shows "Price unavailable".
- At the end of the season there are no fixtures left to project, so the advice stops; a new season needs a new `season=` folder and a fresh start of the free-transfer count.
- The model settings (form half-life, home advantage) are starting values. Only a few gameweeks of accuracy have been measured so far.

## Data and credits

Player and match data: [FPL-Core-Insights](https://github.com/olbauday/FPL-Core-Insights) by olbauday, used with attribution as the author asks. FPL data belongs to the Premier League; this is a non-commercial, educational project. The source data isn't stored in this repository, and no personal data (team IDs, ranks, names) is stored anywhere.
