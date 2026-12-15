"""
Chips: which ones the manager still has, and when to play Bench Boost.

FPL 2026/27 rules (official):
- Four chips (Wildcard, Free Hit, Bench Boost, Triple Captain), one set per half of the season.
- First set: GW1 to GW19, must be played before the GW19 deadline, unused chips are lost.
- Second set: GW20 to GW38.
- Only one chip per gameweek.

Availability of all four chips is checked first. Each chip then gets timing advice from the same projections:
- Bench Boost adds the bench's points: play it in the week the bench projects the most (at least 12).
- Triple Captain adds the captain's points once more: play it in the week the captain projects the most (at least 9,
  about a double gameweek).
- Free Hit gives a one-week squad: play it in a week when fewer than 11 of your 15 players are expected to play
  (a blank gameweek or many injuries).
- Wildcard gives unlimited free transfers: suggest it when it adds at least 12 points over the normal transfers.
Then two rules across chips (plan_chips): only one chip per gameweek (the one worth most wins), and use it or lose it
(as many chips left as gameweeks before the half ends: one must be played now).
"""
from dataclasses import dataclass

import pandas as pd

from .decide import best_xi

CHIP_NAMES = {"wildcard": "Wildcard", "freehit": "Free Hit", "bboost": "Bench Boost", "3xc": "Triple Captain"}
HALF_LAST_GW = {1: 19, 2: 38}
BB_MIN_BENCH = 12.0     # play Bench Boost when the bench projects at least this (about 3 points per bench player)
BB_CLEARLY_BETTER = 2.0 # a later week is only worth waiting for if its bench projects at least 2 points more
TC_MIN_CAPTAIN = 9.0    # play Triple Captain when the captain projects at least this in one gameweek
TC_CLEARLY_BETTER = 1.5 # a later week is only worth waiting for if the captain projects at least 1.5 more
FH_MIN_PLAYING = 11     # play Free Hit when fewer than 11 of your 15 players are expected to play
WC_MIN_EXTRA = 12.0     # suggest Wildcard when it adds at least 12 points over the normal transfers (3 gameweeks)
FREE_HIT_PRIORITY = 100.0   # a squad that can't field 11 players comes before any other chip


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
        return BenchBoostAdvice(False, "Bench Boost already used in this half (it comes back in GW20)."
                                if half_of(next_gw) == 1 else "Bench Boost already used this season.", {})
    half_end = HALF_LAST_GW[half_of(next_gw)]
    window = [(i, gw) for i, gw in enumerate(gws, 1) if gw <= half_end]          # stay inside the current half
    bench = {gw: bench_points(c, squad, f"projected_gw_{i}") for i, gw in window}
    best_gw = max(bench, key=bench.get)

    if other_chip_this_week:
        return BenchBoostAdvice(False, f"Not this week: only one chip per gameweek and you are playing "
                                       f"{CHIP_NAMES.get(other_chip_this_week, other_chip_this_week)}.", bench)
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


@dataclass
class ChipAdvice:
    chip: str
    play_now: bool
    value: float      # points the chip should add this week; decides which chip wins when two compete
    message: str


def _window(gws: list) -> list:
    """(column index, gameweek) pairs inside the current half: chips can't be carried into the next half."""
    half_end = HALF_LAST_GW[half_of(gws[0])]
    return [(i, gw) for i, gw in enumerate(gws, 1) if gw <= half_end]


def triple_captain_advice(c: pd.DataFrame, squad: list, gws: list) -> ChipAdvice:
    next_gw = gws[0]
    captain = {gw: float(c.loc[squad, f"projected_gw_{i}"].fillna(0).max()) for i, gw in _window(gws)}
    names = {gw: c.loc[c.loc[squad, f"projected_gw_{i}"].fillna(0).idxmax(), "web_name"] for i, gw in _window(gws)}
    best_gw = max(captain, key=captain.get)
    now = captain[next_gw]
    if now >= TC_MIN_CAPTAIN and captain[best_gw] - now < TC_CLEARLY_BETTER:
        return ChipAdvice("3xc", True, now, f"Play Triple Captain this week on {names[next_gw]}: "
                                            f"he projects {now:.1f} pts in GW{next_gw}.")
    if best_gw != next_gw and captain[best_gw] >= TC_MIN_CAPTAIN:
        return ChipAdvice("3xc", False, now, f"Keep Triple Captain for GW{best_gw}: {names[best_gw]} projects "
                                             f"{captain[best_gw]:.1f} pts then, {now:.1f} for your captain this week.")
    return ChipAdvice("3xc", False, now, f"Keep Triple Captain: your captain projects {now:.1f} pts in GW{next_gw} "
                                         f"(worth playing from about {TC_MIN_CAPTAIN:.0f}, e.g. a double gameweek).")


