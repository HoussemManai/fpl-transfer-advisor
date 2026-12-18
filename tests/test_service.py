"""
advise(): the one function the command line and the Streamlit app both call.

No database and no network: the gold table, the fixtures, the freshness query and the FPL API are replaced
with small made-up stand-ins (monkeypatch). The squad is 2 GK, 5 DEF, 5 MID, 3 FWD, each projecting
10 points over 3 gameweeks; one forward outside the squad projects 14, so the advice is to bring him in.
"""
from datetime import datetime, timezone

import pandas as pd
import pytest

from advisor import service
from advisor.fpl_api import Squad
from advisor.timing import timing_from

POSITIONS = ["Goalkeeper"] * 2 + ["Defender"] * 5 + ["Midfielder"] * 5 + ["Forward"] * 3
SQUAD = list(range(1, 16))
STAR = 103                                    # the forward to bring in
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)


def player(pid, pos, team, total=10.0):
    return dict(player_id=pid, web_name=f"P{pid}", position=pos, team=team, price=5.0, price_change_since_start=0.0,
                status="a", news=None, losing_minutes=False, points_last_3=6,
                projected_points_total=total, projected_gw_1=total / 3, projected_gw_2=total / 3,
                projected_gw_3=total / 3, gw_1=15, gw_2=16, gw_3=17,
                pts_goals=total / 2, pts_assists=total / 5, pts_clean_sheet=0.0, pts_defcon=0.0,
                pts_bonus=total / 10, pts_appearance=2.0, pts_saves=0.0, pts_deductions=0.0)


def candidates():
    rows = [player(pid, pos, f"C{pid}") for pid, pos in zip(SQUAD, POSITIONS)]
    rows.append(player(STAR, "Forward", "XFW", total=14.0))
    return pd.DataFrame(rows)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    deadlines = [(gw, datetime(2026, 12, 12 + 7 * (gw - 15), 13, 30, tzinfo=timezone.utc), gw < 15)
                 for gw in range(14, 18)]
    monkeypatch.setattr(service, "load_candidates", candidates)
    monkeypatch.setattr(service, "load_fixtures", lambda gws: {("XFW", 15): ["ARS (H)"]})
    monkeypatch.setattr(service, "load_freshness", lambda now: timing_from(deadlines, now, NOW))

    def no_network(team_id):
        raise AssertionError("the FPL API must not be called for a manual squad")
    monkeypatch.setattr(service, "fetch_squad", no_network)
    monkeypatch.setattr(service, "load_catalogue", catalogue)


NEWBIE = 201                                  # a midfielder FPL lists but who has no match in the data yet
NO_PRICE = 202                                # a defender FPL lists whose first price hasn't arrived either


def catalogue(ids):
    """The player catalogue (gold.dim_player + latest price): knows NEWBIE, not 999."""
    rows = [dict(player_id=NEWBIE, web_name="Newbie", position="Midfielder", team="CNEW", price=4.5,
                 price_change_since_start=0.0, status="a", news=None),
            dict(player_id=NO_PRICE, web_name="Unpriced", position="Defender", team="CNP", price=None,
                 price_change_since_start=None, status="a", news=None)]
    return pd.DataFrame([r for r in rows if r["player_id"] in ids],
                        columns=["player_id", "web_name", "position", "team", "price", "price_change_since_start",
                                 "status", "news"])


def test_manual_squad_gets_a_transfer_with_its_reason():
    r = service.advise(squad_ids=SQUAD, bank_tenths=15, free_transfers=1, now=NOW)
    assert r.decision.verdict == "TRANSFER"
    assert r.decision.swaps[0].in_id == STAR
    assert r.gws == [15, 16, 17] and r.bank_tenths == 15
    assert r.chips_available is None                          # unknown for a manual squad
    assert "ARS (H) 4.7" in r.reasons[STAR]                  # the opponent, home or away, and that week's points
    assert any("GW15" in line for line in r.timing_messages)
    assert r.selling[1] == 50                                 # no price change: sells for what it cost


def test_team_id_uses_the_api_squad_and_its_chips(monkeypatch):
    squad = Squad(gameweek=14, player_ids=SQUAD, bank_tenths=3, purchase_tenths={}, active_chip=None,
                  chips_used=[("bboost", 10)])
    monkeypatch.setattr(service, "fetch_squad", lambda team_id: squad)
    r = service.advise(team_id=123, now=NOW)
    assert r.bank_tenths == 3 and r.source.startswith("team id")
    assert r.free_transfers == 1 and r.free_transfers_source.startswith("assumed")   # no history in this squad
    assert r.chips_available["bboost"] is False and r.chips_available["3xc"] is True


