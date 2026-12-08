"""
Chips: which ones the manager still has, and when to play Bench Boost.

FPL 2026/27 rules (official):
- Four chips (Wildcard, Free Hit, Bench Boost, Triple Captain), one set per half of the season.
- First set: GW1 to GW19, must be played before the GW19 deadline, unused chips are lost.
- Second set: GW20 to GW38.
- Only one chip per gameweek.

Scope for now: availability of all four chips is checked first, and only Bench Boost gets advice
on when to play it. Triple Captain, Free Hit and Wildcard advice can follow the same pattern later.

Bench Boost adds the points of the four bench players. So the advice compares the bench's projected
points in each of the next gameweeks (within the current half) and picks the best one.
"""
from dataclasses import dataclass

import pandas as pd

from .decide import best_xi

CHIP_NAMES = {"wildcard": "Wildcard", "freehit": "Free Hit", "bboost": "Bench Boost", "3xc": "Triple Captain"}
HALF_LAST_GW = {1: 19, 2: 38}
BB_MIN_BENCH = 12.0     # play Bench Boost when the bench projects at least this (about 3 points per bench player)
BB_CLEARLY_BETTER = 2.0 # a later week is only worth waiting for if its bench projects at least 2 points more


def half_of(gw: int) -> int:
    return 1 if gw <= HALF_LAST_GW[1] else 2


def available_chips(chips_used: list, next_gw: int) -> dict:
    """chips_used: (chip name, gameweek played) pairs. Returns chip -> still available for next_gw."""
    half = half_of(next_gw)
    used_this_half = {name for name, gw in chips_used if half_of(gw) == half}
    return {chip: chip not in used_this_half for chip in CHIP_NAMES}


@dataclass
class BenchBoostAdvice:
    play_now: bool
    message: str
    bench_by_gw: dict          # gameweek -> projected points of the bench in that gameweek


def bench_points(c: pd.DataFrame, squad: list, column: str) -> float:
    """Projected points of the 4 players outside the best XI for one gameweek."""
    pts = c.loc[squad, column].fillna(0)
    xi = best_xi(pts, c.loc[squad, "position"])
    return float(pts.drop(xi).sum())


def bench_boost_advice(c: pd.DataFrame, squad: list, gws: list, available: bool,
                       other_chip_this_week: str | None = None) -> BenchBoostAdvice:
    """c: candidates indexed by player_id with projected_gw_1..3. gws: the gameweek numbers of those columns."""
    next_gw = gws[0]
    if not available:
        return BenchBoostAdvice(False, f"Bench Boost already used in this half (it comes back in GW20)."
                                if half_of(next_gw) == 1 else "Bench Boost already used this season.", {})
    half_end = HALF_LAST_GW[half_of(next_gw)]
    window = [(i, gw) for i, gw in enumerate(gws, 1) if gw <= half_end]          # stay inside the current half
    bench = {gw: bench_points(c, squad, f"projected_gw_{i}") for i, gw in window}
    best_gw = max(bench, key=bench.get)
    last_chance = next_gw == half_end

    if other_chip_this_week:
        return BenchBoostAdvice(False, f"Not this week: only one chip per gameweek and you are playing "
                                       f"{CHIP_NAMES.get(other_chip_this_week, other_chip_this_week)}.", bench)
    if last_chance:
        return BenchBoostAdvice(True, f"Play Bench Boost now: GW{next_gw} is the last gameweek before it expires "
                                      f"(bench projects {bench[next_gw]:.1f} pts).", bench)
    if bench[next_gw] >= BB_MIN_BENCH and bench[best_gw] - bench[next_gw] < BB_CLEARLY_BETTER:
        later = (f" GW{best_gw} is about the same ({bench[best_gw]:.1f}), so there is no reason to wait."
                 if best_gw != next_gw else " That's the best of the next gameweeks.")
        return BenchBoostAdvice(True, f"Play Bench Boost this week: your bench projects {bench[next_gw]:.1f} pts."
                                      + later, bench)
    if best_gw != next_gw and bench[best_gw] >= BB_MIN_BENCH:
        return BenchBoostAdvice(False, f"Keep Bench Boost: your bench projects {bench[next_gw]:.1f} pts in GW{next_gw}, "
                                       f"but {bench[best_gw]:.1f} in GW{best_gw}. Consider it then.", bench)
    return BenchBoostAdvice(False, f"Keep Bench Boost: your bench projects only {bench[next_gw]:.1f} pts in GW{next_gw} "
                                   f"(worth playing from about {BB_MIN_BENCH:.0f}). It must be used before the "
                                   f"GW{half_end} deadline.", bench)
