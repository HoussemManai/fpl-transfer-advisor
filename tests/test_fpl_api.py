"""The FPL API reader, tested with small sample answers (no network, no real team)."""
from advisor.fpl_api import parse_squad

ENTRY = {"current_event": 12}
PICKS = {
    "picks": [{"element": i} for i in range(1, 16)],
    "entry_history": {"bank": 15},
    "active_chip": None,
}
TRANSFERS = [
    {"event": 3, "element_in": 5, "element_in_cost": 60},
    {"event": 8, "element_in": 5, "element_in_cost": 64},    # sold and bought back later: this price counts
    {"event": 9, "element_in": 99, "element_in_cost": 80},   # bought then sold again: not in the squad
]


def test_reads_squad_bank_and_gameweek():
    s = parse_squad(ENTRY, PICKS, TRANSFERS)
    assert s.gameweek == 12
    assert s.player_ids == list(range(1, 16))
    assert s.bank_tenths == 15
    assert s.active_chip is None


def test_purchase_price_is_the_latest_transfer_in():
    s = parse_squad(ENTRY, PICKS, TRANSFERS)
    assert s.purchase_tenths == {5: 64}      # 99 is not in the squad; others were owned since the start


def test_active_chip_is_passed_on():
    s = parse_squad(ENTRY, {**PICKS, "active_chip": "wildcard"}, [])
    assert s.active_chip == "wildcard"


def test_chips_already_played_are_read_from_the_history():
    history = {"chips": [{"name": "wildcard", "time": "2026-09-12T10:00:00Z", "event": 4},
                         {"name": "bboost", "time": "2026-10-24T10:00:00Z", "event": 9}]}
    s = parse_squad(ENTRY, PICKS, TRANSFERS, history)
    assert s.chips_used == [("wildcard", 4), ("bboost", 9)]


def test_no_history_means_no_chips_used():
    assert parse_squad(ENTRY, PICKS, TRANSFERS).chips_used == []


def test_after_a_free_hit_the_normal_squad_is_used():
    free_hit_picks = {"picks": [{"element": i} for i in range(101, 116)],      # temporary squad
                      "entry_history": {"bank": 0}, "active_chip": "freehit"}
    normal_picks = {"picks": [{"element": i} for i in range(1, 16)],            # squad of the week before
                    "entry_history": {"bank": 15}, "active_chip": None}
    transfers = [{"event": 8, "element_in": 5, "element_in_cost": 64},
                 {"event": 12, "element_in": 5, "element_in_cost": 70}]         # 12 = the Free Hit week: ignored
    s = parse_squad(ENTRY, free_hit_picks, transfers, picks_before=normal_picks)
    assert s.player_ids == list(range(1, 16))
    assert s.bank_tenths == 15
    assert s.purchase_tenths == {5: 64}
    assert s.active_chip == "freehit"


# --- free transfers, worked out from the history -----------------------------------------------------

from advisor.fpl_api import estimate_free_transfers


def history(transfers: dict, costs: dict | None = None, chips: list | None = None, last: int = 14) -> dict:
    """transfers / costs: gameweek -> number made / hit points paid."""
    costs = costs or {}
    return {"current": [{"event": gw, "event_transfers": transfers.get(gw, 0),
                         "event_transfers_cost": costs.get(gw, 0)} for gw in range(1, last + 1)],
            "chips": [{"name": n, "event": gw} for n, gw in (chips or [])]}


def test_two_rolled_weeks_give_three_free_transfers():
    # one transfer every week up to GW12, none in GW13 and GW14: 1 + 1 + 1 = 3 for GW15
    h = history({gw: 1 for gw in range(2, 13)})
    assert estimate_free_transfers(h, 1, 14) == 3


def test_saved_transfers_stop_at_five():
    assert estimate_free_transfers(history({}), 1, 14) == 5


def test_a_hit_tells_exactly_how_many_were_free():
    # GW14: 3 transfers and one -4 hit, so he had 2 free: none left, 1 for GW15
    h = history({gw: 1 for gw in range(2, 14)} | {14: 3}, costs={14: 4})
    assert estimate_free_transfers(h, 1, 14) == 1


def test_wildcard_and_free_hit_weeks_keep_the_saved_transfers_without_adding_one():
    # 2 saved going into GW13, wildcard in GW13 (8 changes, free): still 2 for GW14, none used, 3 for GW15
    h = history({gw: 1 for gw in range(2, 12)} | {13: 8}, chips=[("wildcard", 13)])
    assert estimate_free_transfers(h, 1, 14) == 3


def test_free_hit_in_the_last_gameweek_keeps_the_count():
    # 1 transfer in GW13 (had 1, so 0 left, +1 = 1 for GW14), Free Hit in GW14: still 1 for GW15, as the app shows
    h = history({gw: 1 for gw in range(2, 14)} | {14: 10}, chips=[("freehit", 14)])
    assert estimate_free_transfers(h, 1, 14) == 1


def test_fpl_example_four_saved_before_a_free_hit_stay_four():
    # 0 transfers GW26-GW28 after using all in GW25 -> 4 for GW29 (1 after GW25 + 3), Free Hit GW29 -> still 4 for GW30
    h = history({gw: 1 for gw in range(2, 26)}, chips=[("freehit", 29)], last=29)
    assert estimate_free_transfers(h, 1, 28) == 4
    assert estimate_free_transfers(h, 1, 29) == 4


def test_a_late_joiner_starts_with_one_after_his_first_gameweek():
    h = history({12: 15}, last=14)                       # joined in GW12: building the squad is free
    assert estimate_free_transfers(h, 12, 14) == 3


def test_no_history_means_unknown():
    assert estimate_free_transfers(None, 1, 14) is None

