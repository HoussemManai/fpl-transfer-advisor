"""
The advisor as one function: advise() takes a team id (or a manual squad) and returns everything the
command line and the Streamlit app show. Both call it, so they always give the same answer.

Order of the checks:
  1. squad and chips from the API (or the manual squad), chips still available in this half of the season
  2. a chosen chip must still be available, otherwise a clear error
  3. selling prices, then the transfer decision (decide.py)
  4. chip advice on the squad after the transfers (chips.py)
  5. data freshness, fixtures and the "why" of each incoming player

Invalid input raises ValueError with a message meant for the user (no argparse, no printing here).

A squad player FPL knows but who has no forecast yet (a new signing with no matches in the data) is kept:
he is labelled "Insufficient history", never suggested as a sale (we can't judge him), never captain, and
counts as 0 in the lineup and Bench Boost sums (said in the chip advice). If his first price hasn't arrived
either, he is shown as "Price unavailable"; only his own sale would need that price, and he is never sold.
Ids FPL doesn't know are an error.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal

import pandas as pd

from ingestion.db import connect

from .chips import (CHIP_NAMES, ChipAdvice, available_chips, bench_boost_advice, bench_points,
                    free_hit_advice, plan_chips, triple_captain_advice, wildcard_advice)
from .decide import Decision, best_xi, decide
from .fpl_api import fetch_squad
from .selling import selling_price, to_tenths
from .timing import load_timing, messages

ROUTES = {"pts_goals": "goals", "pts_assists": "assists", "pts_clean_sheet": "clean sheets",
          "pts_defcon": "defensive", "pts_bonus": "bonus"}     # appearance left out: the same for every starter
# every route of the dbt projection: they add up to projected_points (deductions are negative)
ALL_ROUTES = {"pts_appearance": "appearance", **ROUTES, "pts_saves": "saves", "pts_deductions": "deductions"}


@dataclass
class AdviceResult:
    source: str                     # where the squad came from, in words
    gws: list                       # the 3 gameweeks projected, e.g. [15, 16, 17]
    ids: list                       # the 15 player ids of the squad
    bank_tenths: int
    free_transfers: int
    free_transfers_source: str      # "from your transfer history", "given" or "assumed"
    chosen_chip: str | None         # the chip the manager plans to play, if any
    selling: dict                   # player id -> selling price in tenths
    decision: Decision
    chips_available: dict | None    # chip -> still available (None for a manual squad: unknown)
    chip_messages: list
    bench_by_gw: dict
    timing: object
    timing_messages: list
    fixtures: dict                  # (team, gw) -> ["ARS (H)", ...]
    reasons: dict                   # incoming player id -> why line
    candidates_by_id: pd.DataFrame = field(repr=False)
    squad_after: list = field(default_factory=list)   # the 15 after the suggested transfers
    lineup_xi: list = field(default_factory=list)     # best XI for the next gameweek (on its own projection)
    lineup_bench: list = field(default_factory=list)  # goalkeeper first, then outfield by projected points
    vice_captain: str | None = None
    captain: str | None = None                        # on squad_after: the default plan, as the dashboard shows
    no_forecast: list = field(default_factory=list)   # squad players with insufficient history (no projection)
    no_price: list = field(default_factory=list)      # squad players whose first price hasn't arrived (selling None)

INSUFFICIENT_HISTORY = "Insufficient history"
PRICE_UNAVAILABLE = "Price unavailable"


def default_swaps(d: Decision) -> list:
    """The moves recommended without asking: the free ones, or the hit when there is no free move."""
    free = [s for s in d.swaps if s.cost == 0]
    return free or list(d.swaps)


def apply_swaps(ids: list, swaps: list) -> list:
    squad = list(ids)
    for s in swaps:
        squad = [s.in_id if p == s.out_id else p for p in squad]
    return squad


@dataclass
class Plan:
    """The moves the manager makes, and everything that depends on them."""
    swaps: list
    net: float
    bank_after_tenths: int
    squad: list
    captain: str | None
    vice_captain: str | None
    xi: list
    bench: list
    chip_messages: list
    bench_by_gw: dict


def captain_of(by_id: pd.DataFrame, squad: list) -> str:
    """The squad player with the most projected points in the next gameweek (no forecast = never captain)."""
    return by_id.loc[by_id.loc[squad, "projected_gw_1"].astype(float).idxmax(), "web_name"]


def select_plan(r: "AdviceResult", include_hit: bool = False) -> Plan:
    """The free-transfer plan by default; with include_hit, plus the optional -4 hit.
    With no free move at all (0 free transfers), the hit is the plan. Captain and lineup are worked out
    on the squad after exactly these moves, the same way decide() and advise() do."""
    chosen = list(r.decision.swaps) if include_hit else default_swaps(r.decision)
    squad = apply_swaps(r.ids, chosen)
    bank = r.bank_tenths + sum(s.sell_tenths - s.in_price_tenths for s in chosen)
    by_id = r.candidates_by_id
    captain = captain_of(by_id, squad)
    xi, bench, vice = next_gw_lineup(by_id, squad, captain)
    if chosen == default_swaps(r.decision):            # the default plan: chips were worked out in advise()
        messages, bench_by_gw = r.chip_messages, r.bench_by_gw
    else:                                               # chips and bench on the 15 players of this plan
        available = r.chips_available or {c: True for c in CHIP_NAMES}
        messages, bench_by_gw = chip_plan(by_id.reset_index(), by_id, r.ids, squad, r.selling, r.bank_tenths,
                                          r.free_transfers, r.chosen_chip, available, r.gws, chosen)
    return Plan(chosen, sum(s.net for s in chosen), bank, squad, captain, vice, xi, bench, messages, bench_by_gw)


SAMPLE_PRICE_CAP = {"Goalkeeper": 5.0, "Defender": 5.5, "Midfielder": 7.5, "Forward": 8.0}   # sums to £99.0m
SAMPLE_SHAPE = {"Goalkeeper": 2, "Defender": 5, "Midfielder": 5, "Forward": 3}


def sample_squad(cands: pd.DataFrame | None = None) -> tuple[list, int]:
    """A legal 15-player squad from the current projections, for a demo without a team ID (or when the FPL
    API is down): per position the highest projected players under a price cap, max 3 per club.
    Deterministic for the same data. Returns (player ids, bank in tenths)."""
    c = load_candidates() if cands is None else cands
    c = c[c.status.fillna("a") == "a"].sort_values(["projected_points_total", "player_id"], ascending=[False, True])
    picked, clubs = [], {}
    for pos, n in SAMPLE_SHAPE.items():
        for r in c[(c.position == pos) & (c.price <= SAMPLE_PRICE_CAP[pos])].itertuples():
            if sum(1 for p in picked if p[1] == pos) == n:
                break
            if clubs.get(r.team, 0) < 3:
                picked.append((r.player_id, pos, r.price))
                clubs[r.team] = clubs.get(r.team, 0) + 1
    if len(picked) != 15:
        raise ValueError("not enough players in the projections to build a sample squad")
    return [p[0] for p in picked], 1000 - sum(to_tenths(p[2]) for p in picked)


def next_gw_lineup(by_id: pd.DataFrame, squad: list, captain: str | None = None) -> tuple[list, list, str | None]:
    """The XI for the next gameweek only (projected_gw_1), the bench in FPL order and the vice-captain.
    The transfer search values squads over 3 gameweeks; the lineup is for the coming deadline."""
    pts = by_id.loc[squad, "projected_gw_1"].fillna(0)
    xi = best_xi(pts, by_id.loc[squad, "position"])
    rest = [p for p in squad if p not in xi]
    bench = sorted(rest, key=lambda p: (by_id.loc[p, "position"] != "Goalkeeper", -pts[p]))
    ranked = [p for p in sorted(xi, key=lambda p: -pts[p]) if by_id.loc[p, "web_name"] != captain]
    vice = by_id.loc[ranked[0], "web_name"] if ranked else None      # never the captain, even on a tie
    return xi, bench, vice


def load_candidates() -> pd.DataFrame:
    with connect() as conn:
        cur = conn.execute("select * from gold.mart_transfer_candidates")
        cols = [d.name for d in cur.description]
        df = pd.DataFrame(cur.fetchall(), columns=cols)
    # Postgres numeric columns arrive as Decimal objects: turn them into normal floats
    for col in df.columns:
        first = df[col].dropna().head(1)
        if not first.empty and isinstance(first.iloc[0], Decimal):
            df[col] = df[col].astype(float)
    return df


def load_catalogue(player_ids: list) -> pd.DataFrame:
    """Players FPL knows (gold.dim_player) with their latest price and status: used for squad players who have
    no row in the candidates because they have no forecast yet."""
    with connect() as conn:
        cur = conn.execute(
            """select d.player_id, d.web_name, d.position, d.team, l.now_cost as price,
                      l.cost_change_start / 10.0 as price_change_since_start, l.status, l.news
               from gold.dim_player d
               left join lateral (select now_cost, cost_change_start, status, news from gold.fct_player_gameweek f
                                  where f.player_id = d.player_id order by gw desc limit 1) l on true
               where d.player_id = any(%s)""", (list(player_ids),))
        df = pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])
    for col in ("price", "price_change_since_start"):
        df[col] = df[col].astype(float)
    return df


def add_no_forecast_players(cands: pd.DataFrame, ids: list) -> tuple[pd.DataFrame, list]:
    """Squad players missing from the candidates: from the player catalogue, with no projection (unknown, not 0).
    Raises ValueError for ids FPL doesn't know. Returns (candidates with them added, their ids)."""
    missing = [pid for pid in ids if pid not in set(cands.player_id)]
    if not missing:
        return cands.assign(insufficient_history=False), []
    known = load_catalogue(missing)
    unknown = [pid for pid in missing if pid not in set(known.player_id)]
    if unknown:
        raise ValueError(f"unknown player ids: {unknown}")
    # a player whose first price hasn't arrived stays (price NaN): only his own sale needs it, and he is never sold
    known = known.assign(insufficient_history=True, losing_minutes=False)
    out = pd.concat([cands.assign(insufficient_history=False), known], ignore_index=True)
    return out, missing


