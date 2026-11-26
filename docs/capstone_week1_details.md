# Capstone Project — Week 1: Technical Details (reference)

**Project:** FPL Transfer Advisor — should a manager make a transfer this gameweek?
**Author:** Houssem Manai · Garlic-Runs cohort
**Date:** 25 November 2026
**Data explored:** FPL-Core-Insights, season 2026-27, after Gameweek 11

> This is the full reference behind `capstone_week1_fpl.md` (the short version). Every FPL term is explained in the **Glossary** at the end.

---

## 1. Project Overview

**Domain:** Sports data — Fantasy Premier League (FPL), the official fantasy game of the Premier League.

**FPL in 30 seconds:** FPL is a free online game played by millions of people. Each player (called a **manager**) builds a virtual team of 15 real Premier League footballers and earns points from what those footballers do in real matches.

- **Budget:** £100m of virtual money. Each footballer has a price (e.g. a top striker £15m, a cheap defender £4m). The squad must have 2 goalkeepers, 5 defenders, 5 midfielders and 3 forwards, max 3 from the same club.
- **Points:** after every real match, footballers score points: playing time, goals, assists, clean sheets (no goals conceded), saves, bonus points, and points for defensive work. Cards and goals conceded cost points. Before each round, the manager picks 11 starters; only their points count.
- **Rounds:** the season has 38 rounds called **gameweeks**. Each has a **deadline** (about 90 minutes before the first match); after it, the team is locked.
- **Transfers:** between deadlines, a manager can swap players. One swap per gameweek is free; unused free transfers can be saved (up to 5). Each extra swap costs **−4 points**, called a **hit**. Not using your free transfer is called **rolling** it.
- **Chips:** four one-off boosts (Wildcard, Free Hit, Bench Boost, Triple Captain), two of each per season.

**For a data person:** it works like managing an investment portfolio. The squad is the portfolio, players are assets with prices that move with demand, the budget is fixed, and every trade beyond the free one has a transaction cost (−4 points). The weekly question is the same as for a portfolio: *is this trade worth its cost?*

**In one sentence:** A gameweek-aware data pipeline that turns weekly FPL data into a comparable, position-aware projection for every player, so a manager can decide before the deadline whether to make a transfer — and which one.

**Who would use it:** FPL managers who **already have a squad** and need to decide each gameweek whether to change a player. Any level, from first-season players to regular players. They have 10–20 minutes before the deadline and want a clear answer, not 80 columns for 674 players.

**Problem it solves:** the information for one transfer decision is spread over many files and gameweeks — injuries, minutes, xG, defensive actions, set pieces, fixtures, prices — and none of it is comparable across positions. And every transfer has a cost: a free transfer used, or −4 points.

**The core question:**
> *Should the manager make a transfer this gameweek — and if so, who goes out and who comes in?*

**The answer the product gives:** one verdict per gameweek, always with the numbers behind it:
- **Transfer X → Y** (+N projected points over the next 3 gameweeks), or
- **Roll your transfer** (the best gain is too small to spend it), or
- **Keep him** (the gain does not cover the −4 hit).

"Keep" and "roll" are real answers. The goal is to avoid bad transfers, not to make more of them.

**Problem scenario:** It is Thursday evening, a day before the GW12 deadline. Sam has 1 free transfer and £1.5m in the bank. One forward is injured ("Expected back in March") and one defender has played 20 minutes in the last three gameweeks. Today he would check the news, scroll through 79 forwards and still not know if a −4 hit for the defender is worth it. With this project he selects his squad and sees: *forward → replace, best option under £9.1m gains +9 points; defender → losing his place, but the best swap gains +2.1, not worth −4.* One transfer, five minutes, with a reason.

### What managers actually ask

Sources reviewed: FPL community discussions (Fantasy Football Scout "Rate My Team" threads and Pro Pundit articles, OneFPL guides, the official FPL site). The same questions keep coming back:

| Manager question | What the project shows |
|---|---|
| Is my player injured, suspended or losing his place? | Availability per upcoming fixture + minutes trend |
| Who is the best replacement for my budget? | Ranked candidates per position, filtered by price |
| Should I use my free transfer or roll it? | Gain vs a minimum threshold |
| Is it worth a −4 hit? | Gain − 4 |
| Should I act now or wait a week? | Points per gameweek, not only the total |
| Which of my problems deserves my one transfer? | Best swap for each problem, side by side |
| How hard are the next fixtures? | Fixture difficulty from team Elo |
| Where do his points come from? (goals, assists, clean sheets, defensive work) | Projected points split into routes |
| Who should I captain? When should I play my chips? | Captain pick + chip-aware verdict (§5) |

The advice that comes up most is "don't invent a transfer just because you have one" — use it for an injury, a lost place or a real fixture swing. That is exactly the decision this project supports.

### Similar tools and what is different

FPL planners already exist: Plan FPL (partnered with Fantasy Football Scout; captaincy, starting XI and transfer planner in one), OneFPL (loads squad, bank and free transfers from a team id; fixture heatmap; injury flags), FPL.team (live leagues, transfer solver, AI assistant), plus spreadsheets such as Ben Crellin's planner. Their rules (one free transfer, banked up to five, −4 per extra move) match the decision logic here, which confirms the problem is real.

| | Commercial planners | This project |
|---|---|---|
| Goal | A product for managers | The data engineering behind such a product |
| Projections | Often paid, closed data (e.g. Scout Premium) | Open, config-driven formula, split into routes to points |
| Accuracy | Rarely published | Saved before every deadline and measured against real points and FPL's forecast |
| Data handling | Hidden | Raw versions kept, late revisions handled, any gameweek rebuildable |

