"""
The dashboard, run headless with Streamlit's test harness. No database, no network: the same stand-ins
as tests/test_service.py (a made-up squad where one forward outside it is clearly better).
"""
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from advisor import service  # noqa: E402
from advisor.fpl_api import Squad  # noqa: E402
from tests.test_service import (SQUAD, STAR, candidates, catalogue, squad_with_newbie,  # noqa: E402
                                squad_with_unpriced)

APP = str(Path(__file__).resolve().parent.parent / "app" / "app.py")


@pytest.fixture
def app(monkeypatch):
    from datetime import datetime, timezone
    from advisor.timing import timing_from
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    deadlines = [(gw, datetime(2026, 12, 12 + 7 * (gw - 15), 13, 30, tzinfo=timezone.utc), gw < 15)
                 for gw in range(14, 18)]
    monkeypatch.setattr(service, "load_candidates", candidates)
    monkeypatch.setattr(service, "load_fixtures", lambda gws: {("XFW", 15): ["ARS (H)"]})
    monkeypatch.setattr(service, "load_catalogue", catalogue)
    monkeypatch.setattr(service, "load_freshness", lambda t: timing_from(deadlines, t, now))
    monkeypatch.setattr(service, "fetch_squad", lambda team_id: Squad(
        gameweek=14, player_ids=SQUAD, bank_tenths=15, purchase_tenths={}, active_chip=None,
        chips_used=[("bboost", 10)], free_transfers=2))
    return AppTest.from_file(APP, default_timeout=60).run()


def ask(at, team_id="1234567", chip=None, free=None, sample=False):
    at.text_input[0].input(team_id)
    if chip:
        at.selectbox[0].select(chip)
    if free is not None:
        at.selectbox[1].select(str(free))
    at.button[1 if sample else 0].click().run()
    return at


def test_advice_for_a_team_id(app):
    at = ask(app)
    assert not at.exception and not at.error
    assert f"P{STAR}" in at.success[0].value                       # the verdict names the incoming forward
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Free transfers"] == "2" and metrics["Captain"].startswith("P")
    assert [s.value for s in at.subheader][:3] == ["The moves", "Chips", "Your team for GW15"]


def test_a_team_id_must_be_digits(app):
    at = ask(app, team_id="abc")
    assert at.error[0].value.startswith("Enter your team ID")


def test_an_already_used_chip_shows_the_reason(app):
    at = ask(app, chip="Bench Boost")
    assert "already played Bench Boost" in at.error[0].value


def test_a_hit_is_the_headline_when_there_is_no_free_transfer(app, monkeypatch):
    rich = lambda: candidates().assign(projected_points_total=lambda c: c.projected_points_total.where(
        c.player_id != STAR, 25.0))                                    # worth a -4 hit: +15 over 3 weeks
    monkeypatch.setattr(service, "load_candidates", rich)
    at = ask(app, free=0)
    assert f"P{STAR}" in at.success[0].value                          # not "see below"
    assert not any("(optional)" in m.value for m in at.markdown)       # the only move is not optional


def test_wildcard_week_headline_and_saved_transfers(app, monkeypatch):
    monkeypatch.setattr(service, "fetch_squad", lambda team_id: Squad(
        gameweek=14, player_ids=SQUAD, bank_tenths=15, purchase_tenths={}, active_chip=None,
        chips_used=[], free_transfers=2))
    at = ask(app, chip="Wildcard")
    assert at.success[0].value.startswith("**Wildcard: make 1 change")
    assert any("You keep your 2 saved transfers for next week" in c.value for c in at.caption)


def test_unused_free_transfers_are_shown(app):
    at = ask(app)                                                      # 2 free, 1 move
    assert any("Using 1 of your 2 free transfers: keep the other 1 (2 next week)" in c.value for c in at.caption)


def test_sample_squad_needs_no_team_id(app):
    at = ask(app, team_id="", sample=True)
    assert not at.exception and not at.error
    assert at.success or at.info                                       # a verdict is shown
    assert any(c.value.startswith("sample squad") for c in at.caption)


def test_the_squad_table_renders_with_number_formats(app):
    at = ask(app)
    assert not at.exception
    assert any(e.label.startswith("Your squad") for e in at.expander)