def load_fixtures(gws: list) -> dict:
    """(team, gameweek) -> opponents like 'ARS (H)', from the gold fixture ticker."""
    with connect() as conn:
        rows = conn.execute("select team, gw, opponent, is_home from gold.mart_fixture_ticker where gw = any(%s)",
                            (gws,)).fetchall()
    out = {}
    for team, gw, opp, home in rows:
        out.setdefault((team, gw), []).append(f"{opp} ({'H' if home else 'A'})")
    return out


def load_routes(player_id: int, gw: int) -> dict:
    """One player's projected points for one gameweek, split by route, from the dbt model."""
    cols = ", ".join(ALL_ROUTES)
    with connect() as conn:
        row = conn.execute(f"select {cols} from gold.mart_player_projection where player_id = %s and gw = %s",
                           (player_id, gw)).fetchone()
    return {name: float(v or 0) for name, v in zip(ALL_ROUTES.values(), row or [0] * len(ALL_ROUTES))}


def load_freshness(now: datetime):
    with connect() as conn:
        return load_timing(conn, now)


def why_line(r, gws: list, fixtures: dict) -> str:
    """The incoming player's 3 biggest sources of points, then each coming gameweek: the opponent, home (H)
    or away (A), and his projected points for that gameweek, e.g. 'next: ARS (H) 4.7, CHE (A) 2.1'.
    A double gameweek shows both opponents with one total ('ARS (H) + CHE (A) 8.1')."""
    top = sorted(((r[c], name) for c, name in ROUTES.items()), reverse=True)[:3]
    games = []
    for i, gw in enumerate(gws, 1):
        opponents = fixtures.get((r.team, gw))
        if not opponents:
            games.append("no match")
            continue
        pts = r.get(f"projected_gw_{i}")
        games.append(" + ".join(opponents) + ("" if pts is None or pd.isna(pts) else f" {pts:.1f}"))
    return (" · ".join(f"{name} {pts:.1f}" for pts, name in top)
            + "  ·  next: " + ", ".join(games))


