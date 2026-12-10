"""The run-state file that lets Airflow run each stage as a separate task."""
from ingestion import stages as st
from ingestion.extract import ChangedFile


def test_state_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(st, "state_path", lambda run_id: tmp_path / f"{run_id}.json")
    changed = [ChangedFile("By Gameweek/GW14/player_gameweek_stats.csv", "abc123", 679, False),
               ChangedFile("teams.csv", "def456", 20, True)]
    st.save_state("run-1", "b9997517d297", changed, 156)
    commit, back, checked = st.read_state("run-1")
    assert commit == "b9997517d297" and checked == 156
    assert back == changed                                   # same files, hashes, rows and flags


def test_no_changes_is_saved_too(tmp_path, monkeypatch):
    monkeypatch.setattr(st, "state_path", lambda run_id: tmp_path / f"{run_id}.json")
    st.save_state("run-2", "b9997517d297", [], 156)
    assert st.read_state("run-2")[1] == []                   # load and commit then do nothing
