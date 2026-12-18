"""
The decision rule: transfer, roll or keep.

Input:  one row per player from gold.mart_transfer_candidates (projections for the next 3 gameweeks),
        plus the manager's squad, selling prices, bank, free transfers and chip.
Output: the transfers worth making (if any), the verdict, the best move per position and a captain pick.

How a swap is valued:
- Only the starting 11 score points in FPL. So a squad is valued as its best XI
  (1 GK, at least 3 DEF, 2 MID, 1 FWD, 11 players) plus a small share of the bench
  (BENCH_WEIGHT, for substitutions when a starter misses a match).
- A manager picks a new XI every gameweek (4 defenders one week, 3 the next), so each gameweek of the
  horizon is valued with its own best XI, and the weeks are added up. A player with one great fixture
  counts as a starter in that week, even if his 3-week total would leave him on the bench.
- gain = squad value after the swap - squad value before. Upgrading a bench player
  is therefore worth much less than upgrading a starter.

Rules (from the Week 1 plan, section 5):
- A replacement must play the same position, cost at most selling price + bank,
  and keep the squad at max 3 players per club.
- With a free transfer: make the swap only if gain >= 1.5 points, otherwise roll it.
  Exception: with 5 saved transfers (the maximum), use one even for a small gain, or it is lost.
- Without a free transfer: only if gain >= 4 (the hit) + 2 (safety margin, projections are not exact).
- Several free transfers: best swap first, update bank and club counts, search again.
- Wildcard / Free Hit: no hit cost, every change gaining at least 1 point is listed.

Chips change what a squad is worth (the swap search itself stays the same):
- Free Hit: the squad is only kept for one gameweek, so only the next gameweek counts (projected_gw_1).
  A player with great fixtures next month is no use for a one-week team.
- Bench Boost: in the next gameweek all 15 players score, so the bench counts fully for that week;
  the two weeks after are valued as usual. Every affordable candidate is tried, not only the top 5.
"""
import re
from dataclasses import dataclass, field

import pandas as pd

MIN_GAIN_FREE = 1.5
MIN_GAIN_CHIP = 1.0          # with a wildcard or free hit, changes under 1 point are not worth listing
HIT_COST = 4
HIT_MARGIN = 2
MAX_SAVED_TRANSFERS = 5
MAX_HITS = 1                 # suggest at most one extra transfer beyond the free ones
BENCH_WEIGHT = 0.15          # a bench player's points count 15%: he only plays if a starter misses out
REPLACEMENTS_TRIED = 5       # per outgoing player, the 5 best affordable players are valued in the squad
                             # (Bench Boost: every affordable player, see decide)
UNLIMITED_CHIPS = {"wildcard", "freehit"}
SQUAD_SHAPE = {"Goalkeeper": 2, "Defender": 5, "Midfielder": 5, "Forward": 3}
XI_MINIMUM = {"Defender": 3, "Midfielder": 2, "Forward": 1}


@dataclass
class Swap:
    out_id: int
    out_name: str
    out_status: str
    out_news: str
    out_points: float
    out_starts: bool                  # is the outgoing player in the best XI?
    sell_tenths: int
    in_id: int
    in_name: str
    in_team: str
    in_position: str
    in_price_tenths: int
    in_points: float
    gain: float                       # gain in squad value (best XI + bench share)
    cost: int = 0                     # 0 = free transfer, 4 = hit
    vs_empty_slot: bool = False       # outgoing player projects 0 (e.g. injured)

    @property
    def net(self) -> float:
        return self.gain - self.cost


@dataclass
class Decision:
    verdict: str                      # TRANSFER / ROLL / KEEP
    reason: str
    swaps: list = field(default_factory=list)
    best_rejected: Swap | None = None # the best swap that was NOT worth it (explains a roll / keep)
    best_per_position: dict = field(default_factory=dict)
    bank_after_tenths: int = 0
    captain: str | None = None
    xi_before: list = field(default_factory=list)


def best_xi(points: pd.Series, positions: pd.Series) -> list:
    """The 11 squad players with the most projected points, in a legal formation."""
    order = points.sort_values(ascending=False).index
    positions = positions.to_dict()                          # plain lookups: this runs thousands of times
    gk = [p for p in order if positions[p] == "Goalkeeper"][:1]
    outfield = [p for p in order if positions[p] != "Goalkeeper"]
    xi = []
    for pos, n in XI_MINIMUM.items():                        # the formation minimums first
        xi += [p for p in outfield if positions[p] == pos][:n]
    xi += [p for p in outfield if p not in xi][: 10 - len(xi)]  # then the best of the rest
    return gk + xi