def test_free_transfers_come_from_the_history_unless_given(monkeypatch):
    squad = Squad(gameweek=14, player_ids=SQUAD, bank_tenths=0, purchase_tenths={}, active_chip=None,
                  chips_used=[], free_transfers=3)
    monkeypatch.setattr(service, "fetch_squad", lambda team_id: squad)
    r = service.advise(team_id=123, now=NOW)
    assert r.free_transfers == 3 and r.free_transfers_source == "from your transfer history"
    r = service.advise(team_id=123, free_transfers=1, now=NOW)                        # the manager knows better
    assert r.free_transfers == 1 and r.free_transfers_source == "given"


def test_already_used_chip_is_refused(monkeypatch):
    squad = Squad(gameweek=14, player_ids=SQUAD, bank_tenths=0, purchase_tenths={}, active_chip=None,
                  chips_used=[("bboost", 10)])
    monkeypatch.setattr(service, "fetch_squad", lambda team_id: squad)
    with pytest.raises(ValueError, match="already played Bench Boost"):
        service.advise(team_id=123, chip="bboost", now=NOW)


@pytest.mark.parametrize("empty", ["", "  ", None])
def test_an_empty_chip_from_a_form_means_no_chip(empty):
    r = service.advise(squad_ids=SQUAD, chip=empty, now=NOW)
    assert r.chosen_chip is None


@pytest.mark.parametrize("kwargs, message", [
    (dict(squad_ids=SQUAD[:-1] + [999]), "unknown player ids: \\[999\\]"),
    (dict(squad_ids=SQUAD[:3]), "15 different players"),
    (dict(squad_ids=SQUAD, chip="turbo"), "unknown chip"),
    (dict(), "team id or a squad"),
    (dict(squad_ids=SQUAD, free_transfers=7), "between 0 and 5"),
])
def test_bad_input_raises_a_clear_value_error(kwargs, message):
    with pytest.raises(ValueError, match=message):
        service.advise(now=NOW, **kwargs)


def test_lineup_for_the_next_gameweek():
    r = service.advise(squad_ids=SQUAD, now=NOW)
    assert len(r.lineup_xi) == 11 and len(r.lineup_bench) == 4
    assert set(r.lineup_xi) | set(r.lineup_bench) == set(r.squad_after)
    assert STAR in r.lineup_xi                                      # the new forward starts
    pos = r.candidates_by_id.loc[r.lineup_bench, "position"].tolist()
    assert pos[0] == "Goalkeeper"                                   # FPL: the bench goalkeeper comes first
    assert r.vice_captain is not None and r.vice_captain != r.decision.captain


def test_sample_squad_is_a_legal_squad():
    from advisor.decide import check_squad
    ids, bank = service.sample_squad(candidates())
    check_squad(candidates().set_index("player_id"), ids)          # raises if the shape or club limit is wrong
    assert bank >= 0 and ids == service.sample_squad(candidates())[0]   # within £100m, and deterministic


def test_vice_captain_is_never_the_captain_on_a_tie():
    by_id = candidates().set_index("player_id")                     # every squad player projects the same
    xi, bench, vice = service.next_gw_lineup(by_id, SQUAD, captain="P1")
    assert vice != "P1"



def two_good_buys():
    """A midfielder worth a free transfer (+10) and a forward worth a -4 hit on top (+7, net +3)."""
    rows = candidates()
    extra = pd.DataFrame([player(104, "Midfielder", "XMD", total=20.0)])
    rows = pd.concat([rows, extra], ignore_index=True)
    return rows.assign(projected_points_total=rows.projected_points_total.where(rows.player_id != STAR, 17.0))


def test_the_free_plan_is_the_default_and_the_hit_is_opt_in(monkeypatch):
    monkeypatch.setattr(service, "load_candidates", two_good_buys)
    r = service.advise(squad_ids=SQUAD, free_transfers=1, now=NOW)
    assert [s.cost for s in r.decision.swaps] == [0, 4]               # a free move and an optional hit
    free, both = service.select_plan(r), service.select_plan(r, include_hit=True)
    assert [s.in_id for s in free.swaps] == [104] and 104 in free.squad and STAR not in free.squad
    assert [s.in_id for s in both.swaps] == [104, STAR] and STAR in both.squad
    assert round(free.net, 1) == round(r.decision.swaps[0].net, 1)
    assert round(both.net - free.net, 1) == round(r.decision.swaps[1].gain - 4, 1)   # the hit adds its gain - 4
    assert set(free.xi) | set(free.bench) == set(free.squad)          # the lineup follows the plan


