"""
The decision rule, tested on a small made-up player list (no database).

Squad: 2 GK, 5 DEF, 5 MID, 3 FWD, every player projects 10 points unless a test changes it.
Outside the squad: one candidate per position, projecting 10 points, unless a test changes it.
"""
import pandas as pd
import pytest

from advisor.decide import best_xi, decide

POSITIONS = ["Goalkeeper"] * 2 + ["Defender"] * 5 + ["Midfielder"] * 5 + ["Forward"] * 3
SQUAD = list(range(1, 16))
CLUBS = ["C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "C9", "C10", "C11", "C12", "C13", "C14", "C15"]


def make(changes=None, extra=None):
    rows = [dict(player_id=pid, web_name=f"P{pid}", position=pos, team=club, price=5.0,
                 status="a", news=None, projected_points_total=10.0, projected_gw_1=3.0)
            for pid, pos, club in zip(SQUAD, POSITIONS, CLUBS)]
    rows += [dict(player_id=100 + i, web_name=f"Out{i}", position=pos, team=f"X{i}", price=5.0,
                  status="a", news=None, projected_points_total=10.0, projected_gw_1=3.0)
             for i, pos in enumerate(["Goalkeeper", "Defender", "Midfielder", "Forward"])]
    df = pd.DataFrame(rows + (extra or [])).set_index("player_id")
    for pid, values in (changes or {}).items():
        for col, v in values.items():
            df.loc[pid, col] = v
    return df.reset_index()


SELL = {pid: 50 for pid in SQUAD}


def test_big_gain_with_a_free_transfer_is_made():
    c = make({103: {"projected_points_total": 14.0}})          # forward outside the squad: +4
    d = decide(c, SQUAD, SELL, 0, free_transfers=1)
    assert d.verdict == "TRANSFER"
    assert d.swaps[0].in_id == 103 and d.swaps[0].cost == 0


def test_small_gain_rolls_the_transfer():
    c = make({103: {"projected_points_total": 11.0}})          # +1, below the 1.5 minimum
    d = decide(c, SQUAD, SELL, 0, free_transfers=1)
    assert d.verdict == "ROLL"
    assert d.best_rejected.gain == pytest.approx(1.0)


def test_with_five_saved_a_small_gain_is_taken():
    c = make({103: {"projected_points_total": 11.0}})          # +1, but a 6th transfer would be lost
    d = decide(c, SQUAD, SELL, 0, free_transfers=5)
    assert d.verdict == "TRANSFER"


def test_no_free_transfer_needs_more_than_the_hit():
    small = decide(make({103: {"projected_points_total": 14.0}}), SQUAD, SELL, 0, free_transfers=0)
    big = decide(make({103: {"projected_points_total": 16.5}}), SQUAD, SELL, 0, free_transfers=0)
    assert small.verdict == "KEEP"                              # +4 is less than the hit + 2-point margin
    assert big.verdict == "TRANSFER" and big.swaps[0].cost == 4


def test_budget_is_respected():
    c = make({103: {"projected_points_total": 20.0, "price": 6.0}})
    assert decide(c, SQUAD, SELL, bank_tenths=5, free_transfers=1).verdict == "ROLL"      # 5.0 + 0.5 < 6.0
    assert decide(c, SQUAD, SELL, bank_tenths=10, free_transfers=1).verdict == "TRANSFER"  # 5.0 + 1.0 = 6.0


def test_three_per_club_limit():
    # three squad players from club C1, and a great midfielder from C1 outside the squad
    c = make({2: {"team": "C1"}, 3: {"team": "C1"}},
             extra=[dict(player_id=200, web_name="Star", position="Midfielder", team="C1", price=5.0,
                         status="a", news=None, projected_points_total=20.0, projected_gw_1=6.0)])
    d = decide(c, SQUAD, SELL, 0, free_transfers=1)
    assert all(s.in_id != 200 for s in d.swaps)                 # a 4th C1 player is not allowed


def test_injured_player_is_replaced_first():
    c = make({13: {"projected_points_total": 0.0, "status": "i", "news": "Knee injury"},
              103: {"projected_points_total": 12.0}})
    d = decide(c, SQUAD, SELL, 0, free_transfers=1)
    assert d.swaps[0].out_id == 13 and d.swaps[0].vs_empty_slot


def test_two_free_transfers_update_the_bank():
    c = make({101: {"projected_points_total": 14.0, "price": 5.5},
              103: {"projected_points_total": 14.0, "price": 5.5}})
    d = decide(c, SQUAD, SELL, bank_tenths=10, free_transfers=2)
    assert len(d.swaps) == 2
    assert d.bank_after_tenths == 0                             # 1.0 - 0.5 - 0.5


def test_wildcard_has_no_hit_cost():
    c = make({101: {"projected_points_total": 11.0}, 103: {"projected_points_total": 11.0}})
    d = decide(c, SQUAD, SELL, 0, free_transfers=0, chip="wildcard")
    assert d.verdict == "TRANSFER" and all(s.cost == 0 for s in d.swaps)


def test_unknown_player_is_a_clear_error():
    with pytest.raises(ValueError):
        decide(make(), SQUAD[:-1] + [999], SELL, 0, free_transfers=1)


def test_bench_upgrade_counts_little():
    # starting GK projects 12, backup 5; a 11-point keeper would only sit on the bench
    c = make({1: {"projected_points_total": 12.0}, 2: {"projected_points_total": 5.0},
              100: {"projected_points_total": 11.0}})
    d = decide(c, SQUAD, SELL, 0, free_transfers=1)
    assert d.verdict == "ROLL"                                  # raw +6, but only 15% of it counts (+0.9)
    assert d.best_per_position["Goalkeeper"].gain == pytest.approx(0.9)


def test_each_gameweek_gets_its_own_xi():
    # a defender with one big week (9 points next week, nothing after): his 3-week total (9) is below every
    # squad defender (10), so with one XI for all 3 weeks he would only sit on the bench. But a manager picks
    # a new XI every week: next week he starts instead of a defender projecting 3, the week after he sits out.
    c = make({101: {"projected_points_total": 9.0, "projected_gw_1": 9.0}})
    d = decide(c, SQUAD, SELL, 0, free_transfers=1)
    assert d.verdict == "TRANSFER" and d.swaps[0].in_id == 101
    # +6 next week as a starter (9 instead of 3), minus the bench share of the 7 points the sold defender
    # had in the later weeks: 6 - 0.15 x 7 = 4.95
    assert d.swaps[0].gain == pytest.approx(4.95)


def test_best_xi_keeps_a_legal_formation():
    pos = pd.Series(dict(zip(SQUAD, POSITIONS)))
    pts = pd.Series({p: {"Goalkeeper": 5, "Defender": 20, "Midfielder": 15, "Forward": 1}[pos[p]] for p in SQUAD})
    xi = best_xi(pts, pos)
    shape = pos[xi].value_counts().to_dict()
    assert len(xi) == 11
    assert shape == {"Goalkeeper": 1, "Defender": 5, "Midfielder": 4, "Forward": 1}   # 1 forward minimum


def test_best_move_is_shown_for_each_position():
    c = make({101: {"projected_points_total": 13.0}, 102: {"projected_points_total": 12.0}})
    d = decide(c, SQUAD, SELL, 0, free_transfers=1)
    assert d.swaps[0].in_id == 101                              # the defender wins: +3 vs +2
    assert d.best_per_position["Midfielder"].in_id == 102


def test_free_hit_only_counts_the_next_gameweek():
    # two forwards outside the squad: 103 is great over 3 weeks but blanks next week, 104 is the one-week pick
    c = make({103: {"projected_points_total": 20.0, "projected_gw_1": 0.0}},
             extra=[dict(player_id=104, web_name="OneWeek", position="Forward", team="X9", price=5.0, status="a",
                         news=None, projected_points_total=9.0, projected_gw_1=8.0)])
    normal = decide(c, SQUAD, SELL, 0, free_transfers=1)
    free_hit = decide(c, SQUAD, SELL, 0, free_transfers=1, chip="freehit")
    assert normal.swaps[0].in_id == 103                      # normal week: the 3-week view wins
    assert 104 in [s.in_id for s in free_hit.swaps]          # Free Hit: only next week matters
    assert 103 not in [s.in_id for s in free_hit.swaps]


def test_bench_boost_counts_the_bench_fully_next_week():
    # a backup goalkeeper upgrade: worth little normally, fully worth it in a Bench Boost week
    # (the starter is better next week, 7 against 6, so the new keeper would stay on the bench)
    c = make({1: {"projected_points_total": 10.0, "projected_gw_1": 7.0},
              2: {"projected_points_total": 3.0, "projected_gw_1": 0.0},
              100: {"projected_points_total": 6.0, "projected_gw_1": 6.0}})
    normal = decide(c, SQUAD, SELL, 0, free_transfers=1)
    boost = decide(c, SQUAD, SELL, 0, free_transfers=1, chip="bboost")
    assert normal.verdict == "ROLL"                          # 0.15 x 3 points: below the 1.5 threshold
    assert boost.verdict == "TRANSFER" and boost.swaps[0].in_id == 100


def test_bench_boost_finds_a_move_outside_the_top_five():
    # five goalkeepers are better over 3 weeks; a sixth has the big fixture in the Bench Boost week
    c = make({1: {"projected_points_total": 10.0, "projected_gw_1": 3.0},
              2: {"projected_points_total": 3.0, "projected_gw_1": 0.0},
              100: {"projected_points_total": 0.0, "projected_gw_1": 0.0}},
             extra=[dict(player_id=200 + i, web_name=f"Steady{i}", position="Goalkeeper", team=f"G{i}", price=5.0,
                         status="a", news=None, projected_points_total=12.0, projected_gw_1=0.5) for i in range(5)]
             + [dict(player_id=210, web_name="OneBigWeek", position="Goalkeeper", team="G9", price=4.5,
                     status="a", news=None, projected_points_total=8.0, projected_gw_1=7.0)])
    boost = decide(c, SQUAD, SELL, 0, free_transfers=1, chip="bboost")
    assert boost.swaps[0].in_id == 210                        # 6th by 3-week points, best for the boost week
