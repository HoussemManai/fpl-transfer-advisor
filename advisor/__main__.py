"""
Get a transfer verdict for one squad.

    python -m advisor verdict --team-id 1234567                 # squad, bank, prices and chips from the FPL API
    python -m advisor verdict --team-id 1234567 --details       # plus the full breakdown
    python -m advisor verdict --team-id 1234567 --free-transfers 2
    python -m advisor verdict --squad 1,2,3,...,15 --bank 1.5   # manual fallback: 15 player ids
    options: --chip wildcard|freehit|bboost|3xc   (a chip you plan to play at the next deadline)

Free transfers are worked out from the team's transfer history (the FPL API doesn't give them directly);
--free-transfers overrides that. A manual squad assumes 1.

This file only reads the options and prints. The work is done by advise() in service.py, which the
Streamlit app calls too, so both always give the same answer.
"""
import argparse
import sys

import pandas as pd

from .chips import CHIP_NAMES
from .decide import HIT_COST, HIT_MARGIN, MIN_GAIN_FREE
from .report import summary
from .selling import to_tenths
from .service import INSUFFICIENT_HISTORY, PRICE_UNAVAILABLE, advise, select_plan

POS_SHORT = {"Goalkeeper": "GK", "Defender": "DEF", "Midfielder": "MID", "Forward": "FWD"}
POS_ORDER = {"Goalkeeper": 0, "Defender": 1, "Midfielder": 2, "Forward": 3}


def m(tenths: int | None) -> str:
    return PRICE_UNAVAILABLE if tenths is None else f"£{tenths / 10:.1f}m"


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
        if pd.isna(r.projected_points_total):                 # no forecast: unknown, not 0
            sell = f"{m(selling[pid]):>7} sell" if selling[pid] is not None else f"{PRICE_UNAVAILABLE:<12}"
            print(f"  {POS_SHORT[r.position]:<3}  {r.web_name:<16} {r.team:<4} {sell}   {INSUFFICIENT_HISTORY}")
            continue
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
        print("     per gameweek: " + "  ".join(f"GW{g} {r[f'projected_gw_{j}']:.1f}" for j, g in enumerate(gws, 1))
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
    ap.add_argument("--free-transfers", type=int, default=None,
                    help="default: worked out from the team's transfer history (1 for a manual squad)")
    ap.add_argument("--chip", default=None, help="chip you plan to play: wildcard, freehit, bboost or 3xc")
    ap.add_argument("--details", action="store_true", help="show the full breakdown")
    a = ap.parse_args()

    try:
        squad_ids = [int(x) for x in a.squad.split(",")] if a.squad else None
        r = advise(team_id=a.team_id, squad_ids=squad_ids, bank_tenths=to_tenths(a.bank),
                   free_transfers=a.free_transfers, chip=a.chip)
    except ValueError as err:
        ap.error(str(err))

    print(f"\nFPL Transfer Advisor · {r.source}")
    print(f"Bank {m(r.bank_tenths)} · free transfers {r.free_transfers} ({r.free_transfers_source})"
          + (f" · chip {CHIP_NAMES[r.chosen_chip]}" if r.chosen_chip else ""))
    print()
    for line in r.timing_messages:
        print(f"  {line}")
    print()
    plan = select_plan(r)                                   # the default plan: the same as the dashboard shows
    with_hit = select_plan(r, include_hit=True) if len(plan.swaps) < len(r.decision.swaps) else None
    for line in summary(r.decision, r.gws[0], r.free_transfers, r.chosen_chip, r.chips_available,
                        plan.chip_messages, r.reasons, captain=plan.captain, vice=plan.vice_captain,
                        captain_with_hit=with_hit.captain if with_hit else None):
        print(line)
    for pid in r.no_forecast:
        print(f"  Note:      {r.candidates_by_id.loc[pid, 'web_name']}: {INSUFFICIENT_HISTORY.lower()} (no match in "
              f"the data yet), kept in your squad and not judged")
    if a.details:
        print_details(r.decision, r.candidates_by_id, r.ids, r.selling, r.gws, r.bench_by_gw)
    else:
        print("\n  (add --details for your squad, the best move in each position and where the points come from)")
    print()
    return 0


if __name__ == "__main__":
    import psycopg

    from ingestion.db import db_down_message
    try:
        sys.exit(main())
    except psycopg.OperationalError as err:       # the database is down: one clear line, not a traceback
        print(db_down_message(err), file=sys.stderr)
        sys.exit(2)