**Ideas adopted:** fixture heatmap (`mart_fixture_ticker`, MVP), squad rating = projected points of the best starting 11 (MVP), team-id import moved up to extension #1, "act now vs roll and act next week" planning (extension), price-rise flag from transfers in/out (extension).
**Not adopted:** live rank and live leagues, multiple saved plans, AI assistant — product features, not data engineering.

---

## 2. Data

All sources below were pulled and inspected on real data.

| Source | Role | Type | Coverage | Verified |
|---|---|---|---|---|
| **FPL-Core-Insights** 2026-27 (GitHub) | Main source: player stats per gameweek, match stats, shots, fixtures, teams, Elo | CSV, several auto-commits a day | GW1–11 played, all 38 fixtures | ✅ profiled |
| **FPL-Core-Insights** 2024-25, 2025-26 | Testing the score on full past seasons | CSV | 2 × 38 gameweeks | ✅ complete |
| **Official FPL API** | Fallback source + optional squad import | JSON, public, undocumented | Live, current season | ✅ tested: 674 players, 20 teams, next GW 12 — same as the main source; squad endpoint returns 15 picks + bank |
| **vaastav/Fantasy-Premier-League** (GitHub) | Second fallback | CSV | 2016-17 → 2026-27 | ✅ exists, but lags a few gameweeks |

**Join key across everything:** the FPL player id (`player_id` / `element`) — the same in all three sources. Teams join on `team_code`, matches on `match_id`, time on `gameweek`.

### Main source vs fallback (the 8 assessment areas)

| Area | FPL-Core-Insights (main) | Official FPL API (fallback) |
|---|---|---|
| Source & access | Public GitHub repo, no login | Public JSON, no login, undocumented |
| Structure | Flat CSVs: one row per player per gameweek, per player per match, per shot, per fixture | Nested JSON, current snapshot only |
| Data quality | Good, with known issues (below) | Official for points and minutes; no shot or match detail |
| Updates & history | Several times a day; **keeps a folder per gameweek** + 2 past seasons | Live only — **no history** of prices, form or injuries |
| Suitability | Very high | High for core fields |
| Feasibility | ✅ tested end to end | ✅ tested |
| Governance | Reuse allowed with attribution; FPL data © Premier League; no personal data | FPL terms of use; squad endpoint contains personal data |
| Reliability | One community maintainer | Official, but often slow near deadlines |

**Decision:** FPL-Core-Insights is the main source, because it already keeps the history the project needs and adds match detail. The official API is the fallback — its field names are the same, so only the ingestion step would change.

### Sources evaluated and rejected

- **Betting odds APIs** — good predictors, but paid or restricted by terms of use.
- **Opta / commercial event data** — paid; the main source already includes match stats.
- **Scraping FPL tool websites** — against their terms, and it is other people's output, not raw data.
- **Predicted line-ups** — no free structured source; FPL's own injury fields cover the essentials.

### Findings from the data

- **Grain:** `player_gameweek_stats` = one row per player per gameweek (87 columns, no duplicates). `playermatchstats` = one row per player per match. `shots` = one row per shot.
- **Volume:** 674 players, ~25,600 player-gameweek rows per season — small.
- **Keys are clean:** no duplicate `(player_id, gw)` or `(player_id, match_id)`, all player ids valid.
- **The per-gameweek table can be trusted:** minutes equal the difference of the cumulative snapshots for 100% of players.
- **Calendar is irregular:** GW12 deadline Fri 27 Nov, GW13 Tue 1 Dec, GW14 Sat 5 Dec.
- **17 players changed club** this season, so a player's team must be stored per gameweek.
- **FPL resets player ids every season:** only 1% of players kept the same `player_id` from 2025-26 to 2026-27. The stable key is `player_code` — it links 72% of this season's players (483 of 674) to last season. The other 28% are new to the league. 11 players changed position, matching FPL's official reclassifications.

### Data quality issues

| Issue | Evidence | Handling |
|---|---|---|
| **Past gameweeks change after publication** | GW11 file changed in **10 commits** between 21–24 Nov, even after it was marked "checked" | Hash-based incremental loads + upserts (§6) |
| Mixed competitions in one folder | GW5: 695 player-match rows in total, only 398 Premier League | Read from the Premier League folder; test every match id |
| Empty future files read as text | Combining shot files turned `xg` into a string | Explicit schema per table |
| Shots with no player | 351 of 3,026 (11.6%) | Quarantine for player metrics |
| `chance_of_playing` empty for 42% | FPL convention: empty = no news = fit | Rule in silver: empty + status "a" → 100% |
| Five columns always empty | e.g. `set_piece_threat` | Dropped; set-piece threat rebuilt from shots |
| Prices, injuries and form change until the deadline | Daily changes | Stored with a snapshot time |

### Data gaps and how they are filled

| Missing | Solution |
|---|---|
| **Selling price** — depends on the purchase price, which only the manager knows | Prices and price history are in the data, but not what each manager paid. A player can fall from £6.0m to £5.0m and rise to £5.4m; bought at £5.0m he sells for £5.2m. MVP: the manager confirms the selling price shown in the FPL app, only for players being considered for sale; `cost_change_start` is shown as a hint. Later: calculated from purchase prices (`entry/{id}/transfers/`) |
| **The user's squad** | First version: picked in the dashboard. Later: imported by team id (tested, works) |
| **Elo for future fixtures** | Current team Elo + home advantage |
| **Free transfers available** | User input |

**Honest conclusion on data:** the source is rich, free and keeps history — the official API does not. Its biggest weakness is that it rewrites past gameweeks. That is a real engineering problem the pipeline has to solve, not something to hide. And because the data is already rich, the project's value is in the **transformation layer**, not in downloading it.

---

## 3. Pipeline Design

![Architecture](architecture.png)

*Text version of the same flow:*

Three layers — raw (bronze), clean (silver) and curated (gold) — linked by `player_code` / `player_id` and `gameweek`.