def _week_columns(c: pd.DataFrame) -> list:
    """projected_gw_1, projected_gw_2, ... in horizon order."""
    cols = [col for col in c.columns if re.fullmatch(r"projected_gw_\d+", col)]
    return sorted(cols, key=lambda col: int(col.rsplit("_", 1)[1]))


def _value_cols(c: pd.DataFrame) -> list:
    return [col for col in c.columns if re.fullmatch(r"value_w\d+", col)]


def value_columns(c: pd.DataFrame, chip: str | None) -> pd.DataFrame:
    """Adds the points the valuation uses: one column per gameweek (value_w1, value_w2, ...), each valued
    with its own best XI + bench share, and full_pts (points where all 15 count: a Bench Boost week)."""
    chip = (chip or "").lower()
    total = c.projected_points_total.fillna(0)
    weeks = [c[col].fillna(0) for col in _week_columns(c)]
    if not weeks:
        weeks = [total * 0]                      # next week unknown: value the total as one block
    rest = (total - sum(weeks)).clip(lower=0)    # points of gameweeks without their own column, if any
    if (rest > 1e-9).any():
        weeks.append(rest)
    if chip == "freehit":                        # a one-week squad: only the next gameweek counts
        weeks, full = weeks[:1], 0.0
    elif chip == "bboost":                       # next week all 15 score; the weeks after as usual
        weeks, full = weeks[1:], weeks[0]
    else:
        full = 0.0
    c = c.drop(columns=_value_cols(c))
    return c.assign(full_pts=full, **{f"value_w{i}": w for i, w in enumerate(weeks, 1)})


def squad_value(c: pd.DataFrame, squad: list) -> float:
    """Sum over the gameweeks of (that week's best XI + BENCH_WEIGHT x that week's bench), plus full_pts."""
    if "full_pts" not in c:
        c = value_columns(c, None)
    cols = _value_cols(c)
    rows = c.loc[squad, ["position", "full_pts", *cols]]
    value = rows.full_pts.sum()
    for col in cols:
        pts = rows[col]
        xi = set(best_xi(pts, rows.position))
        week = pts.to_dict()
        starters = sum(v for p, v in week.items() if p in xi)
        bench = sum(v for p, v in week.items() if p not in xi)
        value += starters + BENCH_WEIGHT * bench
    return value


def _all_best_swaps(c: pd.DataFrame, squad: list, selling: dict, bank: int, tried: int | None = REPLACEMENTS_TRIED) -> list:
    """For every squad player, the best affordable replacement (same position, max 3 per club).
    tried: how many of the best candidates (by points) are valued in the squad; None = all of them."""
    team_counts = c.loc[squad, "team"].value_counts()
    no_forecast = c.insufficient_history.fillna(False).astype(bool) if "insufficient_history" in c else \
        pd.Series(False, index=c.index)
    base = squad_value(c, squad)
    xi = set(best_xi(c.loc[squad, "projected_points_total"], c.loc[squad, "position"]))
    swaps = []
    for out_id in squad:
        if no_forecast[out_id]:
            continue                 # no forecast: unknown, not 0, so we never suggest selling him
        out = c.loc[out_id]
        budget = selling[out_id] + bank
        pool = c[(c.position == out.position) & (~c.index.isin(squad)) & (c.price_tenths <= budget) & ~no_forecast]
        # club limit: a player from a club already at 3 is only allowed if the outgoing player is from that club
        # (astype float: with pyarrow strings, mapping an empty pool gives a text column)
        counts_after = pool.team.map(team_counts).astype(float).fillna(0) - (pool.team == out.team).astype(int)
        pool = pool[counts_after < 3]
        best = None
        ranked = (pool[_value_cols(c)].sum(axis=1) + pool.full_pts).sort_values(ascending=False).index
        for rid in (ranked if tried is None else ranked[:tried]):
            gain = squad_value(c, [rid if p == out_id else p for p in squad]) - base
            if best is None or gain > best[1]:
                best = (rid, gain)
        if best is None:
            continue
        r = c.loc[best[0]]
        swaps.append(Swap(out_id, out.web_name, out.status, out.news, out.projected_points_total, out_id in xi,
                          selling[out_id], best[0], r.web_name, r.team, r.position, int(r.price_tenths),
                          r.projected_points_total, best[1], vs_empty_slot=out.projected_points_total <= 0.0001))
    return swaps


