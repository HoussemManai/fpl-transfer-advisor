# Capstone Project: Week 1 Preparation

**Project:** FPL Transfer Advisor. Should a manager make a transfer this gameweek?
**Author:** Houssem Manai, Garlic-Runs cohort
**Date:** 25 November 2026

> This is the short version. The full tables, the data catalog and a glossary of FPL terms are in `capstone_week1_details.md` (same folder).

---

## 1. Project Overview

### FPL in 30 seconds

Fantasy Premier League (FPL) is a free online game. Every manager gets £100m to build a squad of 15 real Premier League players. Those players earn points from real matches: minutes played, goals, assists, clean sheets, defensive work and bonus points.

The season has 38 rounds called gameweeks, and each one has a deadline. Between deadlines, managers can swap players. There is one free transfer per gameweek, unused ones can be saved (up to 5), and every extra transfer costs 4 points (a "hit").

From a data point of view, it works like a portfolio. The players are assets with changing prices, the budget is fixed, and every extra trade has a transaction cost.

### The idea

The idea comes from my own first FPL season: before a recent deadline, with one free transfer, it was hard to tell whether changing a player was worth it or not.

The project is a data pipeline that follows the FPL calendar and turns the weekly data into comparable projections for every player. With them, a manager can decide before the deadline whether a transfer is worth it.

The target users are FPL managers who already have a squad and 10 to 20 minutes before the deadline, from first-season players to people who have played for years.

The problem: the information for one transfer decision is spread over many files and gameweeks (injuries, minutes, expected goals, defensive work, fixtures, prices), and it is hard to compare across positions. On top of that, every transfer has a cost.

**Core question:** Should the manager make a transfer this gameweek, and if so, who goes out and who comes in?

