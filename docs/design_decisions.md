# Design decisions

Short answers to the questions this project gets asked, with the reason behind each choice and where it lives in the code.

## Data quality and quarantine

### What sends a row to quarantine?

Each source file type has its own rules in `ingestion/validate.py` (the `SPECS` dictionary). A row is quarantined when it breaks one of them. It is tagged with the first rule it fails, checked in this order:

1. **A number column holds something that isn't a number**, for example minutes = "abc".
2. **A rule for that file type.** Examples:
   - players: the player id is missing, or the position isn't one of the four FPL positions
   - player gameweek stats: unknown player, price outside £3.0m to £20.0m, unknown status, impossible chance of playing
   - fixtures: an unknown home or away team code
   - player match stats: unknown player or match, negative minutes
   - shots: **no player at all** (`player_id` is empty), or an xG outside 0 to 1
3. **A duplicate key**, for example the same player and gameweek twice in one file.

### What is actually in quarantine right now?

Only one rule has fired so far: **"shot without player"**, 473 rows after GW15 (11.4% of all shots). These are shots where the source gives no player id and no player name. The rest of the shot is there (minute, xG, outcome, match). It isn't a mismatch with a known player; the whole row simply has nobody attached.

### What happens to quarantined rows afterwards?

They stay in `meta.quarantine_records` in Postgres, together with the source file, the source commit and the rule they broke. They are not loaded into silver and they are not deleted.

If the source later fixes a row (adds the player), the file's content changes, its hash changes, and the next run processes the file again. The corrected row then loads normally. Nothing has to be reconciled by hand. If the source never fixes it, the row stays in quarantine as a record of what was rejected.

Corrections go the other way too, and silver has to follow them. Every silver row remembers the source file it came from (`source_file`). When a file is reloaded, the rows it loaded before that are no longer in it as valid rows are deleted, in the same transaction as the upsert:
- a shot the source withdrew: the file had 10 shots, now 9, so silver has 9 (and reloading the same file keeps 9)
- a shot that became invalid: credited to a player on Monday, player removed on Tuesday. Tuesday's version goes to quarantine and Monday's is deleted, so the player loses the credit.

Duplicates are only looked for among rows that passed every other rule. So if a file holds a valid shot and a broken copy with the same key, the valid one is kept and the copy is quarantined, whichever comes first.

Two safety rules. A revised file that lost more than half of its rows, or that became header-only after having rows, stops the run (`ShrunkFile`) instead of deleting, because a truncated download is more likely than the source withdrawing half a gameweek. The last good data stays in silver, the watermark doesn't move, and the run is red in Airflow until the source is fixed. A future gameweek file that has always been empty is simply skipped. Rows loaded before lineage existed (no source file) are removed by a full reload (`--full`). Rows of a file the source deleted are kept, flagged in `meta.missing_files`, on a normal run and on `--full` alike, until `python -m ingestion confirm-deleted --path "<path>"` is run for that file. `tests/test_corrections.py` covers each case against a real Postgres, also in CI.

### Do these rows matter for the predictions?

No. The shots table isn't used by any gold model. A player's xG comes from the FPL gameweek stats file (player_gameweek), and team strength comes from the player match stats file (player_match), which sums the xG of each team's players per match. The quarantined shots would only matter for shot-level analysis (for example shot maps), and for that a shot without a player is unusable anyway.

### Why does a run stop above 5% bad rows, and why 20% for shots?

A few bad rows is normal and shouldn't block a whole gameweek. But if many rows of one file fail, the file itself is probably broken (a format change, a half-written upload), and loading the "good" part could give wrong numbers. 5% is the limit for most files. Shots are the exception: about 11% of shots have no player in this source every week, which is normal for this data, so the limit there is 20%. A missing column always stops the run, because that means the source changed its format.

### Why quarantine instead of dropping or loading with an empty player?

Dropping would lose the evidence that something was wrong. Loading with an empty player would put rows into silver that no model can use and that break the "every shot belongs to a player" assumption. Quarantine keeps the evidence without polluting the clean layer.

## Incremental loading

### Why hashes?

The source rewrites old gameweeks: the GW11 file changed in 10 commits over 3 days. A "last gameweek processed" marker would miss those corrections, and file dates aren't reliable after a git download. A SHA-256 hash of the content changes whenever a single value changes, so comparing it with the last run shows exactly which files to process.

### Why fetch and reset instead of git pull?

The local copy of the source is only a mirror. `git fetch` + `git reset --hard` makes it identical to GitHub and can never stop on a merge conflict, which a scheduled job couldn't resolve.

### Why is the watermark saved last?

The new hashes are only saved after extract, load and dbt all succeed. If any stage fails, the next run sees the same files as changed and does the work again, so nothing is skipped.

## The transfer decision

### Where does the selling-price formula come from?

From the official FPL rules: if a player is worth more than you paid, you pay a 50% fee on the profit, rounded up to the nearest £0.1m. In other words, you keep half of the rise, rounded down. If the price fell, you get the current price.

