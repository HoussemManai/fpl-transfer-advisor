"""
Read one manager's squad from the public FPL API, by team id.

Endpoints (public, no login):
  entry/{id}/                      -> current_event (the last gameweek the manager played)
  entry/{id}/event/{gw}/picks/     -> the 15 players, the bank, an active chip
  entry/{id}/transfers/            -> every transfer, with the price paid (element_in_cost)
  entry/{id}/history/              -> the chips already played this season (name + gameweek), and per
                                      gameweek the transfers made and their hit cost (to work out the
                                      free transfers, which the public API doesn't give directly)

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
    free_transfers: int | None = None   # for the next gameweek, worked out from the history (None if unknown)


MAX_SAVED_TRANSFERS = 5


def estimate_free_transfers(history: dict | None, started_event: int, upto_gw: int) -> int | None:
    """Free transfers for the gameweek after upto_gw, replayed from the manager's public history.

    The rules: before your first deadline, transfers are unlimited. Then you get 1 free transfer per gameweek
    and unused ones are saved, up to 5. Each transfer uses one; transfers beyond them cost 4 points each.
    In a Wildcard or Free Hit week, transfers are free and the saved ones are kept as they were, without the
    usual +1 (FPL's example: 4 saved before a Free Hit in GW29, still 4 in GW30).
    The hit cost corrects the count: if a manager paid for 1 hit with 3 transfers, he had exactly 2 free ones.
    """
    rows = {r["event"]: r for r in (history or {}).get("current", [])}
    if not rows:
        return None
    chips = {ch["event"]: ch["name"] for ch in (history or {}).get("chips", [])}
    ft = 1                                                   # for the first gameweek after joining
    for gw in range(started_event + 1, upto_gw + 1):
        row = rows.get(gw, {})
        made = row.get("event_transfers", 0)
        hits = row.get("event_transfers_cost", 0) // 4
        if chips.get(gw) in ("wildcard", "freehit"):
            continue                                         # free that week, the count stays as it was
        else:
            if hits:
                ft = made - hits                             # exact: what he had before this gameweek
            elif made > ft:
                ft = made                                    # no hit, so he had at least that many
            left = max(ft - made, 0)
        ft = min(MAX_SAVED_TRANSFERS, left + 1)
    return ft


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


def parse_squad(entry: dict, picks: dict, transfers: list, history: dict | None = None,
                picks_before: dict | None = None) -> Squad:
    """Pure function (no network), so it can be tested with sample answers.

    After a Free Hit, the squad of that gameweek is temporary: the normal squad comes back next gameweek.
    So with a Free Hit, picks_before (the picks of the gameweek before) gives the real squad and bank,
    and the Free Hit transfers are ignored for purchase prices, because they are reversed too.
    """
    gw = entry["current_event"]
    free_hit = picks.get("active_chip") == "freehit" and picks_before is not None
    real = picks_before if free_hit else picks
    player_ids = [p["element"] for p in real["picks"]]
    # the most recent transfer in of each player tells us what the manager paid
    purchase = {}
    for t in sorted(transfers, key=lambda t: (t["event"], t.get("time", ""))):
        if free_hit and t["event"] == gw:
            continue
        purchase[t["element_in"]] = t["element_in_cost"]

    return Squad(gameweek=gw,
                 player_ids=player_ids,
                 bank_tenths=real["entry_history"]["bank"],
                 purchase_tenths={pid: purchase[pid] for pid in player_ids if pid in purchase},
                 active_chip=picks.get("active_chip"),
                 chips_used=[(ch["name"], ch["event"]) for ch in (history or {}).get("chips", [])],
                 free_transfers=estimate_free_transfers(history, entry.get("started_event") or 1, gw))


def fetch_squad(team_id: int) -> Squad:
    entry = _get(f"entry/{team_id}/")
    gw = entry.get("current_event")
    if not gw:
        raise ValueError("this team has not played a gameweek yet: use --squad instead")
    picks = _get(f"entry/{team_id}/event/{gw}/picks/")
    # after a Free Hit the normal squad comes back: read it from the gameweek before
    picks_before = _get(f"entry/{team_id}/event/{gw - 1}/picks/") if picks.get("active_chip") == "freehit" and gw > 1 else None
    return parse_squad(entry, picks, _get(f"entry/{team_id}/transfers/"), _get(f"entry/{team_id}/history/"), picks_before)