def free_hit_advice(c: pd.DataFrame, squad: list, gws: list) -> ChipAdvice:
    next_gw = gws[0]
    # a player with no forecast (insufficient history) counts as playing: unknown, not absent
    unknown = (c.loc[squad, "insufficient_history"].fillna(False).astype(bool) if "insufficient_history" in c
               else pd.Series(False, index=squad))
    playing = {gw: int(((c.loc[squad, f"projected_gw_{i}"].fillna(0) > 0.05) | unknown).sum())
               for i, gw in _window(gws)}
    worst_gw = min(playing, key=playing.get)
    if playing[next_gw] < FH_MIN_PLAYING:
        return ChipAdvice("freehit", True, FREE_HIT_PRIORITY,
                          f"Play Free Hit this week: only {playing[next_gw]} of your 15 players are expected to "
                          f"play in GW{next_gw}.")
    if playing[worst_gw] < FH_MIN_PLAYING:
        return ChipAdvice("freehit", False, 0.0, f"Keep Free Hit for GW{worst_gw}: only {playing[worst_gw]} of your "
                                                 f"players are expected to play then.")
    return ChipAdvice("freehit", False, 0.0, "Keep Free Hit: enough of your players are expected to play in each of "
                                             "the next gameweeks. Save it for a blank gameweek.")


def wildcard_advice(extra_gain: float) -> ChipAdvice:
    """extra_gain: points a wildcard adds over the normal transfers, over the next 3 gameweeks."""
    if extra_gain >= WC_MIN_EXTRA:
        return ChipAdvice("wildcard", True, extra_gain / 3,
                          f"Consider your Wildcard: it would add {extra_gain:.1f} pts over your normal transfers "
                          f"in the next 3 gameweeks (run with --chip wildcard to see the changes).")
    return ChipAdvice("wildcard", False, extra_gain / 3,
                      f"Keep Wildcard: it would add only {max(extra_gain, 0):.1f} pts over your normal transfers.")


def plan_chips(advices: list, next_gw: int) -> list:
    """Apply the rules across chips. advices: one ChipAdvice per chip still available. Returns them in display order.

    - one chip per gameweek: when several chips want this week, the one worth most wins
    - use it or lose it: when as many chips are left as gameweeks before they expire (GW19 / GW38), one chip
      has to be played this week, and it is the one worth most this week, even if another chip on its own
      would have said "play now" (so in GW19 a Triple Captain worth 8 beats a Bench Boost worth 6)
    """
    if not advices:
        return []
    half_end = HALF_LAST_GW[half_of(next_gw)]
    weeks_left = half_end - next_gw + 1
    playing = [a for a in advices if a.play_now]
    forced = len(advices) >= weeks_left
    if forced:
        winner = max(advices, key=lambda a: a.value)
        if not winner.play_now:
            winner.play_now = True
            winner.message = (f"Play {CHIP_NAMES[winner.chip]} this week: {len(advices)} chip(s) left and only "
                              f"{weeks_left} gameweek(s) before they expire at the GW{half_end} deadline, one chip "
                              f"per gameweek. This one is worth the most now.")
    elif len(playing) > 1:
        winner = max(playing, key=lambda a: a.value)
    else:
        return sorted(advices, key=lambda a: not a.play_now)
    for a in advices:
        if a is winner:
            continue
        if weeks_left == 1:
            a.play_now = False
            a.message = (f"{CHIP_NAMES[a.chip]} expires unused at the GW{half_end} deadline: only one chip per "
                         f"gameweek, and {CHIP_NAMES[winner.chip]} is worth more this week.")
        elif a.play_now:
            a.play_now = False
            a.message = (f"Wait with {CHIP_NAMES[a.chip]}: only one chip per gameweek, and "
                         f"{CHIP_NAMES[winner.chip]} is worth more this week.")
    return sorted(advices, key=lambda a: not a.play_now)