**Why this structure (and not something simpler):** the source rewrites past gameweeks, so every raw version has to be kept unchanged — to reprocess when the logic changes and to see what the data said before a deadline. Cleaning (cup matches out, types, injury rules, upserts, quarantine) and business logic (projections, verdict) then live in separate layers, so each step can be tested on its own. This also matches dbt's own convention (staging → marts).

| Option | Trade-off |
|---|---|
| Load straight into final tables | Simplest, but a rewritten gameweek overwrites the old version — no reprocessing, no audit. Wrong for this source. |
| Raw + final (2 layers) | Workable, but cleaning and business logic get mixed in one step — harder to test and debug. |
| **Raw + clean + curated (chosen)** | One extra step, but each layer has one job, and raw data can always be replayed. |

```
GitHub (FPL-Core-Insights) ─┐ 1. new commit?      bronze  raw CSVs, never changed, one folder per commit
(fallback: official FPL API)┘ 2. changed files ─►         + manifest (url, hash, row count)
                                                     │ 3. validate: schema, types, keys, rules
                                         ┌───────────┴────────────┐
                                         ▼ valid                  ▼ invalid
                                silver  clean, typed,          quarantine
                                Premier League only,           (row, rule, run id)
                                upsert on natural keys
                                         │ 4. dbt models + tests
                                         ▼
                                gold    facts, dims, marts ────► Streamlit dashboard
                                        projections for every       + the user's squad
                                        player, prediction history  = verdict
Orchestration: Airflow (Docker Compose) · Metadata: pipeline_state (watermark), pipeline_run_log
```

- **Bronze:** exact raw files, never changed. Only files whose hash changed are stored.
- **Silver:** one clean row per natural key — Premier League only, empty columns dropped, injury rules applied, team per gameweek.
- **Gold:** star schema plus marts for form, fixture difficulty, transfer candidates and prediction history.

### Pipeline vs dashboard

```
PIPELINE (runs on its own, every 6 h)          DASHBOARD (when a user opens it)
─────────────────────────────────────          ─────────────────────────────────
Scores ALL 674 players:                         User gives:
 - projected points (next 1 and 3 GWs)           - their 15 players
 - availability, minutes trend                   - bank (£m)
 - fixture difficulty, value per £m              - free transfers available
                 │                                         │
                 └──────────► gold tables ◄────────────────┘
                                   │
                    Verdict for THIS squad:
                    "transfer X → Y", "roll", or "keep"
```

The pipeline does **not** need the user's squad. It scores all 674 players once, and every user reads the same gold tables. The dashboard combines those scores with one user's squad, bank and free transfers when they open it. That keeps the pipeline the same for everyone, and the squad is never stored — so no personal data in the database. The same goes for formation: it only changes what the dashboard shows.

### One gameweek, step by step

```
 Deadline (e.g. Fri 18:30 UTC)   Matches (Fri–Mon)      Points final            Next deadline
 ──────┬──────────────────────────────┬──────────────────────┬────────────────────────┬──────
       │ teams locked                 │ stats update live,   │ 09:00 UK the day       │
       │                              │ source rewrites the  │ after the last match   │
       │                              │ gameweek many times  │                        │
       ▼                              ▼                      ▼                        ▼
 pipeline: last fresh run ~3 h   incremental loads pick   gameweek frozen once     managers decide
 before → verdicts published     up every change          files stop changing      transfers here ◄── the product's moment
```

The gap between two deadlines can be 3 days (midweek round) or 2 weeks (international break), so the schedule must come from the data, not from a weekly cron.

### Scheduling by gameweek, not calendar week

- Deadlines are official FPL data (`events[].deadline_time` in the API, copied into `gameweek_summaries.csv`), 90 minutes before the first kickoff (GW12: deadline 18:30 UTC, first match 20:00). They are re-read on every run, so a postponed match moves the schedule.
- **Fresh injury news:** FPL's injury fields cover injuries from any competition, including Europe, but injury news can change while GitHub does not. So the official API refresh (`bootstrap-static`, tested) has its **own trigger**, independent of GitHub changes: it reads `status`, `news`, `chance_of_playing` and price, targeting about 3 hours before each deadline, and records a success timestamp that the dashboard shows.

- `gameweek_summaries.csv` has the official deadline of all 38 gameweeks.
- Airflow checks GitHub every 6 hours and only reloads when the source has a new commit (the injury refresh above runs regardless).
- Target: a fresh injury refresh about 3 hours before each deadline, so the verdict uses the latest news.
- Midweek and rescheduled rounds are handled automatically, because the schedule comes from the data.

---

## 4. Technology Choices

| Tech | Why |
|---|---|
| Python + pandas + pandera | Ingestion, hashing, row validation, quarantine |
| **PostgreSQL** | The warehouse — small data, upserts and transactions, and a well-known, easy-to-defend choice |
| **dbt** | Silver and gold models, tests, documentation, lineage |
| **Airflow** | Scheduling, retries, run history, deadline-aware runs |
| Docker Compose | One-command setup |
| Streamlit | Simple Python dashboard — not the focus |
| Git + GitHub Actions | Version control and CI (lint, tests, dbt build on every push) |

**Deliberately NOT used:** Spark (the data is tiny), Kafka/streaming (decisions are made once per gameweek), paid cloud warehouses (Postgres is enough), machine learning (a transparent formula is easier to explain and test).

**If the data or users grew:** bronze moves to S3 as Parquet, the warehouse to a managed Postgres or Redshift, and the dashboard reads only gold tables. The layered design stays the same.

---

## 5. Data Model and Transformations

### Target model