def chip_plan(cands, by_id, ids, squad_after, selling, bank, free_transfers, chosen, available, gws, swaps):
    """Advice for every chip still available, on squad_after (the squad after exactly `swaps`).
    Returns (messages in display order, bench points per gameweek)."""
    messages, bench = _chip_plan(cands, by_id, ids, squad_after, selling, bank, free_transfers, chosen,
                                 available, gws, swaps)
    if "insufficient_history" in by_id:
        unknown = [by_id.loc[p, "web_name"] for p in squad_after if bool(by_id.loc[p, "insufficient_history"])]
        if unknown:
            messages = messages + [f"{', '.join(unknown)}: {INSUFFICIENT_HISTORY.lower()}, so counted as 0 in the "
                                   f"bench and captain sums above (he may well play: check his news)."]
    return messages, bench


def _chip_plan(cands, by_id, ids, squad_after, selling, bank, free_transfers, chosen, available, gws, swaps):
    next_gw = gws[0]
    bb = bench_boost_advice(by_id, squad_after, gws, available["bboost"])
    if chosen:                                   # a chip is played this week: say what it does, nothing else
        if chosen == "bboost":
            return [f"Bench Boost this week: your bench projects {bench_points(by_id, squad_after, 'projected_gw_1'):.1f} "
                    f"pts in GW{next_gw}."], bb.bench_by_gw
        if chosen == "3xc":
            best = by_id.loc[squad_after, "projected_gw_1"].idxmax()
            return [f"Triple Captain this week on {by_id.loc[best, 'web_name']}: he projects "
                    f"{by_id.loc[best, 'projected_gw_1']:.1f} pts in GW{next_gw}."], bb.bench_by_gw
        return [f"{CHIP_NAMES[chosen]} this week: the changes above have no hit cost."], bb.bench_by_gw

    advices = []
    if available["bboost"]:
        advices.append(ChipAdvice("bboost", bb.play_now, bb.bench_by_gw.get(next_gw, 0.0), bb.message))
    if available["3xc"]:
        advices.append(triple_captain_advice(by_id, squad_after, gws))
    if available["freehit"]:
        advices.append(free_hit_advice(by_id, squad_after, gws))
    if available["wildcard"]:
        # what a wildcard would add over the normal plan, both measured as gain in squad value
        wc = decide(cands, ids, selling, bank, free_transfers, "wildcard")
        extra = sum(s.gain for s in wc.swaps) - sum(s.net for s in swaps)
        advices.append(wildcard_advice(extra))
    return [a.message for a in plan_chips(advices, next_gw)], bb.bench_by_gw


