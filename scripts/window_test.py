"""Compare form windows for the score: last 3, last 6, all previous GWs, and decay-weighted all GWs."""
import sys
import numpy as np
import pandas as pd

BASE = sys.argv[1]
GOAL = {"Goalkeeper": 10, "Defender": 6, "Midfielder": 5, "Forward": 4}
CS = {"Goalkeeper": 4, "Defender": 4, "Midfielder": 1, "Forward": 0}
DC_T = {"Defender": 10, "Midfielder": 12, "Forward": 12}
players = pd.read_csv(f"{BASE}/players.csv")[["player_id", "position"]].set_index("player_id")
gw = {g: pd.read_csv(f"{BASE}/By Gameweek/GW{g}/player_gameweek_stats.csv") for g in range(1, 12)}
cols = ["id", "minutes", "expected_goals", "expected_assists", "expected_goals_conceded",
        "defensive_contribution", "saves", "bonus", "event_points"]
long = pd.concat(df[cols].assign(gw=g) for g, df in gw.items()).join(players, on="id", how="inner")
long["dc_hit"] = (long.defensive_contribution >= long.position.map(DC_T)) & (long.minutes > 0)

def score(t, window, half_life=None):
    w = long[(long.gw <= t - 1) & (long.gw >= (1 if window is None else t - window))].copy()
    # weight: 1 for plain windows; exponential decay by age for weighted
    w["wt"] = 1.0 if half_life is None else 0.5 ** ((t - 1 - w.gw) / half_life)
    for c in ["minutes", "expected_goals", "expected_assists", "expected_goals_conceded", "saves", "bonus"]:
        w[c + "_w"] = w[c] * w.wt
    w["played_w"] = (w.minutes > 0) * w.wt
    w["dc_w"] = w.dc_hit * w.wt
    a = w.groupby("id").agg(**{k: (k, "sum") for k in [c for c in w.columns if c.endswith("_w")] + ["wt"]})
    a = a.join(players)
    m = a.minutes_w
    p90 = lambda c: np.where(m > 0, a[c + "_w"] / m * 90, 0)
    dc_rate = np.where(a.played_w > 0, a.dc_w / a.played_w, 0)
    pos = a.position
    pts90 = (2 + pos.map(GOAL) * p90("expected_goals") + 3 * p90("expected_assists")
             + pos.map(CS) * np.exp(-p90("expected_goals_conceded")) + 2 * dc_rate * (pos != "Goalkeeper")
             + p90("bonus") + np.where(pos == "Goalkeeper", p90("saves") / 3, 0)
             - np.where(pos.isin(["Goalkeeper", "Defender"]), 0.5 * p90("expected_goals_conceded"), 0))
    exp_min = m / a.wt  # weighted average minutes per GW
    snap = gw[t - 1].set_index("id")
    av = snap.chance_of_playing_next_round.reindex(a.index)
    av = np.where(av.isna(), np.where(snap.status.reindex(a.index) == "a", 1.0, 0.0), av / 100)
    a["pred"] = pts90 * (exp_min / 90).clip(upper=1) * av
    a["actual"] = gw[t].set_index("id").event_points.reindex(a.index)
    a["mins_t"] = gw[t].set_index("id").minutes.reindex(a.index)
    return a.dropna(subset=["actual"])

variants = {"last 3": (3, None), "last 6": (6, None), "all previous": (None, None),
            "all, weighted (half-life 3 GW)": (None, 3), "all, weighted (half-life 6 GW)": (None, 6)}
print(f"{'window':<32}{'all players':>12}{'only played':>13}")
for name, (win, hl) in variants.items():
    r = pd.concat(score(t, win, hl) for t in range(7, 12))
    allp = r[["pred", "actual"]].corr(method="spearman").iloc[0, 1]
    pl = r[r.mins_t > 0][["pred", "actual"]].corr(method="spearman").iloc[0, 1]
    print(f"{name:<32}{allp:>12.3f}{pl:>13.3f}")
