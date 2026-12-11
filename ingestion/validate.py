"""
Validation: decide, row by row, what may enter the clean (silver) layer.

Three levels, as in the Week 1 plan:
  1. Schema   - a required column is missing   -> SchemaError, the whole run stops
  2. Rows     - a row breaks a rule            -> the row goes to quarantine, the rest continues
  3. Share    - too many bad rows in one file  -> TooManyBadRows, the run stops
                (something systematic is wrong, e.g. the source changed format)
"""
import re
from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

POSITIONS = {"Goalkeeper", "Defender", "Midfielder", "Forward"}   # the README says GKP/DEF/MID/FWD: it is wrong
STATUSES = {"a", "d", "i", "s", "u", "n"}
CHANCES = {0, 25, 50, 75, 100}


class SchemaError(Exception):
    pass


class TooManyBadRows(Exception):
    pass


@dataclass
class Refs:
    """Reference data the row rules check against (already in silver + this batch)."""
    player_ids: set = field(default_factory=set)
    team_codes: set = field(default_factory=set)
    match_ids: set = field(default_factory=set)


Rule = Callable[[pd.DataFrame, Refs], pd.Series]   # returns True for every BAD row


@dataclass
class TableSpec:
    table: str                       # silver table
    key: list                        # natural key (silver column names)
    columns: dict                    # source column -> silver column
    ints: list = field(default_factory=list)
    nums: list = field(default_factory=list)
    bools: list = field(default_factory=list)
    times: list = field(default_factory=list)
    rules: list = field(default_factory=list)       # (rule name, Rule)
    max_bad_share: float = 0.05
    gw_from_path: bool = False


def _bad_number(df, col):
    """Non-empty values that could not be read as a number."""
    raw = df[f"_raw_{col}"]
    return raw.notna() & (raw.astype(str).str.strip() != "") & df[col].isna()


SPECS = {
    "players": TableSpec(
        table="silver.players", key=["player_id"],
        columns={c: c for c in ["player_id", "player_code", "first_name", "second_name", "web_name", "team_code", "position"]},
        ints=["player_id", "player_code", "team_code"],
        rules=[("player_id missing", lambda d, r: d.player_id.isna()),
               ("unknown position", lambda d, r: ~d.position.isin(POSITIONS))]),
    "teams": TableSpec(
        table="silver.teams", key=["code"],
        columns={c: c for c in ["code", "id", "name", "short_name", "strength", "strength_attack_home",
                                "strength_attack_away", "strength_defence_home", "strength_defence_away", "elo"]},
        ints=["code", "id", "strength", "strength_attack_home", "strength_attack_away",
              "strength_defence_home", "strength_defence_away"], nums=["elo"],
        rules=[("team code missing", lambda d, r: d.code.isna())]),
    "gameweeks": TableSpec(
        table="silver.gameweeks", key=["gw"],
        columns={"id": "gw", "deadline_time": "deadline_time", "finished": "finished", "data_checked": "data_checked",
                 "is_current": "is_current", "is_next": "is_next"},
        ints=["gw"], bools=["finished", "data_checked", "is_current", "is_next"], times=["deadline_time"],
        rules=[("gameweek outside 1-38", lambda d, r: ~d.gw.between(1, 38)),
               ("deadline missing", lambda d, r: d.deadline_time.isna())]),
    "team_history": TableSpec(
        table="silver.team_history", key=["player_id", "gw"],
        columns={c: c for c in ["player_id", "gw", "team_code"]}, ints=["player_id", "gw", "team_code"],
        rules=[("unknown player", lambda d, r: ~d.player_id.isin(r.player_ids)),
               ("unknown team", lambda d, r: ~d.team_code.isin(r.team_codes))]),
    "player_gameweek": TableSpec(
        table="silver.player_gameweek", key=["player_id", "gw"], gw_from_path=True,
        columns={"id": "player_id", **{c: c for c in [
            "minutes", "starts", "event_points", "goals_scored", "assists", "clean_sheets", "goals_conceded", "bonus",
            "saves", "yellow_cards", "red_cards", "expected_goals", "expected_assists", "expected_goals_conceded",
            "defensive_contribution", "now_cost", "cost_change_start", "selected_by_percent", "transfers_in_event",
            "transfers_out_event", "ep_next", "status", "news", "chance_of_playing_next_round", "penalties_order",
            "corners_and_indirect_freekicks_order", "direct_freekicks_order"]}},
        ints=["player_id", "minutes", "starts", "event_points", "goals_scored", "assists", "clean_sheets", "goals_conceded",
              "bonus", "saves", "yellow_cards", "red_cards", "defensive_contribution", "cost_change_start",
              "transfers_in_event", "transfers_out_event", "chance_of_playing_next_round", "penalties_order",
              "corners_and_indirect_freekicks_order", "direct_freekicks_order"],
        nums=["expected_goals", "expected_assists", "expected_goals_conceded", "now_cost", "selected_by_percent", "ep_next"],
        rules=[("player_id missing", lambda d, r: d.player_id.isna()),
               ("unknown player", lambda d, r: ~d.player_id.isin(r.player_ids)),
               ("minutes out of range", lambda d, r: ~d.minutes.between(0, 200)),     # 200 allows double gameweeks
               ("price out of range", lambda d, r: ~d.now_cost.between(3.0, 20.0)),
               ("unknown status", lambda d, r: ~d.status.isin(STATUSES)),
               ("invalid chance of playing", lambda d, r: d.chance_of_playing_next_round.notna()
                & ~d.chance_of_playing_next_round.isin(CHANCES))]),
    "fixtures": TableSpec(
        table="silver.fixtures", key=["match_id"],
        columns={"match_id": "match_id", "gameweek": "gw", "kickoff_time": "kickoff_time", "home_team": "home_team_code",
                 "away_team": "away_team_code", "home_score": "home_score", "away_score": "away_score", "finished": "finished"},
        ints=["gw", "home_team_code", "away_team_code", "home_score", "away_score"], bools=["finished"], times=["kickoff_time"],
        rules=[("match_id missing", lambda d, r: d.match_id.isna()),
               # the README says home_team/away_team link to teams.id; in the real data they are team codes
               ("unknown home team code", lambda d, r: ~d.home_team_code.isin(r.team_codes)),
               ("unknown away team code", lambda d, r: ~d.away_team_code.isin(r.team_codes))]),
    "player_match": TableSpec(
        table="silver.player_match", key=["player_id", "match_id"],
        columns={c: c for c in ["player_id", "match_id", "minutes_played", "goals", "assists", "xg", "xa", "accurate_crosses",
                                "clearances", "tackles", "interceptions", "blocks", "recoveries", "touches_opposition_box"]},
        ints=["player_id", "minutes_played", "goals", "assists", "accurate_crosses", "clearances", "tackles",
              "interceptions", "blocks", "recoveries", "touches_opposition_box"], nums=["xg", "xa"],
        rules=[("unknown player", lambda d, r: ~d.player_id.isin(r.player_ids)),
               ("unknown match", lambda d, r: ~d.match_id.isin(r.match_ids)),
               ("negative minutes", lambda d, r: d.minutes_played < 0)]),
    "shots": TableSpec(
        table="silver.shots", key=["match_id", "shot_index"], max_bad_share=0.20,   # ~12% of shots have no player: normal
        columns={c: c for c in ["match_id", "shot_index", "player_id", "minute", "situation", "outcome", "xg"]},
        ints=["shot_index", "player_id", "minute"], nums=["xg"],
        rules=[("shot without player", lambda d, r: d.player_id.isna()),
               ("xg outside 0-1", lambda d, r: ~d.xg.between(0, 1))]),
}