| Table | Grain | Purpose |
|---|---|---|
| `dim_player` / `dim_team` / `dim_gameweek` | one row per player / team / gameweek | Names, positions, Elo, deadlines. `dim_player` is keyed on the stable `player_code`; the season's `player_id` is an attribute |
| `fct_player_gameweek` | player × gameweek | Points, minutes, starts, xG, xA, defensive actions, price, availability, team |
| `fct_player_match` | player × match | Set-piece xG, crosses, clearances |
| `fct_fixture` | fixture | Teams, result, kickoff |
| `mart_player_form` | player × gameweek | Recency-weighted per-90 rates, minutes trend |
| `mart_fixture_difficulty` | team × upcoming gameweek | Attack and defence multipliers from Elo |
| `mart_transfer_candidates` | player × upcoming gameweek | Projected points per gameweek and over 3, value per £m, rank in position |
| `fct_prediction_history` | player × gameweek × snapshot | Projections saved before each deadline, never overwritten |
| `snap_player_status` | player × version | Price and injury status history with valid-from / valid-to (dbt snapshot) |

### Columns: keep, drop, add

The dashboard decides the columns, as the reviewers suggested: only columns that answer one of the manager questions in §1.

- **Keep:** identity (`player_id`, `player_code`, `web_name`, `position`, team per gameweek); performance per gameweek (`minutes`, `starts`, `total_points`, goals, assists, clean sheets, goals conceded, saves, bonus, yellow and red cards); underlying stats (`expected_goals`, `expected_assists`, `expected_goals_conceded`); defensive actions (`defensive_contribution`, tackles, clearances/blocks/interceptions, recoveries); availability (`status`, `news`, `chance_of_playing_next_round`); price (`now_cost`); set-piece duty (penalties, corners, free kicks order); from match and shot data: crosses, clearances, shot `situation` and `xg`.
- **Drop:** the five always-empty columns, the ~20 FPL rank columns (`*_rank`, `*_rank_type`, which can be recomputed), match-detail columns no question needs (momentum, top speed, distance covered), and cup/European rows. FPL's own forecast `ep_next` is kept only as a benchmark, not shown to users.
- **Add (this is the transformation work):** `availability` per upcoming fixture, `expected_return_date`, `minutes_trend`, `club_fixtures` per period, `defender_role`, recency-weighted per-90 rates, `dc_hit_rate`, `setpiece_xg`, fixture difficulty, `projected_points` per gameweek and over 3, `value_per_m`, `rank_in_position`, and in the dashboard `selling_price`, `gain` and the `verdict`.

### Key transformations (where the pipeline adds value)

1. **Clean and conform** — Premier League only, explicit types, team per gameweek.
2. **Availability per upcoming fixture** — FPL's `chance_of_playing` only covers the next round. The `news` text has fixed patterns ("Expected back 20 Dec", "Suspended until 2 Dec", "Unknown return date", "Has joined … on loan"), so it is turned into a return date. A player injured until March gets zero for all three upcoming gameweeks, not just the next one.
3. **Minutes trend and rotation risk** — starts and minutes in the last three completed gameweeks vs the three before, next to how many matches the club played in each period. A blank gameweek is not a benching. European matches are in the source (`By Tournament/Champions League` etc., 430 player-match rows so far, 100% linked to FPL player ids, filed under the gameweek they happened in), so a player with 90 European minutes two days before a gameweek gets a rotation-risk flag. Not a points input: European games earn no FPL points.
4. **Form with recency weighting** — all previous gameweeks are used, but older ones count less (each counts half as much every 3 gameweeks back). The alternatives were tested (see Current Status): this beat "last 3", "last 6" and "all, equal weight".
5. **Position-specific metrics** — clean-sheet chance for GK/DEF; defensive-contribution hit rate (10+ actions for DEF, 12+ for MID/FWD); set-piece xG from shot data; penalty duty. FPL only says "Defender", so a **defender role** is derived from crosses vs clearances per 90 — attacking full-backs vs centre-backs.
6. **Fixture difficulty** — opponent Elo vs own Elo, with home advantage.
7. **Routes to points** — the reviewer's point (illustrated with Van Dijk at corners): context matters. A defender can score from set pieces *and* defensive work, and some managers prefer attacking full-backs. So every projection is split into its routes — appearance, goals, assists, clean sheet, defensive contribution, saves, bonus — and each defender gets a **profile**. The data shows how different the top defenders really are (GW1–11):

   | Defender | Points | Profile |
   |---|---|---|
   | De Cuyper | 76 | Attacking full-back — 1.91 xA, 2 goals, no defensive-contribution points |
   | Van Hecke | 63 | Set-piece threat — 1.61 set-piece xG, 2 goals, plus defensive contributions |
   | Muharemović | 58 | Defensive work — 14 points from defensive contributions, 0 goals |

   Two defenders with the same projection can be very different picks; the routes show the manager *why*.
8. **Projected points** — position-specific, built from FPL's own scoring rules (goals, assists, clean sheets, defensive contributions, saves, bonus, minus cards and goals conceded), multiplied by expected minutes, availability and fixture difficulty. Calculated **per gameweek** for the next 3, plus the total. All scoring values live in a config file, not in code.

### The decision rule

The decision rule runs in the dashboard, not in the pipeline (dbt only produces projections for every player). For every player the manager might sell, the best eligible replacement is found: same position, price ≤ selling price + bank, club limit respected.

- **Budget:** selling price of the outgoing player + bank. After the season starts the total budget is the squad's current value + bank, not £100m (prices move weekly). Example: De Cuyper £4.5m → £5.5m this season; bought at the start, he sells for £5.0m.

