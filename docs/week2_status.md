# Week 2 status

*A snapshot from the end of Week 2 (early December), kept as it was. The numbers here (test counts, rows) are from that date; the README and [how_it_works.md](how_it_works.md) describe the project as it is now.*

The pipeline now runs from the source data to a transfer verdict for a real FPL team. Below is each point of the Week 2 milestone and where to find it in the repo.

| Milestone | Where |
|---|---|
| Source to output | `python -m ingestion run` loads raw, silver and gold, then `python -m advisor verdict --team-id N` gives the verdict for a squad |
| Raw data kept | `data/raw/season=2026-2027/commit=<sha>/`, files copied as they are, one folder per source commit, with a `_manifest.json` |
| Tracing the data | silver rows keep `source_commit` and `loaded_at`, quarantined rows keep the file, commit and the rule they broke, and each stage is logged in `meta.pipeline_run_log` |
| MVP transformations | form, availability, team strength, fixture difficulty, projections split by type of points, transfer candidates, fixture ticker and prediction history in dbt, plus the decision rule in `advisor/decide.py` |
| Output checked | the gold projection is recomputed separately in pandas and has to match (`tests/test_gold_reconciliation.py`). The verdict was tried on three real teams and the bank and transfer sums were checked by hand |
| Tests | 33 dbt tests and 59 pytest tests (extract, validation, reconciliation, selling price, API reader, decision rule, timing messages, chips, recommendation text) |
| Bad data and errors | a missing column stops the run, a bad row goes to `meta.quarantine_records`, more than 5% bad rows in a file stops the run (20% for shots). A wrong squad, player or team ID gives a clear message |
| Running it | Docker Compose, `.env.example` and the commands in the README. `python -m ingestion status` shows the past runs |
| Reruns | file hashes decide what gets processed, upserts don't create duplicates, each file is one transaction and the watermark only moves when every stage worked |

## Runs so far

| Run | Files | Rows | Quarantined | dbt |
|---|---|---|---|---|
| First load (GW1 to GW12) | 156 checked, 78 loaded | 42,596 | 374, shots with no player | 33 passed, 1 warning |
| Update on 1 December | 16 changed | 2,293 | 0 | 33 passed, 1 warning |
| Rerun with nothing new | none, extract skipped | 0 | 0 | 33 passed, 1 warning |

The warning is expected. The Elo columns in the source are empty this season, so team strength is calculated from xG instead.

## Problems found and fixed

A full rerun used to store the quarantined rows a second time (374 became 748). Each row now has a hash and is only stored once.

The projections included a gameweek that was already being played. Upcoming now means the deadline hasn't passed yet.

The source README gets two things wrong: fixtures link to the team code, not the team id, and positions are full words. The pipeline tests the real data rather than relying on the README.

The first version of the verdict counted all 15 players as if they all played. On one test team it suggested taking a hit to upgrade a backup keeper. The gain is now measured on the best starting eleven plus a small share of the bench, and a hit needs a 2-point margin.

The FPL API reports the chip used in the gameweek that just ended. It was first read as the chip for the next gameweek, which after a wildcard would have meant free transfers that don't exist. It is now only shown as a note.

## Left for Week 3

- Airflow, scheduled from the FPL deadlines
- recovery tests (download fails, dbt fails, rerun afterwards)
- CI running the tests on each push
- comparing saved projections with real points and with FPL's own forecast
- rows deleted at the source are still kept in silver
- the verdict only does one-for-one swaps and picks the XI on the three-week total