`sell = paid + floor((now − paid) / 2)`, and the budget for a swap is `sell + bank` (`advisor/selling.py`).

Example: bought at £10.0m, now £11.0m, sells for £10.5m. Bought at £7.0m, now £7.4m, sells for £7.2m.

### How is a transfer chosen?

`advisor/decide.py`:

1. The squad must be valid: 2 GK, 5 DEF, 5 MID, 3 FWD, max 3 per club.
2. The squad's value is its best starting eleven plus 15% of the bench (bench players only score when a starter misses out), worked out for each gameweek separately, because the manager picks a new eleven every week, and then added up. A player with one great fixture counts as a starter that week.
3. For each of the 15 players, the 5 best affordable players in the same position are tried (with Bench Boost, every affordable one, because a cheap player with one big fixture can be the best move). The gain is the squad value after the swap minus before.
4. The biggest gain is used if it's at least 1.5 points with a free transfer, or at least 6 with a −4 hit (4 for the hit, plus 2 because projections are never exact). With more free transfers, the search runs again on the new squad and bank, up to the number of free transfers, which is worked out from the manager's transfer history.
5. Chips change what a squad is worth, not the search: with a Free Hit only the next gameweek counts (the team is only kept one week), and with Bench Boost the bench counts fully that week.

The thresholds are starting values, kept as constants at the top of `decide.py`, and will be checked against real points.

### What does it recommend with 5 saved transfers and a best upgrade of only +2?

Make that transfer. Five is the most you can save, so not using one this week wastes it. Any further transfer is only made if it also gains at least 1.5 points; the rest stay saved.

### How are chips handled?

The first thing the advisor does is read which chips the manager already played (from the FPL history endpoint) and work out which are still available in the current half of the season (GW1 to 19, then GW20 to 38). If the user asks to play a chip that's already used, it stops with a clear message.

Every chip still available then gets timing advice from the same projections: Bench Boost when the bench projects at least 12 points, Triple Captain when the captain projects at least 9 (about a double gameweek), Free Hit when fewer than 11 of the 15 players are expected to play, and Wildcard when it adds at least 12 points over the normal transfers. Each waits for a clearly better week inside the current half. Across chips, only one is played per gameweek (the one worth most wins), and when as many chips are left as gameweeks before the half ends, the most valuable one is played now so none is lost. Bench Boost was built first, as agreed on 2 December; the others follow the same pattern. With a Wildcard or Free Hit played, transfers have no hit cost.

### Why a formula and not machine learning?

This is a data engineering project, and the decision must be explainable to the user. Every projected point can be traced to goals, assists, clean sheets, defensive actions and bonus. Every prediction is saved with the gameweek it was made in, so an ML model could be trained and compared later on the same data.

### What makes it different from other FPL tools?

Most open-source FPL tools are stats dashboards: they show the data and leave the decision to the manager. This one answers the decision directly (transfer, roll or keep, plus captain and chip timing) and shows the reason behind it.

## Orchestration

### Why Airflow, and how is it scheduled?

The data changes a few times a week and decisions are made before each deadline, so a scheduled batch is enough. Airflow checks every hour; the pipeline itself decides whether to run (`ingestion/schedule.py`): when the source repo has a commit not processed yet, daily, and once in the 3 hours before each FPL deadline, read from the FPL API so midweek gameweeks work the same way. If the API is down, the deadlines in `silver.gameweeks` are used.

The commit check uses `git ls-remote`, which returns the latest commit id and downloads nothing, so it is cheap to do every hour. The processed commit is the one saved with the last successful run in `meta.pipeline_run_log`. A new commit that doesn't touch this season's files starts a run that finds no changed file and finishes in seconds. If GitHub can't be reached, the decision falls back to the clock.

### When is a run "successful"?

Only when its last step, saving the watermark, has succeeded. That step writes a `commit` row with status `success` to `meta.pipeline_run_log`, and the scheduler reads that row (not the dbt step's) to decide whether the data is up to date and which source commit was processed. If dbt succeeds but saving the watermark fails, the run doesn't count as done and the next check runs it again.

### Why one task per stage?

Each stage (extract, load, transform, save the watermark) is its own task, so the graph shows where a run failed and a failed stage is retried on its own (2 retries). Every stage is safe to repeat. The watermark is the last task, so a stage that fails for good leaves the file hashes unchanged and the next run redoes the work.

### Why does the pipeline run in its own Python environment inside the Airflow image?

Airflow pins many libraries. The pipeline needs pandas 3, dbt and psycopg 3. Keeping them in separate environments means neither can break the other; Airflow only calls the pipeline's commands.

## Infrastructure

### Why does it run locally?

The Week 1 plan kept everything in Docker on one machine: the data is small (tens of thousands of rows a season) and decisions are made once a gameweek. Moving raw files to object storage and Postgres to a managed database was listed as the path if the data or users grew. The mentors agreed on 10 December that running locally is fine for the capstone (no deployment needed), so the cloud move is future scope.
