"""
Read one manager's squad from the public FPL API, by team id.

Endpoints (public, no login):
  entry/{id}/                      -> current_event (the last gameweek the manager played)
  entry/{id}/event/{gw}/picks/     -> the 15 players, the bank, an active chip
  entry/{id}/transfers/            -> every transfer, with the price paid (element_in_cost)
  entry/{id}/history/              -> the chips already played this season (name + gameweek)

Nothing is stored: the squad lives only in memory while the verdict is calculated.
"""
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

BASE = "https://fantasy.premierleague.com/api"


@dataclass
class Squad:
    gameweek: int                 # gameweek the picks belong to
    player_ids: list[int]         # 15 FPL element ids (= player_id in our data)
    bank_tenths: int              # money in the bank, e.g. 29 = £2.9m
    purchase_tenths: dict         # player_id -> price paid, for players bought by transfer
    active_chip: str | None       # chip played in that gameweek (the one just locked or finished)
    chips_used: list = None       # (chip name, gameweek) pairs, e.g. [("bboost", 13)]


def _get(path: str, retries: int = 3) -> dict | list:
    req = urllib.request.Request(f"{BASE}/{path}", headers={"User-Agent": "Mozilla/5.0 (fpl-transfer-advisor)"})
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as err:
            if err.code == 404:
                raise ValueError("team id not found") from err
            if attempt == retries:
                raise
        except urllib.error.URLError:
            if attempt == retries:
                raise
        time.sleep(2 ** attempt)        # FPL is often slow near deadlines: wait and retry


def parse_squad(entry: dict, picks: dict, transfers: list, history: dict | None = None) -> Squad:
    """Pure function (no network), so it can be tested with sample answers."""
    player_ids = [p["element"] for p in picks["picks"]]
    # the most recent transfer in of each player tells us what the manager paid
    purchase = {}
    for t in sorted(transfers, key=lambda t: t["event"]):
        purchase[t["element_in"]] = t["element_in_cost"]
    return Squad(gameweek=entry["current_event"],
                 player_ids=player_ids,
                 bank_tenths=picks["entry_history"]["bank"],
                 purchase_tenths={pid: purchase[pid] for pid in player_ids if pid in purchase},
                 active_chip=picks.get("active_chip"),
                 chips_used=[(ch["name"], ch["event"]) for ch in (history or {}).get("chips", [])])


def fetch_squad(team_id: int) -> Squad:
    entry = _get(f"entry/{team_id}/")
    gw = entry.get("current_event")
    if not gw:
        raise ValueError("this team has not played a gameweek yet: use --squad instead")
    return parse_squad(entry, _get(f"entry/{team_id}/event/{gw}/picks/"), _get(f"entry/{team_id}/transfers/"),
                       _get(f"entry/{team_id}/history/"))