def advise(team_id: int | None = None, squad_ids: list | None = None, bank_tenths: int = 0,
           free_transfers: int | None = None, chip: str | None = None, now: datetime | None = None) -> AdviceResult:
    """The whole recommendation for one squad. Raises ValueError with a user-facing message on bad input.

    free_transfers: None = work it out from the team's history (a manual squad assumes 1).
    """
    chip = (chip or "").strip().lower() or None       # "" or "  " from a form means no chip
    if chip is not None and chip not in CHIP_NAMES:
        raise ValueError(f"unknown chip '{chip}', use one of: {', '.join(CHIP_NAMES)}")
    if free_transfers is not None and not 0 <= free_transfers <= 5:
        raise ValueError("free transfers must be between 0 and 5")
    if not team_id and not squad_ids:
        raise ValueError("give a team id or a squad of 15 player ids")

    cands = load_candidates()
    gws = [int(cands[f"gw_{i}"].dropna().iloc[0]) for i in (1, 2, 3)]

    # 1. squad and chips
    if team_id:
        squad = fetch_squad(team_id)            # raises ValueError for an unknown team id
        ids, bank = squad.player_ids, squad.bank_tenths
        paid = dict(squad.purchase_tenths)      # from the transfer history, else the season-start price (below)
        chips = available_chips(squad.chips_used, gws[0])
        if free_transfers is not None:
            ft_source = "given"
        elif squad.free_transfers is not None:
            free_transfers, ft_source = squad.free_transfers, "from your transfer history"
        else:
            free_transfers, ft_source = 1, "assumed (no history)"
        source = f"team id (squad of GW{squad.gameweek})"
        if squad.active_chip:                   # the chip of the gameweek just locked: a note, not advice
            source += f" · {CHIP_NAMES.get(squad.active_chip, squad.active_chip)} was played in GW{squad.gameweek}"
            if squad.active_chip == "freehit":
                source += (f", so the advice uses your normal squad (from GW{squad.gameweek - 1}), "
                           f"which comes back next gameweek")
    else:
        ids = [int(x) for x in squad_ids]
        bank, paid, chips = bank_tenths, {}, None
        ft_source = "given" if free_transfers is not None else "assumed"
        free_transfers = 1 if free_transfers is None else free_transfers
        source = "manual squad (purchase price assumed = season-start price, chips assumed available)"

    # 2. a chosen chip must still be available
    if chip and chips is not None and not chips[chip]:
        raise ValueError(f"you have already played {CHIP_NAMES[chip]} in this half of the season")

    # 3. selling prices and the transfer decision (players with no forecast are added from the catalogue)
    cands, no_forecast = add_no_forecast_players(cands, ids)
    by_id = cands.set_index("player_id")
    no_price = [pid for pid in ids if pd.isna(by_id.loc[pid, "price"])]     # shown as "Price unavailable"
    start_price = {pid: to_tenths(r.price - r.price_change_since_start) for pid, r in by_id.loc[ids].iterrows()
                   if pid not in no_price}
    paid = {pid: paid.get(pid, start_price.get(pid)) for pid in ids}
    selling = {pid: None if pid in no_price else selling_price(paid[pid], to_tenths(by_id.loc[pid, "price"]))
               for pid in ids}
    d = decide(cands, ids, selling, bank, free_transfers, chip)      # raises ValueError for an invalid squad

    # 4. chips: advice on the squad after the default plan (free transfers; the hit only if there is no free
    #    move). The dashboard's "include the hit" recomputes them on its own squad (select_plan).
    plan_swaps = default_swaps(d)
    squad_after = apply_swaps(ids, plan_swaps)
    available = chips if chips is not None else {c: True for c in CHIP_NAMES}
    chip_messages, bench_by_gw = chip_plan(cands, by_id, ids, squad_after, selling, bank, free_transfers,
                                           chip, available, gws, plan_swaps)

    # 5. freshness, fixtures, the why of each incoming player
    now = now or datetime.now(timezone.utc)
    timing = load_freshness(now)
    fixtures = load_fixtures(gws)
    reasons = {s.in_id: why_line(by_id.loc[s.in_id], gws, fixtures) for s in d.swaps}

    captain = captain_of(by_id, squad_after)            # the default plan's captain (d.captain counts the hit too)
    xi, bench, vice = next_gw_lineup(by_id, squad_after, captain)
    return AdviceResult(source=source, gws=gws, ids=ids, bank_tenths=bank, free_transfers=free_transfers,
                        free_transfers_source=ft_source,
                        chosen_chip=chip, selling=selling, decision=d, chips_available=chips,
                        chip_messages=chip_messages, bench_by_gw=bench_by_gw, timing=timing,
                        timing_messages=messages(timing, now, projected_from_gw=gws[0]),
                        fixtures=fixtures, reasons=reasons, candidates_by_id=by_id,
                        squad_after=squad_after, lineup_xi=xi, lineup_bench=bench, vice_captain=vice,
                        captain=captain, no_forecast=no_forecast, no_price=no_price)
