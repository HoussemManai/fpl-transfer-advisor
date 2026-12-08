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
