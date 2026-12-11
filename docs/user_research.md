# User Research: FPL Manager Survey

Short anonymous Google Forms survey, shared with FPL managers in November 2026.
**8 responses**, 6 of them with 4+ seasons of FPL. A small sample from my own network, so the results are indicative, not representative.

## Results

| Question | Main answers |
|---|---|
| Hardest decision each gameweek | Whether to make a transfer at all (3), choosing the captain (2), who to sell (2), who to buy (1) |
| Checked before a transfer | Upcoming fixtures (6), injury news (5), price/budget (5), recent points (5), xG/xA (3), minutes (2) |
| Deciding on a −4 hit | Gut feeling (3), never take hits (2), own rule (2), calculate the expected gain (1) |
| Tools used | Only the official FPL app (5), Plan FPL, FPL Review, Fix FPL (1 each) |
| Would a transfer/roll/keep verdict help? | Yes (2), maybe (4), no (2) |
| What builds trust | Seeing where the projected points come from (7), past accuracy (2), knowing how it's calculated (2) |
| How to give the squad | FPL team ID (6), by hand (1), either (1) |

Free-text wishes: injury updates before deadlines, help with the captain, "two or three players that alternate depending on fixtures", plus two out of scope (clearer bonus rules, live ranks).

## What changes in the project

| Finding | Decision |
|---|---|
| 6 of 8 prefer entering their team ID | **Team-ID import moves into the MVP**; manual entry stays as a fallback |
| 7 of 8 trust advice when they see where the points come from | Routes to points are shown on the verdict, not hidden |
| Fixtures are the most checked factor (6 of 8) | **Fixture difficulty is built in Week 2** and is never cut |
| Recent points are checked by 5 of 8, xG by only 3 | The verdict shows recent points next to the projection, and explains xG in plain words |
| Only 1 of 8 calculates whether a hit is worth it | Confirms the gain-vs-cost rule fills a real gap |
| 5 of 8 use only the official app | Main comparison: the app shows the stats, the pipeline makes the comparison |
| Captain is the second hardest decision, and asked for in free text | The captain pick is no longer the first feature to cut |
| "Players that alternate depending on fixtures" | New extension idea: rotation pairs |

**Honest reading:** interest is cautious (2 yes, 4 maybe, 2 no). Experienced managers won't follow a verdict blindly; they want to see why. That supports the transparent design over a black-box score.

## Where each finding stands (after Week 2)

| Survey finding | Status |
|---|---|
| Enter the squad by team ID (6 of 8) | Done: `--team-id`, with manual entry as a fallback |
| See where the points come from (7 of 8) | Done: every suggested transfer has a "why" line with the player's main sources of points, and `--details` shows the full split |
| Fixtures are checked most (6 of 8) | Done: fixture difficulty is part of every projection, and the "why" line lists the next three opponents |
| Recent points (5 of 8) | Done: shown next to the projection in `--details` |
| Is a hit worth it? (only 1 of 8 calculates it) | Done: a hit is only suggested when the gain is at least 6 points, and the output shows the net gain |
| Help with the captain (2nd hardest decision) | Done: captain pick for the next gameweek |
| Injury news before deadlines | Done: availability from the news, and the output says which deadline the advice is for. Airflow refreshes the data automatically: on every new source commit, and in the 3 hours before each deadline |
| Past accuracy builds trust (2 of 8) | Done: every prediction is saved, and `gold.mart_prediction_accuracy_gw` compares it with the real points and with FPL's own forecast, per gameweek |
| Players that alternate depending on fixtures | Open: an extension idea, not planned yet |
