"""
FPL selling price rule.

When a player's price has risen since you bought him, you only get half of the rise,
rounded down to the nearest £0.1m. When it has fallen, you get the current price.
Prices are in tenths of a million, like the FPL API (55 = £5.5m), so the maths is exact.
"""


def selling_price(purchase_tenths: int, now_tenths: int) -> int:
    if now_tenths <= purchase_tenths:
        return now_tenths
    return purchase_tenths + (now_tenths - purchase_tenths) // 2


def to_tenths(million: float) -> int:
    return round(million * 10)