- **Gain** = replacement's projected points − the baseline, over the next 3 gameweeks, shown **per gameweek** so the manager sees *when* the advantage happens.
- **Honest baseline:** if the player is injured, comparing with his 0 makes any transfer look good. So the gain is labelled "vs empty slot", and for goalkeepers the reserve's projection is shown next to it. Full bench cover is the first extension.
- **Free transfer available:** transfer only if the gain is at least **1.5 points** (config). A banked transfer has value too, so tiny gains → **roll**.
- **No free transfer:** only if gain − 4 > 0, otherwise **keep**.
- **Several problems, one transfer:** the best swap for each problem is shown side by side, ranked by gain.
- **Several free transfers (2–5):** greedy, one swap at a time in the dashboard: make the best swap, update bank and club counts (selling a £9m player for a £7m one leaves £2m more for the next swap), search again. Stop when the next swap gains less than 1.5 points; beyond the free transfers, a swap needs a gain above 4. The dashboard shows the marginal value of each extra transfer ("use 1: +9.4, use 2: +3.1 more, use 3: +0.8 more → save it"), so the manager sees when to stop.
- **Transfer cap:** at most 5 free transfers can be saved. With 5 already, an unused transfer is lost, so the threshold drops to 0 ("use it or lose it").
- **Limitation and extension:** greedy can miss combinations (a downgrade that funds a big upgrade elsewhere). The extension solves it with the squad-builder optimiser: current squad + "at most k changes" + −4 per change beyond the free ones. One optimiser then covers every case: normal weeks (k changes), Wildcard and Free Hit (unlimited, no cost), and new players (empty squad, £100m).

### Chips (Wildcard, Free Hit, Bench Boost, Triple Captain)

In 2026-27 every manager has two sets of chips — one for each half of the season, and the first set must be used before the GW19 deadline (2 Jan 2027). The verdict has to know about them, otherwise it gives wrong advice (for example warning about a −4 hit in a Wildcard week). Chips only change the **dashboard**; the pipeline already provides the per-gameweek projections they need.

| Chip | What it does | MVP | Extension |
|---|---|---|---|
| **Wildcard** | Unlimited permanent transfers | Verdict says "no hit cost this week — rebuild instead" | Squad builder, next 3–5 GWs |
| **Free Hit** | Unlimited transfers for one gameweek | Same — hits don't apply | Squad builder, next GW only |
| **Bench Boost** | Bench points count | Shows the bench's projected points this gameweek | Best gameweek to play it |
| **Triple Captain** | Captain scores ×3 | **Captain pick** = highest projection in the squad (also useful every week, since the captain scores ×2) | Best gameweek to play it |

MVP input: "chips still available" + "chip this gameweek". The dashboard also reminds the manager how many first-half chips are left before they expire at GW19.

**Worked example with real data** (`transfer_example.py`, data after GW11, decision for GW12): João Pedro (injured, "Unknown return date", projection 0.0 for GW12–14) out; selling price £7.5m (assumed bought at the season-start price) + bank £1.5m (assumed) = £9.0m; best affordable forward Evanilson £6.6m, 6.17 per match (per 90: appearance 2.00 + goals 2.98 + assists 0.23 + bonus 1.38 − cards 0.02 = 6.56, × 85/90 expected minutes) × 3 = 18.5 over three gameweeks (18.51, rounded); gain +18.5 vs an empty slot; free transfer → transfer; with a −4 hit, net +14.5 → still transfer.

Example of a "keep" verdict: *the replacement projects +2.1 points over three gameweeks, but with no free transfer it costs 4. Net −1.9 → keep the player.*

---

## 6. Reliability

**Recognising bad data:**
- Schema check on every file — a missing column **stops the run** before silver.
- Row checks: price 3.5–16.0, status in the known set, `chance_of_playing` in {0, 25, 50, 75, 100, empty}, minutes ≥ 0, keys not empty.
- Key and relationship tests in dbt: unique `(player_id, gw)`, every match a Premier League fixture.

**When a record fails:** the row goes to `quarantine_records` (file, commit, run id, failed rule, original row) and the run continues. If more than 5% of a file fails, the run stops — that means something systematic is wrong. Gold always stays at the last good state, and the dashboard shows a "data is stale" banner.

**No duplicates:** bronze is keyed by commit + file. Silver uses upserts on natural keys (`ON CONFLICT (player_id, gw) DO UPDATE`), so running the same input twice gives the same result.

**New and changed records:** a "highest gameweek processed" watermark is not enough, because old gameweeks change. `pipeline_state` stores a hash per source file. Each run compares the latest commit, downloads files for gameweeks that are not frozen yet, and processes only files whose hash changed. A gameweek is **frozen** once FPL has finalised it (09:00 UK the day after its last match) and its files have not changed for 48 hours. If a later commit still touches a frozen file, the gameweek is reopened and the affected totals are rebuilt.

**Logging:** one row per stage per run in `pipeline_run_log` — run id, stage, commit, files checked/changed, rows read/valid/quarantined/written, start, end, status, error. No secrets in logs. To investigate a failed run: Airflow task log → `pipeline_run_log` → quarantine for that run id.

**If a run stops halfway:** bronze files are written to a temp name and renamed when complete; each gameweek's silver load is one transaction; the watermark only moves after the whole run succeeds. The next run simply redoes the unfinished work, and the upserts make that safe. Network errors get 3 retries with backoff.

**Change history (SCD Type 2):** prices and injury status change almost daily. A dbt snapshot keeps every version with valid-from/valid-to dates, so the pipeline can answer "when did this player get injured?" or "what was his price at the GW12 deadline?". This also makes the prediction history correct: each saved projection uses only data known before that deadline.

**Freshness check:** gold must be less than 6 hours old before a deadline. dbt's source freshness test checks it, and the Pipeline health page shows a warning when it fails.

**Rebuild any gameweek from raw:** one command replays a gameweek from the raw layer (e.g. after fixing a bug in a transformation). This is why raw data is kept unchanged.

**Failure demos (Week 3):** a renamed source column (run stops, gold unchanged), injected bad rows (quarantined, run succeeds), and a run killed mid-load (rerun recovers, no duplicates).

---

## 7. Governance and Security

