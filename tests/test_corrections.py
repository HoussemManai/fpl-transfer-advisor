"""
A correction at the source: a shot credited to a player on Monday, then the source removes the player on Tuesday.

Tuesday's version fails validation ("shot without player") and goes to quarantine. The old, valid Monday
version must not stay in silver, or the player would keep the credit for a shot the source took back.

The first test needs no database. The second loads both versions into Postgres inside a transaction that
is rolled back at the end, so the real data is untouched; it is skipped without a database.
"""
import uuid

import pandas as pd
import pytest

from ingestion import load as ld
from ingestion.validate import SPECS, Refs, validate

MATCH = "test-correction-match"
PATH = "GW99/shots.csv"            # a made-up gameweek, never in the real data
PLAYER = 999999


def shots_csv(player_of_shot_1: str) -> pd.DataFrame:
    """Ten shots of one match; shot 1 is the one the source corrects."""
    rows = [dict(match_id=MATCH, shot_index=str(i), player_id=str(PLAYER), minute=str(i * 5),
                 situation="OpenPlay", outcome="Saved", xg="0.1") for i in range(1, 11)]
    rows[0]["player_id"] = player_of_shot_1
    return pd.DataFrame(rows)


def test_stale_keys_point_at_the_corrected_shot():
    good, bad = validate(shots_csv(""), SPECS["shots"], Refs(), 99)
    assert bad._failed_rule.tolist() == ["shot without player"]
    assert ld.stale_keys(bad, SPECS["shots"], 99) == [(MATCH, 1)]


def test_duplicate_rows_do_not_delete_the_good_row():
    raw = pd.concat([shots_csv(str(PLAYER)), shots_csv(str(PLAYER)).head(1)], ignore_index=True)
    good, bad = validate(raw, SPECS["shots"], Refs(), 99)
    assert bad._failed_rule.tolist() == ["duplicate key"]
    assert ld.stale_keys(bad, SPECS["shots"], 99) == []


@pytest.fixture
def conn():
    try:
        from ingestion.db import connect
        c = connect()
        c.execute("SELECT 1 FROM silver.shots LIMIT 1")
    except Exception as err:
        pytest.skip(f"database not available: {err}")
    yield c
    c.rollback()                   # nothing from this test is kept
    c.close()


def test_withdrawn_player_loses_the_credit(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(ld, "ensure_schema", lambda c: None)   # it commits; the schema exists already
    raw_dir = tmp_path / "raw"
    (raw_dir / "GW99").mkdir(parents=True)
    credited = lambda: conn.execute("SELECT count(*) FROM silver.shots WHERE match_id = %s AND player_id = %s",
                                    (MATCH, PLAYER)).fetchone()[0]

    shots_csv(str(PLAYER)).to_csv(raw_dir / PATH, index=False)            # Monday: all 10 shots credited
    ld.load(conn, uuid.uuid4(), raw_dir, [PATH], "monday")
    assert credited() == 10

    shots_csv("").to_csv(raw_dir / PATH, index=False)                     # Tuesday: shot 1 has no player
    res = ld.load(conn, uuid.uuid4(), raw_dir, [PATH], "tuesday")
    assert res.rows_quarantined == 1
    assert credited() == 9                                                # the player lost that shot
    assert conn.execute("SELECT count(*) FROM silver.shots WHERE match_id = %s AND shot_index = 1",
                        (MATCH,)).fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM meta.quarantine_records WHERE source_file = %s AND commit_sha = 'tuesday'",
                        (PATH,)).fetchone()[0] == 1
