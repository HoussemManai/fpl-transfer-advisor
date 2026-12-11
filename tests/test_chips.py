"""Chip availability and Bench Boost advice, tested with a small made-up squad (no database, no network)."""
import pandas as pd

from advisor.chips import (ChipAdvice, available_chips, bench_boost_advice, free_hit_advice, half_of, plan_chips,
                          triple_captain_advice, wildcard_advice)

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
    # GW19, the last gameweek of the half: a weak bench on its own says "keep", but it is the last chance,
    # so plan_chips (use it or lose it) plays it
    advice = bench_boost_advice(squad_frame([1, 5, 5]), SQUAD, [19, 20, 21], available=True)     # GW19 = last
    assert set(advice.bench_by_gw) == {19}                    # GW20 and GW21 belong to the next half
    plan = plan_chips([ChipAdvice("bboost", advice.play_now, advice.bench_by_gw[19], advice.message)], next_gw=19)
    assert plan[0].play_now and "expire" in plan[0].message


def test_last_gameweek_the_most_valuable_chip_wins():
    # GW19 with Bench Boost (+6) and Triple Captain (+8) left: only one can be played, the other expires
    plan = plan_chips([ChipAdvice("bboost", True, 6.0, "bb"), ChipAdvice("3xc", False, 8.0, "tc")], next_gw=19)
    assert plan[0].chip == "3xc" and plan[0].play_now
    assert plan[1].chip == "bboost" and not plan[1].play_now and "expires unused" in plan[1].message


def test_only_one_chip_per_gameweek():
    advice = bench_boost_advice(squad_frame([5, 5, 5]), SQUAD, [14, 15, 16], available=True,
                                other_chip_this_week="wildcard")
    assert not advice.play_now and "one chip per gameweek" in advice.message


def test_no_waiting_for_a_tiny_gain():
    advice = bench_boost_advice(squad_frame([3.75, 2, 3.8]), SQUAD, [14, 15, 16], available=True)  # 15.0 now, 15.2 later
    assert advice.play_now and "no reason to wait" in advice.message



def points_frame(by_gw, star_by_gw=None, zero_players_by_gw=None):
    """Every player projects by_gw[i] in gameweek i; player 13 (a forward) projects star_by_gw[i];
    the first zero_players_by_gw[i] players project 0 (no match or injured)."""
    rows = []
    for pid, pos in zip(SQUAD, POSITIONS):
        row = dict(player_id=pid, position=pos, web_name=f"P{pid}")
        for i, base in enumerate(by_gw, 1):
            value = star_by_gw[i - 1] if (star_by_gw and pid == 13) else base
            if zero_players_by_gw and pid <= zero_players_by_gw[i - 1]:
                value = 0.0
            row[f"projected_gw_{i}"] = value
        rows.append(row)
    return pd.DataFrame(rows).set_index("player_id")


def test_triple_captain_now_when_the_captain_projects_big():
    advice = triple_captain_advice(points_frame([3, 3, 3], star_by_gw=[11, 6, 6]), SQUAD, [14, 15, 16])
    assert advice.play_now and "P13" in advice.message and advice.value == 11


def test_triple_captain_waits_for_a_bigger_week():
    advice = triple_captain_advice(points_frame([3, 3, 3], star_by_gw=[7, 6, 12]), SQUAD, [14, 15, 16])
    assert not advice.play_now and "GW16" in advice.message


def test_triple_captain_kept_for_a_normal_week():
    advice = triple_captain_advice(points_frame([3, 3, 3], star_by_gw=[6, 6, 6]), SQUAD, [14, 15, 16])
    assert not advice.play_now and "Keep Triple Captain" in advice.message


def test_free_hit_when_too_few_players_play():
    advice = free_hit_advice(points_frame([3, 3, 3], zero_players_by_gw=[6, 0, 0]), SQUAD, [14, 15, 16])
    assert advice.play_now and "only 9 of your 15" in advice.message


def test_free_hit_kept_for_a_later_blank():
    advice = free_hit_advice(points_frame([3, 3, 3], zero_players_by_gw=[0, 0, 7]), SQUAD, [14, 15, 16])
    assert not advice.play_now and "GW16" in advice.message


def test_wildcard_only_for_a_big_gain():
    assert wildcard_advice(15.0).play_now
    assert not wildcard_advice(5.0).play_now


def test_only_the_most_valuable_chip_is_played():
    plan = plan_chips([ChipAdvice("bboost", True, 14.0, "bb"), ChipAdvice("3xc", True, 10.0, "tc")], next_gw=14)
    assert plan[0].chip == "bboost" and plan[0].play_now
    assert not plan[1].play_now and "only one chip per gameweek" in plan[1].message


def test_use_it_or_lose_it_near_the_deadline():
    # GW18: two chips left and two gameweeks (18 and 19) before they expire -> one must be played now
    plan = plan_chips([ChipAdvice("bboost", False, 8.0, "bb"), ChipAdvice("3xc", False, 6.0, "tc")], next_gw=18)
    assert plan[0].chip == "bboost" and plan[0].play_now and "expire" in plan[0].message
    assert not plan[1].play_now


def test_nothing_forced_with_enough_weeks_left():
    plan = plan_chips([ChipAdvice("bboost", False, 8.0, "bb"), ChipAdvice("3xc", False, 6.0, "tc")], next_gw=14)
    assert not any(a.play_now for a in plan)
