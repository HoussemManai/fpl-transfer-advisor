"""
The short recommendation shown to the user first: what to do, in a few lines.
The long breakdown (squad, best move per position, where the points come from) is printed only with --details.
"""
from .chips import CHIP_NAMES
from .decide import HIT_COST, HIT_MARGIN, MAX_SAVED_TRANSFERS, MIN_GAIN_FREE, UNLIMITED_CHIPS, Decision


def summary(d: Decision, next_gw: int, free_transfers: int, chip: str | None,
            chips_available: dict | None, chip_messages=None, reasons: dict | None = None) -> list:
    """reasons: incoming player id -> one short 'why' line (where his points come from, next opponents)."""
    reasons = reasons or {}
    unlimited = (chip or "").lower() in UNLIMITED_CHIPS     # Wildcard / Free Hit: saved transfers are kept as they are
    lines = [f"RECOMMENDATION FOR THE GW{next_gw} DEADLINE"]
    free_swaps = [s for s in d.swaps if s.cost == 0]
    hit_swaps = [s for s in d.swaps if s.cost > 0]

    if chip in ("wildcard", "freehit"):
        lines.append(f"  {CHIP_NAMES[chip]}: make these {len(d.swaps)} changes, no hit cost:")
        lines += [f"    {s.out_name} → {s.in_name}  (+{s.gain:.1f})" for s in d.swaps] or ["    none needed"]
        # the chip week keeps the saved transfers as they are: no +1, nothing used
        lines.append(f"  Saved:     your {free_transfers} saved transfer{'s' if free_transfers != 1 else ''} "
                     f"stay as they are for next week (a {CHIP_NAMES[chip]} week doesn't add or use any).")
    elif d.verdict == "TRANSFER":
        for s in free_swaps:
            lines.append(f"  Transfer:  {s.out_name} → {s.in_name}  "
                         f"(free transfer, +{s.gain:.1f} pts over the next 3 gameweeks)")
            if s.in_id in reasons:
                lines.append(f"             why: {reasons[s.in_id]}")
        for s in hit_swaps:
            label = "Optional:" if free_swaps else "Transfer:"
            lines.append(f"  {label}  {s.out_name} → {s.in_name}  "
                         f"(costs a -{HIT_COST} hit, net {s.net:+.1f})" + ("  only if you accept a hit" if free_swaps else ""))
            if s.in_id in reasons:
                lines.append(f"             why: {reasons[s.in_id]}")
        if free_transfers >= MAX_SAVED_TRANSFERS and not unlimited:
            lines.append(f"  Why now:   you have {MAX_SAVED_TRANSFERS} saved transfers, the most you can keep, "
                         f"so not using one would waste it.")
        unused = free_transfers - len(free_swaps)
        if unused > 0 and not unlimited:
            nxt = min(unused + 1, MAX_SAVED_TRANSFERS)
            why = (f" The next best move, {d.best_rejected.out_name} → {d.best_rejected.in_name}, gains only "
                   f"+{d.best_rejected.gain:.1f} (less than {MIN_GAIN_FREE})." if d.best_rejected else "")
            lines.append(f"  Saved:     using {len(free_swaps)} of your {free_transfers} free transfers, keep the other "
                         f"{unused} ({nxt} next week).{why}")
    elif d.verdict == "ROLL":
        nxt = min(free_transfers + 1, MAX_SAVED_TRANSFERS)       # (a Wildcard / Free Hit week is handled above)
        best = (f" The best option was {d.best_rejected.out_name} → {d.best_rejected.in_name}, "
                f"+{d.best_rejected.gain:.1f}, less than {MIN_GAIN_FREE}." if d.best_rejected else "")
        lines.append(f"  Transfer:  none. Save your free transfer, you will have {nxt} next week.{best}")
    else:
        best = (f" The best option was {d.best_rejected.out_name} → {d.best_rejected.in_name}, "
                f"+{d.best_rejected.gain:.1f}." if d.best_rejected else "")
        lines.append(f"  Transfer:  none. No move gains the {HIT_COST + HIT_MARGIN} points needed "
                     f"to justify a -{HIT_COST} hit.{best}")

    lines.append(f"  Captain:   {d.captain}")
    if isinstance(chip_messages, str):
        chip_messages = [chip_messages]
    for i, msg in enumerate(chip_messages or []):      # the chip to play now (if any) comes first
        lines.append(f"  {'Chips:' if i == 0 else '':<10} {msg}")
    if chips_available is not None:
        left = [CHIP_NAMES[c] for c, ok in chips_available.items() if ok]
        lines.append(f"  Chips left this half: {', '.join(left) if left else 'none'}")
    return lines
