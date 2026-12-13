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
from tests.test_service import SQUAD, STAR, candidates  # noqa: E402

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
    monkeypatch.setattr(service, "load_freshness", lambda t: timing_from(deadlines, t, now))
    monkeypatch.setattr(service, "fetch_squad", lambda team_id: Squad(
        gameweek=14, player_ids=SQUAD, bank_tenths=15, purchase_tenths={}, active_chip=None,
        chips_used=[("bboost", 10)], free_transfers=2))
    return AppTest.from_file(APP, default_timeout=60).run()


def ask(at, team_id="1234567", chip=None):
    at.text_input[0].input(team_id)
    if chip:
        at.selectbox[0].select(chip)
    at.button[0].click().run()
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
