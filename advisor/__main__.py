"""
Get a transfer verdict for one squad.

    python -m advisor verdict --team-id 1234567                 # squad, bank, prices and chips from the FPL API
    python -m advisor verdict --team-id 1234567 --details       # plus the full breakdown
    python -m advisor verdict --team-id 1234567 --free-transfers 2
    python -m advisor verdict --squad 1,2,3,...,15 --bank 1.5   # manual fallback: 15 player ids
    options: --chip wildcard|freehit|bboost|3xc   (a chip you plan to play at the next deadline)

The FPL API does not tell us how many free transfers a manager has saved, so it is an input (default 1).

Order of the checks:
  1. squad and chips from the API, chips still available in this half of the season
  2. a chosen chip must still be available, otherwise stop with a clear message
  3. selling prices, then the transfer decision (decide.py)
  4. Bench Boost advice on the squad after the transfers (chips.py)
  5. the short recommendation first, the full breakdown only with --details
"""
import argparse
import sys
from datetime import datetime, timezone
from decimal import Decimal

import pandas as pd

from ingestion.db import connect

from .chips import (CHIP_NAMES, ChipAdvice, available_chips, bench_boost_advice, bench_points,
                    free_hit_advice, plan_chips, triple_captain_advice, wildcard_advice)
from .decide import HIT_COST, HIT_MARGIN, MIN_GAIN_FREE, decide
from .fpl_api import fetch_squad
from .report import summary
from .selling import selling_price, to_tenths
from .timing import load_timing, messages

POS_SHORT = {"Goalkeeper": "GK", "Defender": "DEF", "Midfielder": "MID", "Forward": "FWD"}
POS_ORDER = {"Goalkeeper": 0, "Defender": 1, "Midfielder": 2, "Forward": 3}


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


ROUTES = {"pts_goals": "goals", "pts_assists": "assists", "pts_clean_sheet": "clean sheets",
          "pts_defcon": "defensive", "pts_bonus": "bonus"}     # appearance left out: the same for every starter


def load_fixtures(gws: list) -> dict:
    """(team, gameweek) -> opponents like 'ARS (H)', from the gold fixture ticker."""
    with connect() as conn:
        rows = conn.execute("select team, gw, opponent, is_home from gold.mart_fixture_ticker where gw = any(%s)",
                            (gws,)).fetchall()
    out = {}
    for team, gw, opp, home in rows:
        out.setdefault((team, gw), []).append(f"{opp} ({'H' if home else 'A'})")
    return out


def why_line(r, gws: list, fixtures: dict) -> str:
    """The incoming player's 3 biggest sources of points, then his next opponents."""
    top = sorted(((r[c], name) for c, name in ROUTES.items()), reverse=True)[:3]
    opponents = [", ".join(fixtures.get((r.team, gw), ["no match"])) for gw in gws]
    return (" · ".join(f"{name} {pts:.1f}" for pts, name in top)
            + "  ·  next: " + ", ".join(opponents))


def chip_plan(cands, by_id, ids, squad_after, selling, bank, free_transfers, chosen, available, gws, d):
    """Advice for every chip still available. Returns (messages in display order, bench points per gameweek)."""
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
        extra = sum(s.gain for s in wc.swaps) - sum(s.net for s in d.swaps)
        advices.append(wildcard_advice(extra))
    return [a.message for a in plan_chips(advices, next_gw)], bb.bench_by_gw


def m(tenths: int) -> str:
    return f"£{tenths / 10:.1f}m"


