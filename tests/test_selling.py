"""FPL selling price: you keep half of any rise (rounded down), you take the full drop."""
from advisor.selling import selling_price, to_tenths


def test_rise_is_split_and_rounded_down():
    assert selling_price(70, 73) == 71      # bought 7.0, now 7.3 -> sell 7.1 (0.3 rise, keep 0.1)
    assert selling_price(70, 74) == 72      # 0.4 rise -> keep 0.2


def test_small_rise_gives_nothing():
    assert selling_price(70, 71) == 70      # 0.1 rise -> keep 0


def test_drop_is_taken_in_full():
    assert selling_price(70, 67) == 67


def test_no_change():
    assert selling_price(55, 55) == 55


def test_to_tenths_avoids_float_errors():
    assert to_tenths(7.3) == 73
    assert to_tenths(0.1 + 0.2) == 3
