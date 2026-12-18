"""
One real, traceable transfer comparison for the next gameweek (first-version projection).

Steps (all visible in the output):
 1. Projection per player for each of the next 3 gameweeks:
    recency-weighted per-90 rates (half-life 3 GW) x expected minutes x availability x fixtures that GW.
    Availability per gameweek comes from FPL status + news ("Expected back 20 Dec" -> return date).
    No fixture-difficulty adjustment yet (planned for Week 3).
 2. Outgoing player: the most-owned forward who is injured past the horizon.
 3. Budget = selling price + bank. Selling price is CONFIRMED BY THE MANAGER in the real product;
    here it is an explicit assumption (bought at the season-start price), and bank = 1.5 is assumed.
 4. Best affordable forward over the 3 gameweeks; transfer cost 0 with a free transfer, 4 without.

Usage: python transfer_example.py <path>/data/2026-2027 [bank=1.5]
"""
import re
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd

BASE = sys.argv[1]
BANK = float(sys.argv[2]) if len(sys.argv) > 2 else 1.5
HORIZON = 3
HALF_LIFE = 3
GOAL = {"Goalkeeper": 10, "Defender": 6, "Midfielder": 5, "Forward": 4}
CS = {"Goalkeeper": 4, "Defender": 4, "Midfielder": 1, "Forward": 0}
DC_T = {"Defender": 10, "Midfielder": 12, "Forward": 12}
MONTHS = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}

gws = pd.read_csv(f"{BASE}/gameweek_summaries.csv").sort_values("id")
last = int(gws.loc[gws.is_current, "id"].iloc[0])
nxt = list(range(last + 1, last + 1 + HORIZON))
deadline = {int(r.id): pd.Timestamp(r.deadline_time) for r in gws.itertuples()}

frames = [pd.read_csv(f"{BASE}/By Gameweek/GW{g}/player_gameweek_stats.csv").assign(gw=g) for g in range(1, last + 1)]
w = pd.concat(frames)
snap = frames[-1].set_index("id")
players = pd.read_csv(f"{BASE}/players.csv").set_index("player_id")
pos = players.position
team_of_player = players.team_code
teams = pd.read_csv(f"{BASE}/teams.csv").set_index("id").short_name
w["position"] = w.id.map(pos)
w = w.dropna(subset=["position"])
w["wt"] = 0.5 ** ((last - w.gw) / HALF_LIFE)
w["dc_hit"] = (w.defensive_contribution >= w.position.map(DC_T)) & (w.minutes > 0)

def wsum(c):
    return (w[c] * w.wt).groupby(w.id).sum()

mins = wsum("minutes")
p90 = lambda c: (wsum(c) / mins * 90).where(mins > 0, 0)
played_w = ((w.minutes > 0) * w.wt).groupby(w.id).sum()
dc_rate = ((w.dc_hit * w.wt).groupby(w.id).sum() / played_w).fillna(0)
exp_min = (mins / w.wt.groupby(w.id).sum()).clip(upper=90)
P = pos.reindex(mins.index)
pts90 = (2 + P.map(GOAL) * p90("expected_goals") + 3 * p90("expected_assists")
         + P.map(CS) * np.exp(-p90("expected_goals_conceded"))
         + 2 * dc_rate * (P != "Goalkeeper") + p90("bonus")
         + np.where(P == "Goalkeeper", p90("saves") / 3, 0)
         - np.where(P.isin(["Goalkeeper", "Defender"]), 0.5 * p90("expected_goals_conceded"), 0)
         - p90("yellow_cards") - 3 * p90("red_cards"))
per_match = pts90 * exp_min / 90

# fixtures per team per upcoming GW (handles blank and double gameweeks)
fx = pd.concat([pd.read_csv(f"{BASE}/By Tournament/Premier League/GW{g}/fixtures.csv")[["home_team", "away_team"]].assign(gw=g) for g in nxt])
team_code = pd.read_csv(f"{BASE}/teams.csv").set_index("code").id
n_fix = pd.concat([fx[["gw", "home_team"]].rename(columns={"home_team": "t"}),
                   fx[["gw", "away_team"]].rename(columns={"away_team": "t"})]).groupby(["t", "gw"]).size()

def return_date(news, ref):
    m = re.search(r"(?:Expected back|until)\s+(\d{1,2})\s+([A-Z][a-z]{2})", str(news))
    if not m:
        return None
    d = datetime(ref.year, MONTHS[m.group(2)], int(m.group(1)), tzinfo=timezone.utc)
    return d if d >= ref.to_pydatetime() - pd.Timedelta(days=60) else d.replace(year=ref.year + 1)

