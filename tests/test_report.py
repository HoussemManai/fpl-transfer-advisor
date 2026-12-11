"""The short recommendation text: one clear line per decision."""
import pytest

from advisor.decide import Decision, Swap
from advisor.report import summary


def swap(out_name, in_name, gain, cost=0):
    return Swap(1, out_name, "a", "", 5.0, True, 50, 2, in_name, "X", "Defender", 50, 5.0 + gain, gain, cost)


def text(d, free_transfers=1, chip=None, chips=None, bb=None):
    return "\n".join(summary(d, 14, free_transfers, chip, chips, bb))


def test_transfer_with_an_optional_hit():
    d = Decision("TRANSFER", "", [swap("A", "B", 9.0), swap("C", "D", 7.0, cost=4)], captain="Cap")
    t = text(d)
    assert "Transfer:  A → B  (free transfer, +9.0" in t
    assert "Optional:  C → D  (costs a -4 hit, net +3.0)" in t
    assert "Captain:   Cap" in t


def test_roll_says_how_many_transfers_next_week():
    d = Decision("ROLL", "", [], best_rejected=swap("A", "B", 0.8), captain="Cap")
    t = text(d, free_transfers=2)
    assert "Save your free transfer, you will have 3 next week" in t
    assert "A → B, +0.8, less than 1.5" in t


def test_keep_explains_the_hit():
    d = Decision("KEEP", "", [], best_rejected=swap("A", "B", 5.0, cost=4), captain="Cap")
    assert "No move gains the 6 points needed to justify a -4 hit" in text(d, free_transfers=0)


def test_five_saved_transfers_explains_why_now():
    d = Decision("TRANSFER", "", [swap("A", "B", 2.0)], captain="Cap")
    assert "the most you can keep" in text(d, free_transfers=5)


def test_chips_left_are_listed():
    d = Decision("ROLL", "", [], captain="Cap")
    chips = {"wildcard": False, "freehit": True, "bboost": True, "3xc": False}
    assert "Chips left this half: Free Hit, Bench Boost" in text(d, chips=chips, bb="Keep Bench Boost")



def test_unused_free_transfers_are_saved_with_the_reason():
    d = Decision("TRANSFER", "", [swap("Rogers", "Gibbs-White", 7.0)], best_rejected=swap("A", "B", 0.9),
                 captain="Cap")
    t = text(d, free_transfers=3)
    assert "using 1 of your 3 free transfers, keep the other 2 (3 next week)" in t
    assert "A → B, gains only +0.9 (less than 1.5)" in t


def test_all_free_transfers_used_says_nothing_about_saving():
    d = Decision("TRANSFER", "", [swap("A", "B", 9.0)], captain="Cap")
    assert "Saved:" not in text(d, free_transfers=1)


@pytest.mark.parametrize("chip", ["bboost", "3xc"])
def test_bench_boost_or_triple_captain_week_still_says_how_many_transfers_to_keep(chip):
    d = Decision("TRANSFER", "", [swap("A", "B", 9.0)], captain="Cap")
    assert "using 1 of your 3 free transfers, keep the other 2 (3 next week)" in text(d, free_transfers=3, chip=chip)


def test_wildcard_with_five_saved_transfers_wastes_nothing():
    d = Decision("TRANSFER", "", [swap("A", "B", 9.0)], captain="Cap")
    t = text(d, free_transfers=5, chip="wildcard")
    assert "would waste it" not in t and "using 1 of" not in t
    assert "you keep your 5 saved transfers for next week (a Wildcard week doesn't add or use any)" in t


def test_wildcard_or_free_hit_with_no_change_keeps_the_same_count():
    d = Decision("ROLL", "", [], best_rejected=swap("A", "B", 0.6), captain="Cap")
    for chip in ("wildcard", "freehit"):
        t = text(d, free_transfers=2, chip=chip)
        assert "none needed" in t and "you keep your 2 saved transfers for next week" in t
        assert "you will have 3" not in t
        assert "you keep your 1 saved transfer for next week" in text(d, free_transfers=1, chip=chip)
    assert "you will have 3 next week" in text(d, free_transfers=2)        # a normal week adds one