def test_with_no_free_transfer_the_hit_is_the_plan(monkeypatch):
    monkeypatch.setattr(service, "load_candidates", two_good_buys)
    r = service.advise(squad_ids=SQUAD, free_transfers=0, now=NOW)
    plan = service.select_plan(r)
    assert plan.swaps and all(s.cost == 4 for s in plan.swaps)


def hit_player_is_the_big_captain():
    """The optional hit brings in a forward with a huge GW15 (12 points): Triple Captain material."""
    rows = two_good_buys()
    star = rows.player_id == STAR
    return rows.assign(projected_gw_1=rows.projected_gw_1.where(~star, 12.0),    # 12 + 3 + 3 = 18
                       projected_gw_2=rows.projected_gw_2.where(~star, 3.0),
                       projected_gw_3=rows.projected_gw_3.where(~star, 3.0),
                       projected_points_total=rows.projected_points_total.where(~star, 18.0))


def test_chips_follow_the_plan_shown_and_never_name_a_player_not_owned(monkeypatch):
    monkeypatch.setattr(service, "load_candidates", hit_player_is_the_big_captain)
    monkeypatch.setattr(service, "fetch_squad", lambda team_id: Squad(       # Bench Boost already used,
        gameweek=14, player_ids=SQUAD, bank_tenths=0, purchase_tenths={},    # so Triple Captain is the question
        active_chip=None, chips_used=[("bboost", 10)], free_transfers=1))
    r = service.advise(team_id=123, now=NOW)
    assert [s.cost for s in r.decision.swaps] == [0, 4]
    free, both = service.select_plan(r), service.select_plan(r, include_hit=True)
    # hit declined: P103 isn't bought, so no chip advice and no captaincy may name him
    assert STAR not in free.squad and free.captain != f"P{STAR}"
    assert not any(f"P{STAR}" in m for m in free.chip_messages)
    assert free.chip_messages == r.chip_messages                       # the default advice is the free plan
    # hit included: he is in the squad, captain, and Triple Captain is advised on him
    assert both.captain == f"P{STAR}"
    assert any(f"Triple Captain this week on P{STAR}" in m for m in both.chip_messages)
    # the bench projection is worked out on each plan's own 15 players
    assert set(free.bench_by_gw) == set(both.bench_by_gw)


# --- a squad player with no forecast (a new signing with no matches yet) -------------------------

def squad_with_newbie():
    return [NEWBIE if p == 8 else p for p in SQUAD]               # replaces a midfielder


def with_spare_midfielder():
    """A midfielder worth 9: not an upgrade on any squad midfielder (10), but 9 more than a 0 would be."""
    return pd.concat([candidates(), pd.DataFrame([dict(player(105, "Midfielder", "XSP", total=9.0), price=4.5)])], ignore_index=True)


@pytest.mark.parametrize("free_transfers", [0, 1, 2])
def test_a_player_without_history_is_kept_labelled_and_never_sold(monkeypatch, free_transfers):
    monkeypatch.setattr(service, "load_candidates", with_spare_midfielder)
    ids = squad_with_newbie()
    r = service.advise(squad_ids=ids, free_transfers=free_transfers, now=NOW)     # used to fail
    assert r.no_forecast == [NEWBIE]
    assert sorted(r.ids) == sorted(ids) and NEWBIE in r.squad_after              # all 15 kept
    assert all(s.out_id != NEWBIE for s in r.decision.swaps)                     # unknown, so never sold
    assert all(s.out_id != NEWBIE for s in r.decision.best_per_position.values() if s)
    assert r.captain != "Newbie" and r.vice_captain != "Newbie"
    assert set(r.lineup_xi) | set(r.lineup_bench) == set(r.squad_after)
    assert pd.isna(r.candidates_by_id.loc[NEWBIE, "projected_points_total"])    # unknown, not 0
    assert any(service.INSUFFICIENT_HISTORY.lower() in m and "Newbie" in m for m in r.chip_messages)
    assert NEWBIE not in r.candidates_by_id[~r.candidates_by_id.insufficient_history].index


def test_advice_still_works_for_the_rest_of_the_squad():
    r = service.advise(squad_ids=squad_with_newbie(), free_transfers=1, now=NOW)
    assert r.decision.verdict == "TRANSFER" and r.decision.swaps[0].in_id == STAR  # same move as without him


def test_unknown_ids_are_still_an_error_next_to_a_player_without_history():
    with pytest.raises(ValueError, match=r"unknown player ids: \[999\]"):
        service.advise(squad_ids=squad_with_newbie()[:-1] + [999], now=NOW)


