"""
Feasibility test: build the best 15-player FPL squad from scratch (also = Wildcard / Free Hit).

Uses the same first-version score as backtest_score.py, computed from the last 6 gameweeks,
and current prices. Solves an integer program with PuLP:
  - squad: 2 GK, 5 DEF, 5 MID, 3 FWD; max 3 players per club; total price <= budget
  - starting XI: 1 GK, 3-5 DEF, 2-5 MID, 1-3 FWD, 11 players, only from the squad
  - objective: projected points of the XI + 0.1 x bench (bench matters a little)

Usage: python squad_builder_prototype.py <path>/data/2026-2027 [budget=100.0]
"""
import sys

import numpy as np
import pandas as pd
import pulp

BASE = sys.argv[1]
BUDGET = float(sys.argv[2]) if len(sys.argv) > 2 else 100.0
GOAL = {"Goalkeeper": 10, "Defender": 6, "Midfielder": 5, "Forward": 4}
CS = {"Goalkeeper": 4, "Defender": 4, "Midfielder": 1, "Forward": 0}
DC_T = {"Defender": 10, "Midfielder": 12, "Forward": 12}
SQUAD = {"Goalkeeper": 2, "Defender": 5, "Midfielder": 5, "Forward": 3}
XI_MIN = {"Goalkeeper": 1, "Defender": 3, "Midfielder": 2, "Forward": 1}
XI_MAX = {"Goalkeeper": 1, "Defender": 5, "Midfielder": 5, "Forward": 3}

gws = pd.read_csv(f"{BASE}/gameweek_summaries.csv")
last = int(gws.loc[gws.is_current, "id"].iloc[0])
players = pd.read_csv(f"{BASE}/players.csv")[["player_id", "web_name", "position", "team_code"]]
teams = pd.read_csv(f"{BASE}/teams.csv")[["code", "short_name"]]
frames = [pd.read_csv(f"{BASE}/By Gameweek/GW{g}/player_gameweek_stats.csv").assign(gw=g)
          for g in range(last - 5, last + 1)]
w = pd.concat(frames)

agg = w.groupby("id").agg(mins=("minutes", "sum"), xg=("expected_goals", "sum"),
                          xa=("expected_assists", "sum"), xgc=("expected_goals_conceded", "sum"),
                          saves=("saves", "sum"), bonus=("bonus", "sum"),
                          yc=("yellow_cards", "sum"), rc=("red_cards", "sum"),
                          exp_min=("minutes", "mean"))
agg = agg.join(players.set_index("player_id"), how="inner")
played = w[w.minutes > 0].merge(players, left_on="id", right_on="player_id")
played["hit"] = played.defensive_contribution >= played.position.map(DC_T)
agg["dc_rate"] = played.groupby("id").hit.mean()
agg = agg.fillna({"dc_rate": 0})
p90 = lambda c: np.where(agg.mins > 0, agg[c] / agg.mins * 90, 0)
pos = agg.position
pts90 = (2 + pos.map(GOAL) * p90("xg") + 3 * p90("xa") + pos.map(CS) * np.exp(-p90("xgc"))
         + 2 * agg.dc_rate * (pos != "Goalkeeper") + p90("bonus")
         + np.where(pos == "Goalkeeper", p90("saves") / 3, 0)
         - np.where(pos.isin(["Goalkeeper", "Defender"]), 0.5 * p90("xgc"), 0)
         - p90("yc") - 3 * p90("rc"))
snap = frames[-1].set_index("id")
avail = snap.chance_of_playing_next_round.reindex(agg.index)
avail = np.where(avail.isna(), np.where(snap.status.reindex(agg.index) == "a", 1.0, 0.0), avail / 100)
agg["proj"] = pts90 * (agg.exp_min / 90).clip(upper=1) * avail
agg["price"] = snap.now_cost.reindex(agg.index)
agg = agg[agg.proj > 0].copy()

prob = pulp.LpProblem("fpl_squad", pulp.LpMaximize)
ids = list(agg.index)
sq = prob.add_variable_dict("squad", ids, cat="Binary")
xi = prob.add_variable_dict("xi", ids, cat="Binary")
prob += pulp.lpSum(agg.proj[i] * (xi[i] + 0.1 * (sq[i] - xi[i])) for i in ids)
prob += pulp.lpSum(agg.price[i] * sq[i] for i in ids) <= BUDGET
prob += pulp.lpSum(xi[i] for i in ids) == 11
for i in ids:
    prob += xi[i] <= sq[i]
for p, n in SQUAD.items():
    members = [i for i in ids if agg.position[i] == p]
    prob += pulp.lpSum(sq[i] for i in members) == n
    prob += pulp.lpSum(xi[i] for i in members) >= XI_MIN[p]
    prob += pulp.lpSum(xi[i] for i in members) <= XI_MAX[p]
for club in agg.team_code.unique():
    prob += pulp.lpSum(sq[i] for i in ids if agg.team_code[i] == club) <= 3

status = prob.solve(pulp.HiGHS(msg=False))
print(f"Solver status: {status.status.name} in {status.time:.2f}s | candidates: {len(ids)} | budget £{BUDGET}m | for GW{last + 1}")
agg["in_squad"] = [sq[i].value() > 0.5 for i in ids]
agg["starter"] = [xi[i].value() > 0.5 for i in ids]
out = agg[agg.in_squad].merge(teams, left_on="team_code", right_on="code")
order = {"Goalkeeper": 0, "Defender": 1, "Midfielder": 2, "Forward": 3}
out = out.sort_values(["starter", "position", "proj"], key=lambda c: c.map(order) if c.name == "position" else c,
                      ascending=[False, True, False])
print(out[["web_name", "position", "short_name", "price", "proj", "starter"]].round(2).to_string(index=False))
print(f"\nSquad cost £{out.price.sum():.1f}m | XI projected {out[out.starter].proj.sum():.1f} pts "
      f"| formation {'-'.join(str((out.starter & (out.position == p)).sum()) for p in ['Defender','Midfielder','Forward'])} "
      f"| max per club {out.groupby('team_code').size().max()}")