def availability(pid, g):
    st, news = snap.status.get(pid, "a"), snap.news.get(pid, "")
    chance = snap.chance_of_playing_next_round.get(pid)
    if st == "a":
        return 1.0
    rd = return_date(news, deadline[last])
    if rd is not None:
        return 1.0 if pd.Timestamp(rd) <= deadline[g] else 0.0
    if st == "d" and pd.notna(chance):
        return chance / 100 if g == nxt[0] else 1.0
    return 0.0  # injured/suspended/unavailable with unknown return date

def team_of(pid):
    return snap.team.get(pid) if "team" in snap.columns else None

rows = []
for pid in per_match.index:
    if pid not in snap.index:
        continue
    tid = int(team_of_player[pid])  # fixtures use the FPL team code
    r = {"id": pid, "name": snap.web_name[pid], "pos": pos[pid], "price": snap.now_cost[pid],
         "start_price": snap.now_cost[pid] - snap.cost_change_start[pid] / 10, "status": snap.status[pid],
         "news": snap.news[pid] if pd.notna(snap.news[pid]) else "", "own": snap.selected_by_percent[pid],
         "per_match": per_match[pid]}
    for g in nxt:
        r[f"GW{g}"] = per_match[pid] * availability(pid, g) * n_fix.get((tid, g), 0)
    rows.append(r)
df = pd.DataFrame(rows)
gcols = [f"GW{g}" for g in nxt]
df["total"] = df[gcols].sum(axis=1)

# 2. outgoing: most-owned forward out for the whole horizon
out = df[(df.pos == "Forward") & (df.total == 0) & (df.status != "a")].sort_values("own", ascending=False).iloc[0]

# 3. budget
buy = round(out.start_price, 1)
sell = buy + np.floor(round((out.price - buy) * 10, 1) / 2) / 10 if out.price > buy else out.price
budget = round(sell + BANK, 1)

# 4. best affordable forward
cand = df[(df.pos == "Forward") & (df.price <= budget) & (df.id != out.id)].sort_values("total", ascending=False).iloc[0]

f = lambda x: f"{x:.1f}"
print(f"Decision for GW{nxt[0]} (data after GW{last}), horizon GW{nxt[0]}-GW{nxt[-1]}\n")
print(f"OUT  {out['name']} (FWD)  status={out.status}  news='{out.news}'  owned {out.own}%")
print(f"     price now £{f(out.price)}m, season-start price £{f(buy)}m (assumed purchase price)")
print(f"     selling price £{f(sell)}m + bank £{f(BANK)}m (assumed) = budget £{f(budget)}m")
print(f"     projection: " + "  ".join(f"{c} {f(out[c])}" for c in gcols) + f"  total {f(out.total)}")
print(f"\nIN   {cand['name']} (FWD)  £{f(cand.price)}m  status={cand.status}  owned {cand.own}%")
print(f"     per match {cand.per_match:.2f} pts  projection: " + "  ".join(f"{c} {f(cand[c])}" for c in gcols) + f"  total {f(cand.total)}")
gain = cand.total - out.total
print(f"\nGain {f(gain)} pts  | with free transfer: cost 0 -> net {f(gain)} (>= 1.5 -> TRANSFER)"
      f"  | without: cost 4 -> net {f(gain - 4)} ({'TRANSFER' if gain - 4 > 0 else 'KEEP'})")
print("\nTop 5 affordable forwards:")
print(df[(df.pos == "Forward") & (df.price <= budget) & (df.id != out.id)].sort_values("total", ascending=False)
      .head(5)[["name", "price", "status"] + gcols + ["total"]].round(1).to_string(index=False))

# 5. where the candidate's per-match projection comes from (routes to points)
i = cand.id
scale = exp_min[i] / 90
routes = {
    "appearance (2 pts)": 2,
    f"goals ({GOAL['Forward']} x xG/90 {p90('expected_goals')[i]:.2f})": GOAL["Forward"] * p90("expected_goals")[i],
    f"assists (3 x xA/90 {p90('expected_assists')[i]:.2f})": 3 * p90("expected_assists")[i],
    f"defensive contribution (2 x hit rate {dc_rate[i]:.2f})": 2 * dc_rate[i],
    f"bonus/90": p90("bonus")[i],
    "cards": -p90("yellow_cards")[i] - 3 * p90("red_cards")[i],
}
print(f"\nWhy {cand['name']} projects {cand.per_match:.2f} per match (per 90, then x expected minutes {exp_min[i]:.0f}/90 = {scale:.2f}):")
for k, v in routes.items():
    print(f"  {k:<42} {v:5.2f}")
print(f"  {'= per 90':<42} {sum(routes.values()):5.2f}  -> x {scale:.2f} = {sum(routes.values()) * scale:.2f}")