- **Ownership:** FPL data © Premier League, published by the FPL-Core-Insights maintainer, who allows reuse with attribution. The project is educational and non-commercial; attribution goes in the README and dashboard.
- **Personal data:** player data is public sports data. The user's squad lives only in the dashboard session and is never stored. Team ids, ranks and manager names are personal data — if team-id import is added, nothing is stored and no real team id appears in code, logs or docs.
- **Credentials:** database password and optional GitHub token in `.env` (git-ignored) with a committed `.env.example`; GitHub Actions secrets for CI.
- **Access and retention:** the dashboard uses a read-only role on gold tables. Bronze is kept for the season (it allows reprocessing), quarantine for 30 days after review.

---

## 8. Scope

**MVP (must work):**
Premier League 2026-27 → bronze → validation + quarantine → silver → gold → Streamlit with two pages:

1. **My squad** — select 15 players, enter bank, free transfers and chips → minutes trend, availability, points per gameweek, the best swap for each problem side by side, a captain pick, and one verdict: transfer / roll / keep.
2. **Replacement finder** — position, max price, defender profile → ranked candidates with their routes to points. Works without a squad, so a new player can use it too.
3. **Pipeline health** (for the developer and reviewers) — last run, status, rows loaded and quarantined, data freshness, last successful injury refresh, read from `pipeline_run_log`. Streamlit stays the manager's tool; Grafana could be added later as a separate pipeline view.

**Why Streamlit and not Grafana or Metabase:** the user has to *enter* a squad, bank and free transfers, and the app has to *run* the decision rule. BI and monitoring tools are built for charts on existing tables, not for input plus logic. Grafana would suit pipeline monitoring, but a Streamlit page covers that for now.

```
┌─ MY SQUAD ─────────────────────────────────────────────────────────────────────┐
│ Data as of 24 Nov 19:00 UTC · Next deadline GW12, Fri 27 Nov 18:30 UTC          │
│ Bank £1.5m · Free transfers 1 · Chips left: WC FH BB TC (expire GW19)            │
│ Player    Pos  Status       Minutes (last 3 vs prev 3)  GW12  GW13  GW14  Total  │
│ Player A  FWD  Out ~March   —                            0.0   0.0   0.0   0.0   │
│ Player B  DEF  Fit          20' vs 270' (club 3 vs 3)    1.1   1.3   1.0   3.4   │
│ Best swaps:  A → X  +9.4 (vs empty slot)    B → Y  +2.1                          │
│ ► Verdict: use your free transfer on A → X. B is not worth a −4 hit.             │
│ ► Captain: Player C (5.8 projected)                                              │
└──────────────────────────────────────────────────────────────────────────────────┘
```
*(placeholders, not real output)*

**Extensions, in order — only if the MVP is done:**
1. **Squad builder** — the best 15 from scratch. One optimiser serves three groups: new players (£100m, next 3–5 gameweeks), every manager's Wildcard (same, own budget) and Free Hit (next gameweek only). A prototype already picks a valid squad in 0.02 seconds. About 1–1.5 days; only if Week 3 is finished on time.
2. Import the squad by FPL team id (tested; about half a day).
3. Bench cover for goalkeepers.
4. Chip timing: the best gameweek for Bench Boost and Triple Captain (matters most in double gameweeks).
5. Full-season backtest on 2025-26.

**Future improvement — season start:** in pre-season and the first gameweeks there is little current data. The plan: projections from last season linked by `player_code`, scored with the player's *new* position rules, blended with this season's data as it arrives (own data dominates from about GW6). New players fall back to price and FPL's own forecast. To test: predict GW1–6 of 2025-26 using 2024-25. Not needed for this capstone (it is mid-season), but the design is ready for it: the season is a parameter and the player key is stable.

**Out of scope:** price-change prediction, live points during matches, cloud deployment, storing users or squads, cup and European games as scoring inputs.

---

## 9. Key Decisions and Assumptions

| Decision | Chosen | Rejected because |
|---|---|---|
| Main source | FPL-Core-Insights | Official API keeps no history |
| Warehouse | PostgreSQL | Cloud warehouses: cost, no benefit at this size |
| Processing | Batch, gameweek-aware | Streaming: decisions are made once per gameweek |
| Incremental | File hash + upsert | "Max gameweek" watermark misses late changes |
| Bad rows | Quarantine and continue | Failing the whole run for one bad row |
| Score | Transparent formula in dbt | ML: hard to explain and test in four weeks |
| Squad input | Manual in the dashboard | Team-id import first: personal data, extra dependency |
| Player key | Stable `player_code`; season is a parameter | `player_id`: FPL resets it every season (99% change) |
| Dashboard | Streamlit | Grafana / Metabase: no user input or custom logic |

**Assumptions:**
1. The source keeps its folder layout and column names this season (the schema check will catch it if not).
2. The scoring config matches the 2026-27 FPL rules (checked: defensive contributions and chips unchanged; goalkeeper goal value still to confirm — low impact).
3. Current team Elo is a good enough guide to future fixtures.
4. Three gameweeks is the right horizon for a transfer decision.
5. Injury news keeps its standard wording.
6. Mid-season use: projections need a few gameweeks of current data; season start is a future improvement.

---

## 10. Risks

| Risk | Mitigation |
|---|---|
| **Source rewrites past gameweeks** (proven: 10 changes to GW11) | Hash-based incremental loads, upserts, freeze rule |
| **Source stops updating or changes layout** (one maintainer) | Schema check fails fast; stale banner; official API as fallback |
| **"You're just downloading and visualising"** | The value is in the gold layer: availability, minutes trend, projections, the decision rule |
| **Injured-player gains look too good** | "Vs empty slot" label; reserve shown; bench cover as first extension |
| **Score tuning becomes a rabbit hole** | Two days in Week 3, then frozen — data engineering is graded, not prediction |
| **Airflow in Docker takes too long** | Use the bootcamp template; if not running mid-Week 2, a Python runner with the same steps |
| **Scope creep** | No new features in Week 4 |