def test_the_hit_toggle_changes_everything_that_depends_on_it(app, monkeypatch):
    from tests.test_service import two_good_buys
    monkeypatch.setattr(service, "load_candidates", two_good_buys)
    at = ask(app, free=1)
    net = lambda: {m.label: m.value for m in at.metric}["Net gain"]
    assert "-4 hit" not in at.success[0].value
    before = float(net().split()[0])
    at.toggle[0].set_value(True).run()
    assert "with a -4 hit" in at.success[0].value
    after = float(net().split()[0])
    assert after > before
    assert any("#### P15 → P103" in m.value or "→ P103" in m.value for m in at.markdown)


def test_an_invalid_id_clears_the_old_advice(app):
    at = ask(app)                                                      # valid: advice shown
    assert at.success
    at = ask(at, team_id="abc")                                        # invalid: error, no advice
    assert at.error and not at.success
    at.run()                                                           # any later rerun: still no advice
    assert not at.success and not at.metric


def test_free_hit_counts_one_gameweek_and_its_chart_adds_up(app, monkeypatch):
    monkeypatch.setattr(service, "fetch_squad", lambda team_id: Squad(
        gameweek=14, player_ids=SQUAD, bank_tenths=15, purchase_tenths={}, active_chip=None,
        chips_used=[], free_transfers=1))
    routes = {"appearance": 2.0, "goals": 2.5, "assists": 0.6, "clean sheets": 0.0, "defensive": 0.0,
              "bonus": 0.3, "saves": 0.0, "deductions": -0.2}
    monkeypatch.setattr(service, "load_routes", lambda pid, gw: routes)
    at = ask(app, chip="Free Hit")
    texts = [m.value for m in at.markdown] + [c.value for c in at.caption]
    assert any("for your team in GW15" in t for t in texts)
    assert any("projected points in GW15 come from" in t and f"{sum(routes.values()):.1f}" in t for t in texts)
    assert not any("over GW15-17" in t for t in texts)
    assert any(t.startswith("goals 2.5 · assists 0.6 · bonus 0.3") and "GW15: ARS (H)" in t for t in texts)


def test_chips_on_screen_follow_the_toggle(app, monkeypatch):
    from tests.test_service import hit_player_is_the_big_captain
    monkeypatch.setattr(service, "load_candidates", hit_player_is_the_big_captain)
    at = ask(app, free=1)                          # Bench Boost is used in this squad: TC is the question
    chips = lambda: [m.value for m in at.markdown if m.value.startswith("- ")]
    assert not any(f"P{STAR}" in c for c in chips())                    # hit off: P103 isn't owned
    at.toggle[0].set_value(True).run()
    assert any(f"Triple Captain this week on P{STAR}" in c for c in chips())   # hit on: he is
    at.toggle[0].set_value(False).run()
    assert not any(f"P{STAR}" in c for c in chips())                    # and back


def test_a_player_without_history_is_shown_and_labelled(app, monkeypatch):
    monkeypatch.setattr(service, "fetch_squad", lambda team_id: Squad(
        gameweek=14, player_ids=squad_with_newbie(), bank_tenths=15, purchase_tenths={}, active_chip=None,
        chips_used=[("bboost", 10)], free_transfers=2))
    at = ask(app)
    assert not at.exception and not at.error
    assert f"P{STAR}" in at.success[0].value                       # advice for the rest of the squad
    assert any(c.value.startswith("Newbie: insufficient history") for c in at.caption)
    shown = " ".join(m.value for m in at.markdown)
    assert "Newbie" in shown and "nan" not in shown                 # in the lineup or bench, labelled, never "nan"
    assert {m.label: m.value for m in at.metric}["Captain"] != "Newbie"


def test_a_player_without_a_price_is_shown_with_all_15(app, monkeypatch):
    monkeypatch.setattr(service, "fetch_squad", lambda team_id: Squad(
        gameweek=14, player_ids=squad_with_unpriced(), bank_tenths=15, purchase_tenths={}, active_chip=None,
        chips_used=[("bboost", 10)], free_transfers=2))
    at = ask(app)
    assert not at.exception and not at.error
    assert f"P{STAR}" in at.success[0].value                       # a move for another player
    assert any(c.value.startswith("Unpriced: price unavailable") for c in at.caption)
    table = at.dataframe[0].value
    assert len(table) == 15 and "Price unavailable" in set(table["sell"])
