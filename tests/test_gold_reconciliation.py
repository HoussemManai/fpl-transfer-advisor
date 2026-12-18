"""
Correctness check of the gold layer against an independent calculation.

The dbt model computes, for every player, points per match WITHOUT the fixture adjustment
(points_per_match_no_fixture_adj). This test recomputes the same thing in pandas, directly from
the silver tables, with the Week 1 formula (as in scripts/transfer_example.py), and checks that
both agree for every player. Two independent implementations agreeing = the SQL is right.

Needs the database with silver and gold loaded; skipped otherwise.
"""
import numpy as np
import pandas as pd
import pytest

from ingestion.db import connect

GOAL = {"Goalkeeper": 10, "Defender": 6, "Midfielder": 5, "Forward": 4}
CS = {"Goalkeeper": 4, "Defender": 4, "Midfielder": 1, "Forward": 0}
DC_T = {"Defender": 10, "Midfielder": 12, "Forward": 12}
HALF_LIFE = 3


@pytest.fixture(scope="module")
def data():
    try:
        conn = connect()
        gold = pd.read_sql("select player_id, max(points_per_match_no_fixture_adj) as gold "
                           "from gold.mart_player_projection group by player_id", conn)
        last = conn.execute("select max(gw) from silver.gameweeks where finished").fetchone()[0]
        pg = pd.read_sql(f"select pg.*, p.position from silver.player_gameweek pg "
                         f"join silver.players p using (player_id) where pg.gw <= {last}", conn)
        conn.close()
    except Exception as err:   # no database or gold not built yet
        pytest.skip(f"database not available: {err}")
    return gold, pg, last


def reference_points_per_match(pg: pd.DataFrame, last: int) -> pd.Series:
    pg = pg.copy()
    pg["w"] = 0.5 ** ((last - pg.gw) / HALF_LIFE)
    pg["defcon_hit"] = (pg.minutes > 0) & (pg.defensive_contribution >= pg.position.map(DC_T))
    for c in ["minutes", "expected_goals", "expected_assists", "expected_goals_conceded", "saves", "bonus",
              "yellow_cards", "red_cards"]:
        pg[c] = pg[c].astype(float) * pg.w
    pg["played"] = (pg.minutes > 0) * pg.w
    pg["defcon_hit"] = pg.defcon_hit * pg.w
    a = pg.groupby("player_id").agg(position=("position", "first"), w=("w", "sum"), mins=("minutes", "sum"),
                                     xg=("expected_goals", "sum"), xa=("expected_assists", "sum"),
                                     xgc=("expected_goals_conceded", "sum"), saves=("saves", "sum"),
                                     bonus=("bonus", "sum"), yc=("yellow_cards", "sum"), rc=("red_cards", "sum"),
                                     played=("played", "sum"), dc=("defcon_hit", "sum"))
    p90 = lambda c: np.where(a.mins > 0, a[c] / a.mins * 90, 0)
    dc_rate = np.where(a.played > 0, a.dc / a.played, 0)
    pos = a.position
    pts90 = (2 + pos.map(GOAL) * p90("xg") + 3 * p90("xa") + pos.map(CS) * np.exp(-p90("xgc"))
             + 2 * dc_rate * (pos != "Goalkeeper") + np.where(pos == "Goalkeeper", p90("saves") * 0.333, 0)
             + p90("bonus") - p90("yc") - 3 * p90("rc")
             - np.where(pos.isin(["Goalkeeper", "Defender"]), 0.5 * p90("xgc"), 0))
    return pd.Series(pts90 * np.minimum(a.mins / a.w, 90) / 90, index=a.index, name="reference")


def test_gold_matches_independent_reference_for_every_player(data):
    gold, pg, last = data
    ref = reference_points_per_match(pg, last)
    both = gold.set_index("player_id").join(ref, how="inner")
    assert len(both) > 600, "expected projections for (almost) every player"
    diff = (both.gold.astype(float) - both.reference).abs()
    assert diff.max() < 0.01, f"largest difference {diff.max():.4f} for player {diff.idxmax()}"