---

## 11. Plan

| Phase | Work | Done when |
|---|---|---|
| **Week 1 — Design** | This plan, data exploration, feasibility tests, GitHub repo with scripts and README | Reviewers have the plan |
| **Week 2 — Ingest** | Docker (Postgres + Airflow); ingestion → bronze with hashes; watermark and run log; validation + quarantine; silver upserts; start the prediction history | One command loads all gameweeks, a rerun adds no duplicates, new gameweeks arrive incrementally |
| **Week 3 — Transform** | dbt gold + tests; projections with routes to points, fixture difficulty, news parsing, minutes trend; captain pick and chip-aware verdict; pre-deadline run in Airflow; dbt snapshot, freshness check, rebuild command; 3 failure demos; pytest + GitHub Actions CI | `dbt test` and CI pass; failures documented |
| **Week 4 — Product** | Streamlit (3 pages); README, catalog, architecture; backup demo video. **No new features in this phase.** | Someone else can run it from the README |
| **Presentation** | Rehearsal, then live verdicts for the next real gameweek | — |

**Checkpoint at the end of Week 2:** if all gameweeks don't load into silver without duplicates by then, cut first: captain pick, fixture heatmap, detailed defender profiles. The Replacement Finder is protected — "who can I afford, and is the swap worth it?" is the central question.

**To confirm with reviewers:** manual squad input for the MVP, a 3-gameweek horizon, a chip-aware verdict and captain pick in the MVP, and the squad builder + chip timing as extensions.

---

## 5-Minute Pitch

- **Problem:** every gameweek, FPL managers must decide whether to make a transfer, but the information is scattered, not comparable across positions, and every transfer costs something.
- **Question:** should the manager make a transfer this gameweek — and if so, who out and who in?
- **Answer:** one verdict per gameweek — transfer X → Y, roll, or keep — with the projected gain and the cost.
- **Data:** FPL-Core-Insights (verified, updated several times a day, keeps every gameweek), with the official FPL API as fallback.
- **Engineering challenge:** the source rewrites past gameweeks — handled with hash-based incremental loads, upserts and a freeze rule.
- **Evidence:** in an exploratory GW7–11 test, the rank correlation among players who played was 0.35 for this model and 0.27 for FPL's forecast.
- **Next week:** ingestion, validation and silver running in Docker.

---

## Current Status (what already works)

- ✅ Main source accessed and profiled on real data: grain, keys, duplicates, nulls, competition mix (`explore_source.py`).
- ✅ Late changes **measured**: GW11 changed in 10 commits; the versions were diffed to see which columns change.
- ✅ Official FPL API tested: same player count and next gameweek as the main source; squad endpoint returns 15 picks and the bank.
- ✅ Set-piece threat tested: defenders ranked by set-piece xG (Van Hecke 1.61, Vušković 1.26, Bogle 1.08 …).
- ✅ Defender role tested: Robertson and De Cuyper come out as full-backs, Botman and Pinnock as centre-backs.
- ✅ Injury news patterns checked — return dates can be parsed.
- ✅ Cross-season link tested: `player_code` connects 72% of players to last season; `player_id` does not.
- ✅ First projection backtested on GW7–11 (`backtest_score.py`), using only earlier gameweeks each time:

| Predictor | Rank correlation, all players | Only players who played | Avg points of top 20 picks |
|---|---|---|---|
| Project's projection (first version, no fixtures yet) | **0.740** | **0.350** | **4.76** |
| FPL's own forecast (`ep_next`) | 0.708 | 0.265 | 4.08 |
| FPL `form` | 0.677 | 0.264 | 4.13 |

  Most of the 0.74 comes from separating players who play from those who don't; the honest number is the 0.35 among players who played. FPL points are noisy and five gameweeks is a small sample, so this is an early signal, not a conclusion.

- ✅ Form window tested (`window_test.py`, players who played): last 3 = 0.343, last 6 = 0.350, all equal = 0.338, **all with recency weighting = 0.362** → chosen. Small differences on 5 gameweeks, so it will be re-tested on the full 2025-26 season.
- ✅ Squad builder prototype works (`squad_builder_prototype.py`) — useful later for new players, Wildcard and Free Hit.
- ⏳ GitHub repository — created before this plan is sent.

**Early observation:** the squad builder left £8.7m unspent and picked no premium players. That shows the first projection still undervalues expensive players — fixture difficulty and recency weighting are the Week 3 fixes.

---

## Review Feedback (meeting 24 Nov) — where each point is answered

| Reviewer point | Answered in |
|---|---|
| Describe the actual data pipeline | §3, §6 |
| Run by gameweek, not calendar week; use the orchestrator | §3 scheduling |
| The CSV is already rich — what do you add? Remove or add columns? | §5 "Columns: keep, drop, add" and transformations |
| Formation changes the dashboard, not the pipeline | §3 pipeline vs dashboard |
| Context matters: e.g. Van Dijk at corners, full-backs vs centre-backs | §5 routes to points + defender profiles (real examples) |
| Chips (Wildcard, Free Hit, Bench Boost, Triple Captain) | §5 chips |
| Own formula to value players at the same position | §5 projected points, value per £m |
| Recent form (last 5–6 gameweeks) | §5 recency weighting, tested |
| Long injuries (out until March) | §5 availability per fixture |
| One free transfer, banking, −4 hits | §5 decision rule |
| Who exactly is the user? | §1 |
| How do you know their squad? | §3, §8 — picked in the dashboard; team-id import tested |
| Can you answer their questions with this data? | §2 data gaps |
| Research forums for real questions | §1 what managers actually ask |
| What will the dashboard show and why? | §8 sketch |
| Architecture, tools, user and problem scenario | §1, §3, §4 |

