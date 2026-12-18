"""
Week 1 feasibility test: does a simple position-aware score predict next-gameweek points?

For each target gameweek t (7..11) it uses only gameweeks t-6..t-1 (no future data),
computes expected points per player, and compares with the actual points in GW t.
Benchmarks: FPL's own `ep_next` and FPL `form` from the GW t-1 snapshot.

Usage: python backtest_score.py <path>/data/2026-2027
"""
import sys

import numpy as np
import pandas as pd

BASE = sys.argv[1]
GOAL = {"Goalkeeper": 10, "Defender": 6, "Midfielder": 5, "Forward": 4}   # official FPL rule: 10 for a goalkeeper
CS = {"Goalkeeper": 4, "Defender": 4, "Midfielder": 1, "Forward": 0}
DC_T = {"Defender": 10, "Midfielder": 12, "Forward": 12}                 # GK not eligible

players = pd.read_csv(f"{BASE}/players.csv")[["player_id", "position"]]
gw = {g: pd.read_csv(f"{BASE}/By Gameweek/GW{g}/player_gameweek_stats.csv") for g in range(1, 12)}
cols = ["id", "minutes", "expected_goals", "expected_assists", "expected_goals_conceded",
        "defensive_contribution", "saves", "bonus", "event_points"]
long = pd.concat(df[cols].assign(gw=g) for g, df in gw.items())


def score(t):
    w = long[(long.gw >= t - 6) & (long.gw <= t - 1)]
    played = w[w.minutes > 0]
    agg = w.groupby("id").agg(mins=("minutes", "sum"), xg=("expected_goals", "sum"),
                              xa=("expected_assists", "sum"), xgc=("expected_goals_conceded", "sum"),
                              saves=("saves", "sum"), bonus=("bonus", "sum"),
                              exp_min=("minutes", "mean"))
    agg = agg.join(players.set_index("player_id"), how="inner")
    dc = played.merge(players, left_on="id", right_on="player_id")
    dc["hit"] = dc.defensive_contribution >= dc.position.map(DC_T)
    agg["dc_rate"] = dc.groupby("id").hit.mean()
    agg = agg.fillna({"dc_rate": 0})
    per90 = lambda c: np.where(agg.mins > 0, agg[c] / agg.mins * 90, 0)
    xg90, xa90, xgc90 = per90("xg"), per90("xa"), per90("xgc")
    pos = agg.position
    pts90 = (2 + pos.map(GOAL) * xg90 + 3 * xa90 + pos.map(CS) * np.exp(-xgc90)
             + 2 * agg.dc_rate * (pos != "Goalkeeper") + per90("bonus")
             + np.where(pos == "Goalkeeper", per90("saves") / 3, 0)
             - np.where(pos.isin(["Goalkeeper", "Defender"]), 0.5 * xgc90, 0))
    snap = gw[t - 1].set_index("id")
    avail = snap.chance_of_playing_next_round.reindex(agg.index)
    avail = np.where(avail.isna(), np.where(snap.status.reindex(agg.index) == "a", 1.0, 0.0), avail / 100)
    agg["my_score"] = pts90 * (agg.exp_min / 90).clip(upper=1) * avail
    agg["ep_next"] = snap.ep_next.reindex(agg.index)
    agg["form"] = snap.form.reindex(agg.index)
    agg["actual"] = gw[t].set_index("id").event_points.reindex(agg.index)
    return agg.dropna(subset=["actual"]).assign(gw=t)


res = pd.concat(score(t) for t in range(7, 12))
print(f"player-gameweeks evaluated: {len(res)}  (GW7-GW11)\n")
print(f"{'predictor':<10}{'Spearman vs actual':>20}{'avg actual pts, top 20/GW':>28}")
for p in ["my_score", "ep_next", "form"]:
    rho = res[[p, "actual"]].corr(method="spearman").iloc[0, 1]
    # fixed tie-breaker (player id) so the top 20 is the same on every machine / pandas version
    top = (res.rename_axis("pid").reset_index()
              .sort_values([p, "pid"], ascending=[False, True], kind="stable")
              .groupby("gw").head(20).actual.mean())
    print(f"{p:<10}{rho:>20.3f}{top:>28.2f}")
print("\nBy position (Spearman, my_score vs ep_next):")
for pos, d in res.groupby("position"):
    a = d[["my_score", "actual"]].corr(method="spearman").iloc[0, 1]
    b = d[["ep_next", "actual"]].corr(method="spearman").iloc[0, 1]
    print(f"  {pos:<11} {a:.3f}  vs  {b:.3f}")

# Harder test: only players who actually played in GW t (removes the easy "plays vs not" part)
mins_t = pd.concat(df[["id", "minutes"]].assign(gw=g) for g, df in gw.items()).rename(columns={"minutes": "mins_t"})
hard = res.reset_index().rename(columns={"index": "id"}).merge(mins_t, on=["id", "gw"])
hard = hard[hard.mins_t > 0]
print(f"\nOnly players who played in GW t ({len(hard)} rows):")
for p in ["my_score", "ep_next", "form"]:
    print(f"  {p:<10} Spearman {hard[[p, 'actual']].corr(method='spearman').iloc[0, 1]:.3f}")