def kind_of(path: str) -> str | None:
    """Which spec a source file belongs to."""
    name = path.rsplit("/", 1)[-1]
    if "/" not in path:
        return {"players.csv": "players", "teams.csv": "teams", "gameweek_summaries.csv": "gameweeks",
                "team_history.csv": "team_history"}.get(name)
    if name == "player_gameweek_stats.csv":
        return "player_gameweek"
    return {"fixtures.csv": "fixtures", "playermatchstats.csv": "player_match", "shots.csv": "shots"}.get(name)


def gw_of(path: str) -> int | None:
    m = re.search(r"/GW(\d+)/", path)
    return int(m.group(1)) if m else None


def validate(raw: pd.DataFrame, spec: TableSpec, refs: Refs, gw: int | None = None):
    """Returns (good rows in silver shape, bad rows with the failed rule). Raises on schema or share problems."""
    missing = [c for c in spec.columns if c not in raw.columns]
    if missing:
        raise SchemaError(f"{spec.table}: missing columns {missing}")

    df = raw[list(spec.columns)].rename(columns=spec.columns).copy()
    if spec.gw_from_path:
        df["gw"] = gw
    for c in spec.ints + spec.nums:                       # keep the original text to spot non-numbers
        df[f"_raw_{c}"] = df[c]
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in spec.bools:
        df[c] = df[c].map(lambda v: str(v).strip().lower() in ("true", "1") if pd.notna(v) else None)
    for c in spec.times:
        df[c] = pd.to_datetime(df[c], utc=True, errors="coerce")
    for c in ["match_id"]:
        if c in df:
            df[c] = df[c].astype("string")

    failed = pd.Series("", index=df.index)
    checks = [(f"{c} is not a number", lambda d, r, c=c: _bad_number(d, c)) for c in spec.ints + spec.nums]
    checks += spec.rules
    for name, rule in checks:
        bad = rule(df, refs).fillna(True) & (failed == "")
        failed[bad] = name
    # duplicates are looked for only among the rows that passed every rule, so a broken copy of a row
    # never pushes the valid one out, whichever comes first in the file
    passed = (failed == "").to_numpy()
    dup = passed.copy()
    dup[passed] = df[passed].duplicated(spec.key, keep="first").to_numpy()
    failed[dup] = "duplicate key"

    df = df.drop(columns=[c for c in df.columns if c.startswith("_raw_")])
    bad_rows = raw.loc[failed != ""].assign(_failed_rule=failed[failed != ""])
    good = df.loc[failed == ""]
    if len(raw) and len(bad_rows) / len(raw) > spec.max_bad_share:
        raise TooManyBadRows(f"{spec.table}: {len(bad_rows)} of {len(raw)} rows failed "
                             f"(limit {spec.max_bad_share:.0%}); first rule: {bad_rows._failed_rule.iloc[0]}")
    return good, bad_rows
