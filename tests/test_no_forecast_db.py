"""
A real squad with a player FPL lists but who has no forecast yet (a new signing with no match in the data).
Uses the populated database; skipped without one (or when every listed player already has a forecast).
"""
import pytest

from advisor import service


@pytest.fixture
def newcomer():
    try:
        from ingestion.db import connect
        with connect() as conn:
            row = conn.execute(
                """select d.player_id, d.position, d.team from gold.dim_player d
                   where not exists (select 1 from gold.mart_transfer_candidates c where c.player_id = d.player_id)
                     and exists (select 1 from gold.fct_player_gameweek f where f.player_id = d.player_id)
                   order by d.player_id limit 1""").fetchone()
    except Exception as err:
        pytest.skip(f"gold not built: {type(err).__name__}")
    if row is None:
        pytest.skip("every listed player has a forecast in this data")
    return row


def test_a_real_squad_with_a_newcomer_gets_advice(newcomer):
    pid, pos, team = newcomer
    cands = service.load_candidates()
    ids, bank = service.sample_squad(cands)
    teams = cands.set_index("player_id").loc[ids, "team"]
    # swap him in for a player of the same position, keeping max 3 per club
    out = next(p for p in ids if cands.set_index("player_id").loc[p, "position"] == pos
               and ((teams == team).sum() < 3 or teams[p] == team))
    squad = [pid if p == out else p for p in ids]
    r = service.advise(squad_ids=squad, bank_tenths=bank, free_transfers=1)      # used to fail
    assert r.no_forecast == [pid]
    assert pid in r.squad_after and all(s.out_id != pid for s in r.decision.swaps)
    assert r.captain != r.candidates_by_id.loc[pid, "web_name"]
    assert r.decision.verdict in ("TRANSFER", "ROLL", "KEEP")
    with pytest.raises(ValueError, match="unknown player ids"):
        service.advise(squad_ids=squad[:-1] + [99999999], bank_tenths=bank, free_transfers=1)
