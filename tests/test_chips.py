"""Chip availability and Bench Boost advice, tested with a small made-up squad (no database, no network)."""
import pandas as pd

from advisor.chips import available_chips, bench_boost_advice, half_of

POSITIONS = ["Goalkeeper"] * 2 + ["Defender"] * 5 + ["Midfielder"] * 5 + ["Forward"] * 3
SQUAD = list(range(1, 16))


def squad_frame(bench_points_by_gw):
    """Starters project 5 a gameweek. The bench (GK 2, DEF 7, MID 12, FWD 15) gets the given points per player."""
    bench = {2, 7, 12, 15}
    rows = []
    for pid, pos in zip(SQUAD, POSITIONS):
        row = dict(player_id=pid, position=pos)
        for i, b in enumerate(bench_points_by_gw, 1):
            row[f"projected_gw_{i}"] = b if pid in bench else 5.0
        rows.append(row)
    return pd.DataFrame(rows).set_index("player_id")


def test_halves_of_the_season():
    assert half_of(1) == 1 and half_of(19) == 1
    assert half_of(20) == 2 and half_of(38) == 2


def test_chip_used_in_the_first_half_comes_back_in_the_second():
    used = [("bboost", 9), ("wildcard", 4)]
    assert available_chips(used, next_gw=14) == {"wildcard": False, "freehit": True, "bboost": False, "3xc": True}
    assert all(available_chips(used, next_gw=20).values())


def test_bench_boost_not_available():
    advice = bench_boost_advice(squad_frame([4, 4, 4]), SQUAD, [14, 15, 16], available=False)
    assert not advice.play_now and "already used" in advice.message


def test_play_now_when_the_bench_is_strong_this_week():
    advice = bench_boost_advice(squad_frame([4, 2, 2]), SQUAD, [14, 15, 16], available=True)   # bench 16 now
    assert advice.play_now
    assert advice.bench_by_gw[14] == 16


def test_wait_when_a_later_week_is_better():
    advice = bench_boost_advice(squad_frame([3.5, 2, 4.5]), SQUAD, [14, 15, 16], available=True)  # 14, 8, 18
    assert not advice.play_now and "GW16" in advice.message


def test_keep_when_the_bench_is_weak():
    advice = bench_boost_advice(squad_frame([2, 2, 2]), SQUAD, [14, 15, 16], available=True)     # 8 every week
    assert not advice.play_now and "Keep Bench Boost" in advice.message


def test_last_chance_before_it_expires():
    advice = bench_boost_advice(squad_frame([1, 5, 5]), SQUAD, [19, 20, 21], available=True)     # GW19 = last
    assert advice.play_now and "expires" in advice.message
    assert set(advice.bench_by_gw) == {19}                    # GW20 and GW21 belong to the next half


def test_only_one_chip_per_gameweek():
    advice = bench_boost_advice(squad_frame([5, 5, 5]), SQUAD, [14, 15, 16], available=True,
                                other_chip_this_week="wildcard")
    assert not advice.play_now and "one chip per gameweek" in advice.message


def test_no_waiting_for_a_tiny_gain():
    advice = bench_boost_advice(squad_frame([3.75, 2, 3.8]), SQUAD, [14, 15, 16], available=True)  # 15.0 now, 15.2 later
    assert advice.play_now and "no reason to wait" in advice.message