**Answer:** one verdict per gameweek, with the numbers behind it. Either *transfer X for Y* (+N points), *roll the transfer* (the gain is too small), or *keep the player* (the gain doesn't cover the 4-point hit).

**Illustrative example** (a real, traceable one is in section 5): the day before the GW12 deadline, a manager has one free transfer. His forward is injured until March, and one of his defenders has stopped starting. The dashboard recommends using the free transfer on the forward (+9 points) and keeping the defender: a second transfer would cost 4 points but only gain 2.1.

The user questions come from FPL communities (Fantasy Football Scout, OneFPL, the official FPL site). The ones that come up again and again: Is this player injured or losing his place? Who is the best replacement for the budget? Is a hit worth it, or is it better to roll? Where do his points actually come from?

### Similar tools and what is different

FPL planners already exist: Plan FPL (partnered with Fantasy Football Scout), OneFPL, FPL.team and others. They plan transfers, chips and captains, and some show live ranks. Their existence confirms the problem is real, and their rules (one free transfer, banked up to five, −4 per extra move, injury flags) match the decision logic here.

This project is not competing with them as a product. It is about the data engineering behind such a tool, and it differs in three ways:
- Transparent: the projection formula is open and config-driven, and every projection is split into routes to points. Several commercial tools rely on paid, closed prediction data.
- Measured: projections are saved before every deadline and compared with real points and with FPL's own forecast, so the accuracy is visible.
- Reliable data foundation: the pipeline handles a source that rewrites its own history, keeps every raw version, and can rebuild any gameweek.

Ideas taken from these tools: a fixture heatmap for the squad, a squad rating (projected points of the starting 11), and later "act now or roll and act next week" planning.

---

## 2. Data

| Source | Role | Checked |
|---|---|---|
| FPL-Core-Insights (GitHub), 2026-27 | Main source: player stats per gameweek, match stats, shots, fixtures, team strength. CSV, updated several times a day | ✅ profiled |
| Same repo, 2024-25 and 2025-26 | Testing the projections on full past seasons | ✅ complete |
| Official FPL API | Fallback, and an optional way to import a user's squad | ✅ tested, same 674 players and same next gameweek |
| vaastav/Fantasy-Premier-League | Second fallback | ✅ exists, but a few gameweeks behind |

FPL-Core-Insights is the main source because it keeps a snapshot of every gameweek. The official API only shows the current state, so it has no history. Its field names are the same, which makes it a good fallback.

Rejected: betting odds and commercial data (paid), and scraping other FPL tools (against their terms).

Findings from exploring the data:
- One row per player per gameweek (87 columns), plus tables per player per match and per shot. About 25,600 player-gameweek rows per season, so the data is small.
- The keys are clean: no duplicates and no unknown player ids. FPL gives players a new id every season, so the stable `player_code` is used as the player key.
- The calendar is irregular. GW12's deadline is on a Friday, GW13's on a Tuesday and GW14's on a Saturday.

Quality issues and limitations:

| Issue | Evidence | Handling |
|---|---|---|
| Past gameweeks change after they are published | The GW11 file changed in 10 commits over 3 days | Incremental loads based on file hashes, plus upserts (section 4) |
| Cup and European matches in the same folder | GW5 has 695 player-match rows, only 398 from the Premier League | Read only the Premier League folder |
| Shots without a player | 351 of 3,026 | Quarantine |
| "Chance of playing" empty for 42% of players | In FPL, empty means no news, so the player is fit | Empty and available counts as 100% |
| No selling price and no user squad | Prices and price changes are in the data, but not what each manager paid, and the selling price depends on the purchase price | In the MVP the manager confirms the selling price shown in the FPL app, only for players being considered for sale. Team-id import (tested) makes it automatic later |

---

## 3. Pipeline Design

![Architecture](architecture.png)

*Text version of the same diagram (same components and names):*

```
FPL-Core-Insights (GitHub, main source)        Official FPL API (fallback, injuries)
        │                                               │
  Change detector  (new commit? compare file hashes)    │
        │                                               │
  Ingestor  (downloads changed files only)              │
        │                                               │
  RAW / bronze  (every file version kept)               │
        │                                               │
  Validator ──► Quarantine (bad rows + failed rule)     │
        │                                               │
  CLEAN / silver  (PostgreSQL, upserts)  ◄──  Pre-deadline refresher (status, news, price)
        │
  dbt  (models, tests, snapshots, freshness)
        │
  CURATED / gold  (projections, prediction history)
        │
  Streamlit: My squad · Replacement finder · Pipeline health  ◄──  Manager input (not stored)

Airflow schedules every step from the FPL deadlines · Pipeline metadata: hashes, watermark, run log
GitHub Actions CI: lint, pytest, dbt build on every push
```

**Why three layers.** The source rewrites past gameweeks, so every raw version is kept. That makes it possible to reprocess the data or check what it said before a deadline. Cleaning and business logic sit in separate layers, so each one can be tested on its own. Loading straight into final tables would lose the old versions, and with only two layers, cleaning and logic would get mixed up.

**Pipeline vs dashboard.** dbt produces projections for every player; the pipeline never sees anyone's squad. The dashboard takes the manager's squad, confirmed selling prices, bank and free transfers, and evaluates the swaps when it is opened, so the squad is never stored. Formation and chips only change this dashboard step, not the pipeline.

**Scheduling.** The deadlines come from FPL itself: there is a `deadline_time` for each of the 38 gameweeks, 90 minutes before the first kickoff. They are read again on every run, so a postponed match moves the schedule. Airflow checks GitHub every 6 hours and only reloads when the source has changed.

**Fresh injury news.** FPL's injury fields cover injuries from any competition, Champions League included, but injury news can change while GitHub doesn't, and the GitHub copy only refreshes a few times a day. So the official API refresh has its own trigger, independent of GitHub: it reads injury status, news, chance of playing and price straight from the official FPL API (one call, already tested), targeting about 3 hours before each deadline. Each refresh records when it succeeded, and the dashboard shows that time.

**Governance.** FPL data belongs to the Premier League. It is reused with attribution in a non-commercial project. Player data is public, no user data is stored, and secrets live in a `.env` file that is not committed.

**Tools.** Python, PostgreSQL, dbt, Airflow, Docker Compose, Streamlit, and GitHub Actions for CI. PostgreSQL fits because the data is small and it supports upserts and transactions. Not used: Spark (the data is tiny), Kafka (decisions happen once per gameweek) and machine learning (a transparent formula is easier to explain and test).

---

## 4. Reliability

- **Bad data.** A missing column stops the run before anything reaches the clean layer. Bad rows go to a quarantine table together with the rule they failed, and the run continues. If more than 5% of a file fails, the run stops.
- **Duplicates.** Loads are upserts on natural keys (player and gameweek), so running the pipeline twice gives the same result.
- **New and changed records.** Tracking only "the last gameweek processed" is not enough here, because old gameweeks keep changing. Instead, a hash is stored for every source file, and only changed files are reprocessed. A gameweek is frozen once FPL has finalised it and its files stop changing. If a later commit still touches a frozen file, the gameweek is reopened and the affected totals are rebuilt.
- **A run that stops halfway.** Each gameweek loads in one transaction, and the watermark only moves after a successful run. The next run simply redoes the unfinished part.
- **Logging.** One row per stage per run: rows read, valid, quarantined and written, plus status and error message.
- **Testing.** pytest for the logic (injury news parsing, selling price, decision rule) and dbt tests for the tables. Both run in CI on a small sample dataset in the repo. Package versions are pinned, because two pandas versions already gave different results on tied values during testing.
- **Time.** Everything is stored in UTC, like the FPL deadlines. The dashboard shows local time.
- **Extra.** Price and injury history with dbt snapshots, a freshness check before each deadline, and a command to rebuild any gameweek from the raw data.
- **Failure demos (Week 3):** a renamed source column, bad rows injected on purpose, and a run killed halfway through.

---

## 5. Data Model and Transformations

| Table | Grain | Purpose |
|---|---|---|
| `dim_player`, `dim_team`, `dim_gameweek` | player / team / gameweek | Names, positions, team strength, deadlines |
| `fct_player_gameweek` | player × gameweek | Points, minutes, expected goals, defensive actions, price, availability |
| `mart_transfer_candidates` | player × upcoming gameweek | Projected points per gameweek, value per £m, rank within the position |
| `fct_prediction_history` | player × gameweek × snapshot | Projections saved before each deadline, to measure accuracy later |
| `mart_fixture_ticker` | team × next 6 gameweeks | Fixture difficulty per gameweek, for the squad heatmap |

Columns: the ones that answer a manager's question are kept. Empty columns, rank columns and cup rows are dropped. Most of the work is in the added columns, which come from the transformations below.

**Main transformations**
1. **Availability per upcoming match.** Injury news like "Expected back 20 Dec" becomes a return date. A player who is out until March then counts as zero for all three upcoming gameweeks, not just the next one.
2. **Minutes trend and rotation risk.** Minutes in the last three gameweeks compared with the three before, next to how many matches the club played. A missing fixture is not the same as being dropped. European matches are in the source too, with the same player ids, so a player who played 90 minutes in Europe two days before the gameweek gets a rotation warning.
3. **Form.** All previous gameweeks are used, with recent ones weighted more. In testing, this worked better than using only the last 3 or the last 6.
4. **Routes to points.** The reviewers pointed out that context matters, with the example of Van Dijk at corners and of full-backs who attack. So every projection is split into goals, assists, clean sheets, defensive work and bonus. Defenders also get a profile: attacking full-back, set-piece threat or defensive worker.
5. **Fixture difficulty.** Based on team strength ratings.
6. **Projected points.** Calculated per gameweek for the next three, using FPL's scoring rules from a config file.

**Budget.** The budget for a transfer is the selling price of the outgoing player plus the money in the bank. The manager confirms that selling price from the FPL app, because it depends on when the player was bought: a player can fall from £6.0m to £5.0m and then rise to £5.4m, and someone who bought him at £5.0m sells for £5.2m, not £5.4m. After the season starts, the total budget is no longer £100m but the squad's current value plus the bank, because prices move every week. When a player's price has risen, FPL only gives the manager half of the rise (rounded down) when selling. Example: De Cuyper went from £4.5m to £5.5m this season, so a manager who bought him at the start sells him for £5.0m. Price changes since the season start (`cost_change_start`) are shown as a hint, but the confirmed selling price is what counts.

**Decision rule (applied in the dashboard).** For each player the manager might sell, the best replacement at the same position within budget is found. The gain is the difference in projected points. With a free transfer, the swap is only recommended if the gain is at least 1.5 points; otherwise the advice is to roll. Without a free transfer, the gain has to be more than the 4-point hit.

**Several free transfers.** Careful managers often save transfers and arrive with 2 or 3. They don't need one answer, they need to see what each extra transfer is worth. The dashboard makes the best swap first, updates the bank and the club limits, searches again, and shows the result step by step (example numbers):

| Option | Gain over 3 gameweeks | Cost | Verdict |
|---|---|---|---|
| Use 1 transfer: A for X | +9.4 | free | worth it |
| Use 2: also B for Y | +3.1 more | free | worth it |
| Use 3: also C for Z | +0.8 more | free | too small, save it |
| Use 4: also D for W | +2.0 more | −4 | not worth the hit |

So the advice here is two transfers, saving the third. One exception: at most 5 free transfers can be saved, so a manager who already has 5 should use one even for a small gain, or it is lost. Going one swap at a time can miss combinations (selling an expensive defender to afford a much better midfielder), so the extension uses the squad builder for this too, with a limit on how many players change.

**Worked example with real data** (`transfer_example.py`, data after GW11, decision for GW12, horizon GW12–14):

| Step | Value |
|---|---|
| Out | João Pedro (FWD), status injured, news "Thigh injury - Unknown return date", owned by 27.7% |
| Selling price | £7.5m (assumed bought at the season-start price of £7.5m; current price £7.6m, half of the £0.1m rise is rounded down to 0) |
| Bank | £1.5m (assumed) |
| Budget | £7.5m + £1.5m = £9.0m |
| Projection out | GW12 0.0 · GW13 0.0 · GW14 0.0 = 0.0 (unknown return date, so unavailable for the whole horizon) |
| Best affordable forward | Evanilson, £6.6m, available |
| Projection in | 6.17 per match × 3 = 18.5 (18.51, rounded) |
| Where 6.17 comes from | per 90: appearance 2.00 + goals 4 × xG/90 0.74 = 2.98 + assists 3 × xA/90 0.08 = 0.23 + bonus 1.38 − cards 0.02 = 6.56, × expected minutes 85/90 = 6.17 |
| Gain | 18.5 − 0.0 = +18.5 (vs an empty slot) |
| With a free transfer | cost 0, net +18.5 → transfer |
| Without one | cost 4, net +14.5 → still transfer |

Next best options: Barry £5.7m (16.5), N. Jackson £7.3m (15.3). This first version has no fixture difficulty yet, so all three gameweeks get the same value; Week 3 adds it.

**Chips.** Every manager has two sets of chips this season, one per half, and the first set expires at the GW19 deadline. The pipeline does not change for chips. It already gives projections per gameweek, and the dashboard applies the chip rules:

| Chip | What it does | In the MVP | Later |
|---|---|---|---|
| Wildcard | Unlimited permanent transfers for one gameweek | No hit cost that week, so the verdict suggests a rebuild instead of a single swap | Squad builder over the next 3–5 gameweeks |
| Free Hit | Unlimited transfers for one gameweek only | Same: no hit cost | Squad builder for the next gameweek |
| Bench Boost | Bench players' points also count | Bench's projected points for this gameweek | Best gameweek to play it |
| Triple Captain | Captain scores 3 times instead of 2 | Captain pick (highest projection in the squad) | Best gameweek to play it |

The manager enters which chips are left and whether one is being played this week. The dashboard also shows how many first-half chips are left before GW19.

---

## 6. Scope

The MVP is the full pipeline plus a Streamlit app with three pages:
1. **My squad:** the verdict (transfer, roll or keep), the best swap for each problem side by side, what each extra transfer adds, a squad rating (projected points of the best starting 11), a fixture heatmap for the next 6 gameweeks, a captain pick, and chip advice.
2. **Replacement finder:** the best options by position and price. It also works without a squad.
3. **Pipeline health:** recent runs, quarantined rows, how fresh the data is and when the injury refresh last succeeded. Streamlit stays the manager's tool; Grafana could be added later as a separate view for pipeline health.

Extensions, in order of priority: squad import by team id (what users of other FPL tools expect; already tested) and a squad builder that picks the best 15 from scratch (useful for new players, Wildcard and Free Hit; a working prototype already exists), then "act now or roll and act next week" planning, bench cover, chip timing, a price-rise flag from transfers in and out, and a backtest on a full season.

Out of scope: full price prediction, live points and live ranks during matches, multiple saved plans, cloud deployment, and storing users.

Success criteria:

| Area | Criterion |
|---|---|
| Correct data | All dbt tests pass, a rerun changes nothing, and changed source files are picked up by the next run |
| Fresh data | Before every deadline, the curated tables include the latest source commit and an injury refresh from the last 6 hours |
| Robustness | All three failure demos recover without duplicates or lost data |
| Useful product | Projections are saved before every deadline and compared reproducibly with actual results (and with FPL's own forecast) |
| Reproducible | Someone else can start it with one command from the README |

---

## 7. Decisions, Assumptions and Risks

Main decisions: batch instead of streaming, incremental loads based on file hashes instead of a "last gameweek" marker, quarantine instead of failing the whole run, a formula instead of machine learning, and manual squad input for the MVP.

Assumptions: the source keeps its layout this season, the scoring config matches the 2026-27 rules, team strength is a fair guide to future fixtures, and three gameweeks is the right horizon.

| Risk | Mitigation |
|---|---|
| The source rewrites past data | Hash-based loads, upserts and a freeze rule |
| The source stops or changes its layout | Schema check, a "data is stale" banner, the official API as fallback |
| "Just downloading and visualising" | The value is in the transformations and the decision rule |
| Endless tuning of the formula | Two days in Week 3, then frozen |
| Airflow takes too long to set up | Start from the bootcamp template; if it isn't running by mid Week 2, use a plain Python runner |

---

## 8. Plan

| Phase | Work | Done when |
|---|---|---|
| Week 1: Design | This plan, data exploration, feasibility tests, GitHub repo | Reviewers have the plan |
| Week 2: Ingest | Docker, ingestion, raw layer, validation and quarantine, clean layer, run log, prediction history | All gameweeks load and a rerun adds no duplicates |
| Week 3: Transform | dbt models and tests, projections, decision rule, Airflow schedule, snapshots, failure demos, CI | Tests and CI pass, failures are documented |
| Week 4: Product | Streamlit, documentation, backup demo video. No new features. | Someone else can run it from the README |
| Presentation | Rehearsal, then live verdicts for the next real gameweek | |

Open questions for the reviewers:
1. Manual squad entry in the MVP, with team-id import as an extension?
2. A 3-gameweek horizon for the projections?
3. Chip-aware verdicts and the captain pick in the MVP, with the squad builder and chip timing as extensions?

Checkpoint at the end of Week 2: if the load isn't solid by then, the captain pick, the fixture heatmap and the detailed defender profiles are dropped first. The Replacement Finder is protected, because "who can I afford, and is the swap worth it?" is the project's central question.

---

## 5-Minute Pitch

- **Problem:** every gameweek, FPL managers have to decide if a transfer is worth its cost, and the data they need is scattered.
- **Answer:** one verdict per gameweek (transfer, roll or keep) with the gain and the cost.
- **Data:** FPL-Core-Insights, checked in detail, with the official FPL API as fallback.
- **Engineering challenge:** the source rewrites past gameweeks, handled with hash-based incremental loads, upserts and a freeze rule.
- **Evidence:** in an exploratory GW7–11 test, the rank correlation among players who played was 0.35 for this model and 0.27 for FPL's forecast.

---

## Current Status: tested vs designed

Week 1 is design plus feasibility tests. The pipeline itself is not built yet; that starts in Week 2.

**Tested on real data (scripts run locally, results reproducible):**

| Test | Script | Result |
|---|---|---|
| Access to the main source | `explore_source.py` | Sparse clone of the 2026-27 season works, no credentials needed |
| Access to the official FPL API | `curl` | Same 674 players and next gameweek as the main source; squad endpoint returns 15 picks and the bank |
| Data profiling | `explore_source.py` | Grain, keys, duplicates, nulls, competition mix (results in section 2) |
| Late changes in the source | git history diff | GW11 changed in 10 commits over 3 days, including after it was marked checked |
| Projection vs FPL's forecast | `backtest_score.py` | Exploratory GW7–11 test: rank correlation 0.35 vs 0.27 among players who played (5 gameweeks only, an early signal) |
| Form window | `window_test.py` | Weighting recent gameweeks beats only the last 3 or last 6 |
| One full transfer decision | `transfer_example.py` | João Pedro out, Evanilson in, every number traceable (section 5) |
| Squad builder | `squad_builder_prototype.py` | Valid 15-player squad in 0.02 s; left £8.7m unspent, so premium players are still undervalued |
| Smaller checks | ad hoc | Injury-news patterns parse to return dates; defender profiles separate full-backs from centre-backs; `player_code` links players across seasons |

**Designed, not built yet:** Docker setup, ingestion with file hashes, raw/clean/curated layers, validation and quarantine, dbt models and tests, Airflow scheduling, the pre-deadline refresher, the Streamlit app, CI. These are Weeks 2–4, and the GitHub repository will show progress from Week 2.

---

## How to Demo / Test

The diagrams and the full reference (`capstone_week1_details.md`) are in the `docs/` folder of this repository, and the scripts are in `scripts/`. Run them from the repository root:

```bash
git clone --depth 1 --filter=blob:none --sparse https://github.com/olbauday/FPL-Core-Insights fpl-src
git -C fpl-src sparse-checkout set data/2026-2027
python scripts/explore_source.py fpl-src/data/2026-2027     # profile the data
python scripts/backtest_score.py fpl-src/data/2026-2027     # projection vs FPL's own forecast
python scripts/transfer_example.py fpl-src/data/2026-2027   # the worked transfer example (section 5)
```