def check_squad(c: pd.DataFrame, squad_ids: list) -> None:
    """A valid FPL squad: 15 different players, 2 GK / 5 DEF / 5 MID / 3 FWD, max 3 per club."""
    if len(set(squad_ids)) != 15:
        raise ValueError(f"a squad has 15 different players, got {len(set(squad_ids))}")
    shape = c.loc[squad_ids, "position"].value_counts().to_dict()
    if shape != SQUAD_SHAPE:
        raise ValueError(f"a squad has 2 GK, 5 DEF, 5 MID, 3 FWD, got {shape}")
    clubs = c.loc[squad_ids, "team"].value_counts()
    if clubs.max() > 3:
        raise ValueError(f"max 3 players per club, got {clubs.max()} from {clubs.idxmax()}")


def decide(candidates: pd.DataFrame, squad_ids: list, selling_tenths: dict, bank_tenths: int,
           free_transfers: int, chip: str | None = None) -> Decision:
    c = candidates.set_index("player_id").copy()
    c["price_tenths"] = (c.price * 10).round().fillna(0).astype(int)   # no price yet: never bought or sold
    c["news"] = c.news.fillna("")
    missing = [p for p in squad_ids if p not in c.index]
    if missing:
        raise ValueError(f"players not found in the projections: {missing}")
    check_squad(c, squad_ids)
    c = value_columns(c, chip)

    squad, selling, bank = list(squad_ids), dict(selling_tenths), bank_tenths
    unlimited = (chip or "").lower() in UNLIMITED_CHIPS
    limit = 15 if unlimited else free_transfers + MAX_HITS
    # Bench Boost: a cheap player with one big fixture can be the best move without being in the top 5 over
    # 3 weeks, so every affordable candidate is valued by what it adds to the squad (a few seconds)
    tried = None if (chip or "").lower() == "bboost" else REPLACEMENTS_TRIED
    swaps, rejected, per_position = [], None, {}
    xi_before = best_xi(c.loc[squad, "projected_points_total"], c.loc[squad, "position"])

    while len(swaps) < limit:
        options = _all_best_swaps(c, squad, selling, bank, tried)
        if not swaps:   # the first search also explains the choice: best move in each position
            for s in sorted(options, key=lambda s: s.gain):
                per_position[s.in_position] = s
        swap = max(options, key=lambda s: s.gain, default=None)
        if swap is None or swap.gain <= 0:
            break
        is_free = unlimited or len(swaps) < free_transfers
        if is_free:
            use_it_or_lose_it = free_transfers >= MAX_SAVED_TRANSFERS and not swaps
            threshold = MIN_GAIN_CHIP if unlimited else 0 if use_it_or_lose_it else MIN_GAIN_FREE
            swap.cost = 0
        else:
            swap.cost = HIT_COST
            threshold = HIT_COST + HIT_MARGIN
        if swap.gain < threshold:
            rejected = swap
            break
        swaps.append(swap)
        bank = bank + swap.sell_tenths - swap.in_price_tenths            # money left after the swap
        squad = [swap.in_id if p == swap.out_id else p for p in squad]
        selling[swap.in_id] = swap.in_price_tenths                       # a new player sells at what you paid

    captain = c.loc[squad, "projected_gw_1"].idxmax()
    if swaps:
        verdict = "TRANSFER"
        free = sum(1 for x in swaps if x.cost == 0)
        hits = len(swaps) - free
        if unlimited:
            reason = f"{chip} active: {len(swaps)} changes, no hit cost"
        elif free == 0:
            reason = f"no free transfer, but this move gains at least {HIT_COST + HIT_MARGIN} (the hit + a margin)"
        else:
            reason = f"use {free} free transfer{'s' if free > 1 else ''}"
            if hits:
                reason += f" (plus {hits} optional extra with a -{HIT_COST} hit)"
    elif free_transfers > 0 or unlimited:
        verdict = "ROLL"
        reason = (f"no swap gains at least {MIN_GAIN_FREE} points, save the free transfer" if rejected
                  else "no affordable upgrade found, save the free transfer")
    else:
        verdict = "KEEP"
        reason = f"no swap gains at least {HIT_COST + HIT_MARGIN} points (the 4-point hit + a 2-point margin)"
    return Decision(verdict, reason, swaps, rejected, per_position, bank, c.loc[captain, "web_name"],
                    xi_before)