---

## How to Demo / Test

```bash
# get only the 2026-27 season
git clone --depth 1 --filter=blob:none --sparse https://github.com/olbauday/FPL-Core-Insights fpl-src
git -C fpl-src sparse-checkout set data/2026-2027

# profile the data: grain, keys, nulls, competition mix, set-piece xG
python scripts/explore_source.py fpl-src/data/2026-2027

# backtest the first projection against FPL's own forecast (GW7-11)
python scripts/backtest_score.py fpl-src/data/2026-2027

# compare form windows (last 3 / last 6 / all / weighted)
python scripts/window_test.py fpl-src/data/2026-2027

# squad builder prototype (needs: pip install pulp highspy)
python scripts/squad_builder_prototype.py fpl-src/data/2026-2027

# official FPL API cross-check — expected on 25 Nov: players: 674 | teams: 20 | next GW: [12]
curl -s https://fantasy.premierleague.com/api/bootstrap-static/ | python -c "import json,sys; d=json.load(sys.stdin); print('players:', len(d['elements']), '| teams:', len(d['teams']), '| next GW:', [e['id'] for e in d['events'] if e['is_next']])"
```

---

## Appendix: Data Catalog (MVP fields)

| Table | Fields | Notes |
|---|---|---|
| players | `player_id`, `web_name`, `position`, `team_code` | `player_id` is the key everywhere |
| player_gameweek_stats | `id`, `gw` | Key (player, gameweek) |
| | `minutes`, `starts`, `total_points`, `goals_scored`, `assists`, `clean_sheets`, `goals_conceded`, `bonus`, `saves`, `yellow_cards`, `red_cards` | Values for that gameweek only |
| | `expected_goals`, `expected_assists`, `expected_goals_conceded` | Underlying performance |
| | `defensive_contribution`, `tackles`, `clearances_blocks_interceptions`, `recoveries` | 2 points at 10 actions (DEF) / 12 (MID, FWD) |
| | `now_cost` | Current price in £m — not the selling price |
| | `cost_change_start`, `cost_change_event` | Price change since the season start / this gameweek, in tenths (10 = +£1.0m) |
| | `transfers_in_event`, `transfers_out_event`, `selected_by_percent` | Demand that drives price changes; ownership share |
| | `status`, `news`, `chance_of_playing_next_round` | Empty chance = no news = fit |
| | `penalties_order`, `corners_and_indirect_freekicks_order` | Set-piece duty; empty = none |
| playermatchstats | `player_id`, `match_id`, `minutes_played`, `xg`, `xa`, `accurate_crosses`, `clearances` | Key (player, match); Premier League folder only |
| shots | `match_id`, `shot_index`, `player_id`, `situation`, `xg` | `player_id` can be empty |
| fixtures | `match_id`, `gameweek`, `home_team`, `away_team`, `kickoff_time`, `finished` | Elo empty for future games |
| teams | `code`, `name`, `elo`, `strength_*` | Elo drives fixture difficulty; FPL's own home/away strength ratings kept as a cross-check |
| gameweek_summaries | `id`, `deadline_time`, `finished`, `is_next` | Drives the schedule |
| team_history | `player_id`, `gw`, `team_code` | Club per player per gameweek |

**Research sources:** official FPL 2026-27 rule pages (premierleague.com), Fantasy Football Scout, OneFPL, Fantasy Football Hub.

---

## Glossary

**FPL game terms**

| Term | Meaning |
|---|---|
| Manager | A person playing FPL (the user of this project) |
| Squad | The manager's 15 players; 11 start, 4 are on the bench |
| Gameweek (GW) | One round of Premier League matches; 38 per season, not always one per calendar week |
| Deadline | The time teams lock before a gameweek (about 90 min before the first match) |
| Transfer | Swapping one player in the squad for another |
| Free transfer | One swap per gameweek costs nothing; unused ones can be saved, up to 5 |
| Hit | Every transfer beyond the free ones costs −4 points |
| Roll | Not using your free transfer, to save it for later |
| Selling price | What you get when you sell a player: you only keep half of any price rise |
| Bank | Unspent budget |
| Captain | One starter whose points count double |
| Bench | The 4 non-starters; they only score if a starter doesn't play (or with Bench Boost) |
| Wildcard | Chip: unlimited free transfers for one gameweek, changes are permanent |
| Free Hit | Chip: unlimited free transfers for one gameweek, squad returns to normal after |
| Bench Boost | Chip: the bench's points also count for one gameweek |
| Triple Captain | Chip: the captain's points count ×3 instead of ×2 |
| Blank / double gameweek | A club has no match / two matches in one gameweek (when fixtures are moved) |
| Bonus points | 1–3 extra points for the best performers in each match |
| Defensive contribution (DefCon) | 2 points when a defender makes 10+ clearances, blocks, interceptions and tackles in a match (12+ including recoveries for midfielders and forwards) |
| Clean sheet | The team concedes no goals (4 points for goalkeepers and defenders, 1 for midfielders) |
| Set pieces | Corners, free kicks and penalties |

**Football statistics**

| Term | Meaning |
|---|---|
| xG (expected goals) | How likely a shot is to be a goal, from 0 to 1, based on its position and type; summed over shots. Shows how dangerous a player is, independent of luck |
| xA (expected assists) | The xG of shots created from a player's passes |
| xGC (expected goals conceded) | The xG of shots a team allows; used to estimate clean-sheet chances |
| Per 90 | A statistic per 90 minutes played, so players with different playing time can be compared |
| Elo rating | A team strength score that goes up after wins and down after losses; used here for fixture difficulty |
| Full-back / centre-back | Defenders on the side (often attack and cross) / in the middle (mostly defend) |

