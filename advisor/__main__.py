"""
Get a transfer verdict for one squad.

    python -m advisor verdict --team-id 1234567                 # squad, bank and prices from the FPL API
    python -m advisor verdict --team-id 1234567 --free-transfers 2
    python -m advisor verdict --squad 1,2,3,...,15 --bank 1.5   # manual fallback: 15 player ids
    options: --chip wildcard|freehit|bboost|3xc

The FPL API does not tell us how many free transfers a manager has saved, so it is an input (default 1).
"""
import argparse
import sys
from datetime import datetime, timezone
from decimal import Decimal

import pandas as pd

from ingestion.db import connect

from .decide import HIT_COST, HIT_MARGIN, MIN_GAIN_FREE, decide
from .fpl_api import fetch_squad
from .selling import selling_price, to_tenths
from .timing import load_timing, messages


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


POS_SHORT = {"Goalkeeper": "GK", "Defender": "DEF", "Midfielder": "MID", "Forward": "FWD"}
POS_ORDER = {"Goalkeeper": 0, "Defender": 1, "Midfielder": 2, "Forward": 3}


def m(tenths: int) -> str:
    return f"£{tenths / 10:.1f}m"


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m advisor verdict")
    ap.add_argument("command", choices=["verdict"])
    ap.add_argument("--team-id", type=int)
    ap.add_argument("--squad", help="manual: 15 comma-separated player ids")
    ap.add_argument("--bank", type=float, default=0.0, help="manual: money in the bank in £m")
    ap.add_argument("--free-transfers", type=int, default=1)
    ap.add_argument("--chip", default=None)
    a = ap.parse_args()

    cands = load_candidates()
    by_id = cands.set_index("player_id")
    start_price = {pid: to_tenths(r.price - r.price_change_since_start) for pid, r in by_id.iterrows()}

    if a.team_id:
        try:
            squad = fetch_squad(a.team_id)
        except ValueError as err:
            ap.error(str(err))
        # the chip in the API is the one played in the LAST gameweek: it says nothing about the next one
        ids, bank, chip = squad.player_ids, squad.bank_tenths, a.chip
        past_chip = squad.active_chip
        # price paid: from the transfer history, or the season-start price for players owned since the start
        paid = dict(squad.purchase_tenths)
        source = f"team id (squad of GW{squad.gameweek})"
        if past_chip:
            source += f" · {past_chip} was played in GW{squad.gameweek}"
            if past_chip == "freehit":
                source += " (this is the temporary Free Hit squad, your normal squad comes back next gameweek)"
    elif a.squad:
        past_chip = None
        ids = [int(x) for x in a.squad.split(",")]
        bank, chip = to_tenths(a.bank), a.chip
        paid = {}                                               # assumption: bought at the season-start price
        source = "manual squad (purchase price assumed = season-start price)"
    else:
        ap.error("give --team-id or --squad")
    missing = [pid for pid in ids if pid not in by_id.index]
    if missing:
        ap.error(f"unknown player ids: {missing}")
    paid = {pid: paid.get(pid, start_price[pid]) for pid in ids}

    selling = {pid: selling_price(paid[pid], to_tenths(by_id.loc[pid, "price"])) for pid in ids}
    try:
        d = decide(cands, ids, selling, bank, a.free_transfers, chip)
    except ValueError as err:
        ap.error(str(err))

    gws = [int(by_id[f"gw_{i}"].dropna().iloc[0]) for i in (1, 2, 3)]
    print(f"\nFPL Transfer Advisor · {source}")
    print(f"Projections for GW{gws[0]}–GW{gws[2]} · bank {m(bank)} · free transfers {a.free_transfers}"
          + (f" · chip {chip}" if chip else ""))
    now = datetime.now(timezone.utc)
    with connect() as conn:
        timing = load_timing(conn, now)
    print()
    for line in messages(timing, now, projected_from_gw=gws[0]):
        print(f"  {line}")
    print("\nYour squad (projected points, next 3 gameweeks; bench = not in your best XI):")
    sq = by_id.loc[ids].assign(order=lambda d: d.position.map(POS_ORDER))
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

    print(f"\nVERDICT: {d.verdict} — {d.reason}")
    for i, s in enumerate(d.swaps, 1):
        r = by_id.loc[s.in_id]
        if s.cost and any(x.cost == 0 for x in d.swaps):
            print(f"\n  Optional extra transfer: only if you accept a -{s.cost} hit")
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
    print(f"\nCaptain pick for GW{gws[0]}{' (after the transfers)' if d.swaps else ''}: {d.captain}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
