"""
Week 1 feasibility test: explore the FPL-Core-Insights source.

Usage:
    git clone --depth 1 --filter=blob:none --sparse https://github.com/olbauday/FPL-Core-Insights fpl-src
    git -C fpl-src sparse-checkout set data/2026-2027
    python explore_source.py fpl-src/data/2026-2027

Prints: gameweek status, row counts per gameweek, key/duplicate checks,
null rates, competition mix, and set-piece xG for defenders.
"""
import glob
import os
import sys

import pandas as pd

BASE = sys.argv[1]
BY_GW = f"{BASE}/By Gameweek"
PL = f"{BASE}/By Tournament/Premier League"


def section(title):
    print(f"\n=== {title} ===")


# 1. Gameweek calendar and status
section("Gameweek status")
gws = pd.read_csv(f"{BASE}/gameweek_summaries.csv").sort_values("id")
print(gws[["id", "deadline_time", "finished", "data_checked", "is_current", "is_next"]]
      .to_string(index=False))
current_gw = int(gws.loc[gws.is_current, "id"].iloc[0])

# 2. Row counts per gameweek (all competitions vs Premier League only)
section("Rows per gameweek (By Gameweek = all comps | By Tournament/Premier League)")
for gw in range(1, current_gw + 2):
    pgs = len(pd.read_csv(f"{BY_GW}/GW{gw}/player_gameweek_stats.csv"))
    pms_all = len(pd.read_csv(f"{BY_GW}/GW{gw}/playermatchstats.csv"))
    pms_pl = len(pd.read_csv(f"{PL}/GW{gw}/playermatchstats.csv"))
    fx_pl = len(pd.read_csv(f"{PL}/GW{gw}/fixtures.csv"))
    print(f"GW{gw:>2}: player_gw_stats={pgs:>4}  player_match all={pms_all:>4} PL={pms_pl:>4}  PL fixtures={fx_pl}")

# 3. Keys and duplicates
section("Keys and duplicates")
players = pd.read_csv(f"{BASE}/players.csv")
print("players:", len(players), "| duplicate player_id:", players.player_id.duplicated().sum())
print("positions:", players.position.value_counts().to_dict())
master = pd.read_csv(f"{BASE}/playerstats.csv")
print("master playerstats rows:", len(master), "| duplicate (id, gw):", master.duplicated(["id", "gw"]).sum())
pgs = pd.read_csv(f"{BY_GW}/GW{current_gw}/player_gameweek_stats.csv")
pms = pd.read_csv(f"{PL}/GW{current_gw}/playermatchstats.csv")
print(f"GW{current_gw} player_gameweek_stats duplicate id:", pgs.id.duplicated().sum())
print(f"GW{current_gw} playermatchstats duplicate (player_id, match_id):",
      pms.duplicated(["player_id", "match_id"]).sum())
print("playermatchstats player_id not in players.csv:", (~pms.player_id.isin(players.player_id)).sum())
th = pd.read_csv(f"{BASE}/team_history.csv")
print("players who changed team this season:", (th.groupby("player_id").team_code.nunique() > 1).sum())

# 4. Null rates and status values
section(f"Null % in GW{current_gw} player_gameweek_stats (top 12)")
print((pgs.isna().mean().sort_values(ascending=False).head(12) * 100).round(1).to_string())
print("status values:", pgs.status.value_counts().to_dict())

# 5. Is the per-gameweek table the diff of cumulative snapshots?
section("Per-gameweek minutes == cumulative difference?")
prev = pd.read_csv(f"{BY_GW}/GW{current_gw - 1}/playerstats.csv").set_index("id")
curr = pd.read_csv(f"{BY_GW}/GW{current_gw}/playerstats.csv").set_index("id")
diff = curr.minutes - prev.minutes.reindex(curr.index).fillna(0)
match = (diff.reindex(pgs.id).values == pgs.minutes.values).mean()
print(f"share matching: {match:.3f}")

# 6. Fixtures: blank / double gameweeks, future difficulty inputs
section("Premier League fixtures")
fx = pd.concat(pd.read_csv(f"{PL}/GW{g}/fixtures.csv").assign(gw=g) for g in range(1, 39))
print("total:", len(fx), "| duplicate match_id:", fx.match_id.duplicated().sum())
print("future fixtures with Elo filled:", round(fx.loc[~fx.finished, "home_team_elo"].notna().mean(), 2))

# 7. Set-piece threat for defenders (shot-level data)
section("Defenders by set-piece xG (season to date)")
# Future gameweek files are header-only; pandas reads them as text (object) columns,
# so skip empty files and cast explicitly (the real pipeline must enforce a schema).
frames = [pd.read_csv(f) for f in glob.glob(f"{PL}/GW*/shots.csv")]
shots = pd.concat([f for f in frames if len(f)])
shots["xg"] = pd.to_numeric(shots["xg"], errors="coerce")
print("shots:", len(shots), "| null player_id:", shots.player_id.isna().sum())
sp = shots[shots.situation.isin(["corner", "set-piece", "throw-in-set-piece", "free-kick"])]
sp = sp.groupby("player_id").xg.sum().rename("setpiece_xg")
d = players.merge(sp, left_on="player_id", right_index=True)
print(d[d.position == "Defender"].nlargest(6, "setpiece_xg")[["web_name", "setpiece_xg"]]
      .round(2).to_string(index=False))
