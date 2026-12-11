"""Tests for the validation rules: what enters silver, what goes to quarantine, when the run stops."""
import pandas as pd
import pytest

from ingestion.validate import SPECS, Refs, SchemaError, TooManyBadRows, gw_of, kind_of, validate

REFS = Refs(player_ids={1, 2, 3}, team_codes={3, 7, 14}, match_ids={"m1"})


def players(**override):
    row = {"player_code": "100", "player_id": "1", "first_name": "A", "second_name": "B",
           "web_name": "Test", "team_code": "3", "position": "Forward"}
    row.update(override)
    return pd.DataFrame([row])


def test_valid_player_is_loaded_with_types():
    good, bad = validate(players(), SPECS["players"], REFS)
    assert len(good) == 1 and len(bad) == 0
    assert good.player_id.iloc[0] == 1


def test_readme_position_label_is_rejected():
    # the source README says positions are GKP/DEF/MID/FWD; the real data uses full words
    rows = [players(player_id=str(i)) for i in range(1, 31)] + [players(player_id="99", position="FWD")]
    good, bad = validate(pd.concat(rows), SPECS["players"], REFS)
    assert bad._failed_rule.tolist() == ["unknown position"]


def test_missing_column_stops_the_run():
    with pytest.raises(SchemaError):
        validate(players().drop(columns=["position"]), SPECS["players"], REFS)


def test_too_many_bad_rows_stops_the_run():
    df = pd.concat([players(player_id=str(i), position="FWD") for i in range(10)])
    with pytest.raises(TooManyBadRows):
        validate(df, SPECS["players"], REFS)


def test_fixture_with_team_id_instead_of_code_is_quarantined():
    # README says fixtures link to teams.id; real data uses teams.code. A team id (e.g. 20) is unknown.
    base = {"match_id": "m", "gameweek": "12", "kickoff_time": "2026-11-27T20:00:00Z", "home_team": "3",
            "away_team": "7", "home_score": "", "away_score": "", "finished": "False"}
    rows = [dict(base, match_id=f"m{i}") for i in range(30)] + [dict(base, match_id="bad", home_team="20")]
    good, bad = validate(pd.DataFrame(rows), SPECS["fixtures"], REFS)
    assert len(good) == 30 and bad._failed_rule.tolist() == ["unknown home team code"]


def pgw(**override):
    row = {c: "0" for c in SPECS["player_gameweek"].columns}
    row.update({"id": "1", "now_cost": "5.5", "status": "a", "news": "", "chance_of_playing_next_round": "",
                "minutes": "90"})
    row.update(override)
    return row


def test_player_gameweek_rules():
    refs = Refs(player_ids=set(range(1, 100)))
    rows = [pgw(id=str(i)) for i in range(1, 81)]          # 80 good rows
    rows += [pgw(id="500"),                                 # unknown player
             pgw(id="81", minutes="abc"),                   # not a number
             pgw(id="82", status="x")]                      # unknown status
    good, bad = validate(pd.DataFrame(rows), SPECS["player_gameweek"], refs, gw=12)
    assert set(bad._failed_rule) == {"unknown player", "minutes is not a number", "unknown status"}
    assert (good.gw == 12).all()


def test_empty_chance_of_playing_is_allowed():
    good, bad = validate(pd.DataFrame([pgw()]), SPECS["player_gameweek"], REFS, gw=1)
    assert len(bad) == 0 and pd.isna(good.chance_of_playing_next_round.iloc[0])


def test_duplicate_key_keeps_first_row_only():
    rows = [pgw(id=str(i)) for i in range(1, 40)] + [pgw(id="1")]
    good, bad = validate(pd.DataFrame(rows), SPECS["player_gameweek"], Refs(player_ids=set(range(1, 100))), gw=1)
    assert len(good) == 39 and bad._failed_rule.tolist() == ["duplicate key"]


def test_shots_without_player_allowed_up_to_20_percent():
    shot = {"match_id": "m1", "shot_index": "1", "player_id": "1", "minute": "10", "situation": "corner",
            "outcome": "saved", "xg": "0.1"}
    rows = [dict(shot, shot_index=str(i)) for i in range(9)] + [dict(shot, shot_index="99", player_id="")]
    good, bad = validate(pd.DataFrame(rows), SPECS["shots"], REFS)      # 10% bad: fine for shots
    assert len(bad) == 1


def test_file_kinds_and_gameweek_from_path():
    assert kind_of("players.csv") == "players"
    assert kind_of("By Gameweek/GW11/player_gameweek_stats.csv") == "player_gameweek"
    assert kind_of("By Tournament/Premier League/GW3/shots.csv") == "shots"
    assert kind_of("By Gameweek/GW11/momentum.csv") is None
    assert gw_of("By Gameweek/GW11/player_gameweek_stats.csv") == 11


# --- a file rejected as a whole: the error names the file, nothing goes to quarantine -------------------

def test_too_many_bad_rows_names_the_file_and_quarantines_nothing(tmp_path, monkeypatch):
    import pandas as pd
    from ingestion import load as ld

    path = "By Tournament/Premier League/GW9/shots.csv"
    (tmp_path / path).parent.mkdir(parents=True)
    pd.DataFrame([dict(match_id="m", shot_index=str(i), player_id="" if i % 2 else "7", minute="1",
                       situation="s", outcome="o", xg="0.1") for i in range(20)]).to_csv(tmp_path / path, index=False)
    monkeypatch.setattr(ld, "ensure_schema", lambda conn: None)
    monkeypatch.setattr(ld, "current_refs", lambda conn: Refs())
    quarantined = []
    monkeypatch.setattr(ld, "quarantine", lambda *a, **k: quarantined.append(a))
    with pytest.raises(TooManyBadRows, match="GW9/shots.csv: silver.shots: 10 of 20 rows failed"):
        ld.load(conn=None, run_id="r", raw_commit_dir=tmp_path, changed_paths=[path], commit_sha="c")
    assert quarantined == []                                 # the run stops before the quarantine step