# --- the command line shows the same captain as the dashboard ------------------------------------

def run_cli(monkeypatch, capsys, *args):
    import sys
    from advisor import __main__ as cli
    monkeypatch.setattr(sys, "argv", ["python -m advisor", "verdict", *args])
    assert cli.main() == 0
    return capsys.readouterr().out


def captain_line(out):
    return next(line for line in out.splitlines() if line.strip().startswith("Captain:"))


def test_cli_captain_belongs_to_the_default_squad_not_the_optional_hit(monkeypatch, capsys):
    monkeypatch.setattr(service, "load_candidates", hit_player_is_the_big_captain)
    out = run_cli(monkeypatch, capsys, "--squad", ",".join(map(str, SQUAD)), "--free-transfers", "1")
    r = service.advise(squad_ids=SQUAD, free_transfers=1, now=NOW)
    free = service.select_plan(r)
    assert [s.cost for s in r.decision.swaps] == [0, 4]
    assert r.decision.captain == f"P{STAR}"                     # the optional signing has the most GW15 points...
    line = captain_line(out)
    assert line.split()[1] == free.captain != f"P{STAR}"         # ...but the default captain is someone you own
    assert free.captain in set(r.candidates_by_id.loc[free.squad, "web_name"])
    assert f"vice {free.vice_captain}" in line
    assert f"P{STAR} if you also take the optional hit" in line  # the hit's captain, clearly as the option
    assert r.captain == free.captain                             # advise() and the dashboard agree


def test_cli_captain_when_the_hit_is_the_only_move(monkeypatch, capsys):
    monkeypatch.setattr(service, "load_candidates", hit_player_is_the_big_captain)
    out = run_cli(monkeypatch, capsys, "--squad", ",".join(map(str, SQUAD)), "--free-transfers", "0")
    r = service.advise(squad_ids=SQUAD, free_transfers=0, now=NOW)
    plan = service.select_plan(r)
    assert plan.swaps and all(s.cost == 4 for s in plan.swaps)   # the hit is the plan
    line = captain_line(out)
    assert line.split()[1] == plan.captain
    assert plan.captain in set(r.candidates_by_id.loc[plan.squad, "web_name"])
    assert "optional hit" not in line


def test_cli_shows_a_player_without_history(monkeypatch, capsys):
    out = run_cli(monkeypatch, capsys, "--squad", ",".join(map(str, squad_with_newbie())), "--details")
    assert "Newbie" in out and "Insufficient history" in out and "insufficient history" in out


# --- a squad player whose first price hasn't arrived ---------------------------------------------

def squad_with_unpriced():
    return [NO_PRICE if p == 3 else p for p in SQUAD]             # replaces a defender


def test_a_player_without_a_price_stays_and_the_rest_still_gets_advice():
    ids = squad_with_unpriced()
    r = service.advise(squad_ids=ids, free_transfers=1, now=NOW)  # used to stop with "no price yet"
    assert sorted(r.ids) == sorted(ids) and len(r.ids) == 15       # all 15 players
    assert r.no_price == [NO_PRICE] and r.no_forecast == [NO_PRICE]
    assert r.selling[NO_PRICE] is None                             # unknown, never made up
    assert all(s.out_id != NO_PRICE for s in r.decision.swaps)     # his sale needs his price: skipped
    swap = r.decision.swaps[0]
    assert (swap.in_id, swap.cost) == (STAR, 0)                    # an affordable move for another player
    assert swap.in_price_tenths <= swap.sell_tenths + r.bank_tenths
    plan = service.select_plan(r)
    assert NO_PRICE in plan.squad and len(plan.squad) == 15


def test_cli_and_dashboard_text_for_a_player_without_a_price(monkeypatch, capsys):
    out = run_cli(monkeypatch, capsys, "--squad", ",".join(map(str, squad_with_unpriced())), "--details")
    assert "Unpriced" in out and "Price unavailable" in out


def test_why_line_shows_each_match_with_its_points():
    r = pd.Series({**player(STAR, "Forward", "XFW", total=12.0),
                   "projected_gw_1": 8.0, "projected_gw_2": 0.0, "projected_gw_3": 4.0})
    fixtures = {("XFW", 15): ["ARS (H)", "CHE (A)"], ("XFW", 17): ["EVE (A)"]}    # double, blank, single
    line = service.why_line(r, [15, 16, 17], fixtures)
    assert line.endswith("next: ARS (H) + CHE (A) 8.0, no match, EVE (A) 4.0")