def print_details(d, by_id, ids, selling, gws, bench_by_gw) -> None:
    print("\nYour squad (projected points, next 3 gameweeks; bench = not in your best XI):")
    sq = by_id.loc[ids].assign(order=lambda x: x.position.map(POS_ORDER))
    sq = sq.sort_values(["order", "projected_points_total"], ascending=[True, False])
    for pid, r in sq.iterrows():
        flags = []
        if r.status != "a":
            flags.append(f"{r.status}: {r.news}" if isinstance(r.news, str) and r.news else r.status)
        if r.losing_minutes:
            flags.append("losing minutes")
        role = "     " if pid in d.xi_before else "bench"
        print(f"  {POS_SHORT[r.position]:<3}  {r.web_name:<16} {r.team:<4} {m(selling[pid]):>7} sell"
              f"   {r.projected_points_total:5.1f} pts  {role}   last 3 GWs: {int(r.points_last_3):>2} pts"
              + (f"   ⚠ {'; '.join(flags)}" if flags else ""))

    print("\nBest move in each position (gain for your team):")
    for pos in ["Goalkeeper", "Defender", "Midfielder", "Forward"]:
        s = d.best_per_position.get(pos)
        print(f"  {POS_SHORT[pos]:<3}  " + (f"{s.out_name} → {s.in_name}  {s.gain:+.1f}" if s else "no affordable upgrade"))

    print(f"\nVerdict: {d.verdict} ({d.reason})")
    for i, s in enumerate(d.swaps, 1):
        r = by_id.loc[s.in_id]
        print(f"\n  {i}. {s.out_name} → {s.in_name} ({s.in_team}, {m(s.in_price_tenths)})")
        print(f"     {s.out_name} {s.out_points:.1f} pts → {s.in_name} {s.in_points:.1f} pts"
              + ("  [the outgoing player projects 0]" if s.vs_empty_slot else ""))
        print(f"     gain for your team: {s.gain:+.1f} pts"
              + ("" if s.out_starts else f"  ({s.out_name} was on your bench, so only part of the difference counts)"))
        print(f"     cost: {'free transfer' if s.cost == 0 else f'-{s.cost} hit'} → net {s.net:+.1f}")
        print(f"     where {s.in_name}'s points come from: goals {r.pts_goals:.1f} · assists {r.pts_assists:.1f}"
              f" · clean sheets {r.pts_clean_sheet:.1f} · defensive {r.pts_defcon:.1f} · bonus {r.pts_bonus:.1f}"
              f" · appearance {r.pts_appearance:.1f}")
        print(f"     per gameweek: " + "  ".join(f"GW{g} {r[f'projected_gw_{j}']:.1f}" for j, g in enumerate(gws, 1))
              + f"   ·   last 3 GWs: {int(r.points_last_3)} pts")
    if d.best_rejected:
        s = d.best_rejected
        need = f"at least {HIT_COST + HIT_MARGIN} for a -{HIT_COST} hit" if s.cost else f"at least {MIN_GAIN_FREE}"
        print(f"\n  Not worth it: {s.out_name} → {s.in_name} would gain {s.gain:+.1f} for your team ({need})")
    if d.swaps:
        print(f"\n  Bank after {'all ' if len(d.swaps) > 1 else ''}transfers: {m(d.bank_after_tenths)}")
    if bench_by_gw:
        print("\n  Bench projection (for Bench Boost): "
              + "  ".join(f"GW{g} {p:.1f}" for g, p in bench_by_gw.items()))


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m advisor verdict")
    ap.add_argument("command", choices=["verdict"])
    ap.add_argument("--team-id", type=int)
    ap.add_argument("--squad", help="manual: 15 comma-separated player ids")
    ap.add_argument("--bank", type=float, default=0.0, help="manual: money in the bank in £m")
    ap.add_argument("--free-transfers", type=int, default=1)
    ap.add_argument("--chip", default=None, help="chip you plan to play: wildcard, freehit, bboost or 3xc")
    ap.add_argument("--details", action="store_true", help="show the full breakdown")
    a = ap.parse_args()
    if a.chip and a.chip not in CHIP_NAMES:
        ap.error(f"unknown chip '{a.chip}', use one of: {', '.join(CHIP_NAMES)}")

    cands = load_candidates()
    by_id = cands.set_index("player_id")
    start_price = {pid: to_tenths(r.price - r.price_change_since_start) for pid, r in by_id.iterrows()}
    gws = [int(by_id[f"gw_{i}"].dropna().iloc[0]) for i in (1, 2, 3)]

    # 1. squad and chips
    if a.team_id:
        try:
            squad = fetch_squad(a.team_id)
        except ValueError as err:
            ap.error(str(err))
        ids, bank = squad.player_ids, squad.bank_tenths
        paid = dict(squad.purchase_tenths)      # from the transfer history, else the season-start price (below)
        chips = available_chips(squad.chips_used, gws[0])
        source = f"team id (squad of GW{squad.gameweek})"
        if squad.active_chip:                   # the chip of the gameweek just locked: a note, not advice
            source += f" · {CHIP_NAMES.get(squad.active_chip, squad.active_chip)} was played in GW{squad.gameweek}"
            if squad.active_chip == "freehit":
                source += (f", so the advice uses your normal squad (from GW{squad.gameweek - 1}), "
                           f"which comes back next gameweek")
    elif a.squad:
        ids = [int(x) for x in a.squad.split(",")]
        bank, paid, chips = to_tenths(a.bank), {}, None
        source = "manual squad (purchase price assumed = season-start price, chips assumed available)"
    else:
        ap.error("give --team-id or --squad")

    # 2. a chosen chip must still be available
    if a.chip and chips is not None and not chips[a.chip]:
        ap.error(f"you have already played {CHIP_NAMES[a.chip]} in this half of the season")

    # 3. selling prices and the transfer decision
    missing = [pid for pid in ids if pid not in by_id.index]
    if missing:
        ap.error(f"unknown player ids: {missing}")
    paid = {pid: paid.get(pid, start_price[pid]) for pid in ids}
    selling = {pid: selling_price(paid[pid], to_tenths(by_id.loc[pid, "price"])) for pid in ids}
    try:
        d = decide(cands, ids, selling, bank, a.free_transfers, a.chip)
    except ValueError as err:
        ap.error(str(err))

    # 4. chips: advice on the squad after the suggested transfers
    squad_after = list(ids)
    for s in d.swaps:
        squad_after = [s.in_id if p == s.out_id else p for p in squad_after]
    available = chips if chips is not None else {c: True for c in CHIP_NAMES}
    chip_messages, bench_by_gw = chip_plan(cands, by_id, ids, squad_after, selling, bank, a.free_transfers,
                                           a.chip, available, gws, d)

    # 5. output
    now = datetime.now(timezone.utc)
    with connect() as conn:
        timing = load_timing(conn, now)
    print(f"\nFPL Transfer Advisor · {source}")
    print(f"Bank {m(bank)} · free transfers {a.free_transfers}" + (f" · chip {CHIP_NAMES[a.chip]}" if a.chip else ""))
    print()
    for line in messages(timing, now, projected_from_gw=gws[0]):
        print(f"  {line}")
    print()
    fixtures = load_fixtures(gws)
    reasons = {s.in_id: why_line(by_id.loc[s.in_id], gws, fixtures) for s in d.swaps}
    for line in summary(d, gws[0], a.free_transfers, a.chip, chips, chip_messages, reasons):
        print(line)
    if a.details:
        print_details(d, by_id, ids, selling, gws, bench_by_gw)
    else:
        print("\n  (add --details for your squad, the best move in each position and where the points come from)")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
