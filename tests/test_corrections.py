"""
Source corrections: silver must always match the latest version of each source file.

Cases:
- a shot credited to a player on Monday, the source removes the player on Tuesday -> the player loses the credit
- a file goes from 10 shots to 9 -> silver has 9, and reloading the same file keeps 9
- a valid shot and a broken copy with the same key -> the valid one is kept, whichever comes first
- a file that suddenly loses most of its rows, or becomes header-only -> the run stops instead of deleting
  (a broken download?); a future gameweek file that has always been empty is just skipped
- a full reload removes rows loaded before lineage existed, but keeps (and flags) the rows of a file that
  disappeared from the source, until the deletion is confirmed for that file

The first tests need no database. The others load into Postgres inside a transaction that is rolled back
at the end (force_rollback), so the real data is untouched. They are skipped without a database (CI starts one).
"""
import uuid

import pandas as pd
import pytest

from ingestion import load as ld
from ingestion.validate import SPECS, Refs, validate

MATCH = "test-correction-match"
PATH = "GW99/shots.csv"            # a made-up gameweek, never in the real data
PLAYER = 999999


def shots(n: int = 10, no_player: tuple = ()) -> pd.DataFrame:
    """n shots of one match, all by PLAYER except the shot indexes in no_player."""
    return pd.DataFrame([dict(match_id=MATCH, shot_index=str(i), player_id="" if i in no_player else str(PLAYER),
                              minute=str(i * 5), situation="OpenPlay", outcome="Saved", xg="0.1")
                         for i in range(1, n + 1)])


def with_broken_copy(valid_first: bool) -> pd.DataFrame:
    """Ten valid shots plus a copy of shot 1 without its player, before or after the valid one."""
    good, broken = shots(), shots().head(1).assign(player_id="")
    parts = [good.head(1), broken] if valid_first else [broken, good.head(1)]
    return pd.concat(parts + [good.iloc[1:]], ignore_index=True)


# --- without a database -------------------------------------------------------------------------

@pytest.mark.parametrize("valid_first", [True, False])
def test_valid_row_wins_over_a_broken_copy_in_any_order(valid_first):
    good, bad = validate(with_broken_copy(valid_first), SPECS["shots"], Refs(), 99)
    assert len(good) == 10 and len(bad) == 1
    assert bad._failed_rule.tolist() == ["shot without player"]          # the broken copy, never the valid row
    assert good[good.shot_index == 1].player_id.tolist() == [PLAYER]


def test_two_valid_copies_keep_the_first():
    raw = pd.concat([shots(), shots().head(1).assign(minute="99")], ignore_index=True)
    good, bad = validate(raw, SPECS["shots"], Refs(), 99)
    assert bad._failed_rule.tolist() == ["duplicate key"]
    assert good[good.shot_index == 1].minute.tolist() == [5]


# --- with Postgres ------------------------------------------------------------------------------

@pytest.fixture
def db(monkeypatch, tmp_path):
    try:
        from ingestion.db import connect
        conn = connect()
        ld.ensure_schema(conn)                 # adds the lineage column if this database predates it
    except Exception as err:
        pytest.skip(f"database not available: {err}")
    monkeypatch.setattr(ld, "ensure_schema", lambda c: None)   # it commits; the test must stay rolled back
    (tmp_path / "GW99").mkdir()

    def load_version(df: pd.DataFrame, commit: str, full: bool = False):
        df.to_csv(tmp_path / PATH, index=False)
        return ld.load(conn, uuid.uuid4(), tmp_path, [PATH], commit, full=full)

    def count(where: str = "", params: tuple = ()):
        return conn.execute(f"SELECT count(*) FROM silver.shots WHERE match_id = %s {where}",
                            (MATCH, *params)).fetchone()[0]

    # everything the test writes happens inside this transaction, which is always rolled back:
    # the real tables are never changed, whatever the test does or wherever it fails
    with conn.transaction(force_rollback=True):
        yield conn, load_version, count
    conn.close()


def test_withdrawn_player_loses_the_credit(db):
    conn, load_version, count = db
    load_version(shots(), "monday")
    assert count("AND player_id = %s", (PLAYER,)) == 10
    res = load_version(shots(no_player=(1,)), "tuesday")                 # shot 1 lost its player
    assert res.rows_quarantined == 1
    assert count("AND player_id = %s", (PLAYER,)) == 9
    assert count("AND shot_index = 1") == 0
    assert conn.execute("SELECT count(*) FROM meta.quarantine_records WHERE source_file = %s "
                        "AND commit_sha = 'tuesday'", (PATH,)).fetchone()[0] == 1


def test_withdrawn_shot_is_removed_and_a_rerun_changes_nothing(db):
    conn, load_version, count = db
    load_version(shots(10), "monday")
    assert count() == 10
    res = load_version(shots(9), "tuesday")                              # the source removed shot 10
    assert res.rows_removed == 1 and count() == 9
    res = load_version(shots(9), "tuesday")                              # same file again: idempotent
    assert res.rows_removed == 0 and count() == 9


@pytest.mark.parametrize("valid_first", [True, False])
def test_broken_copy_never_removes_the_valid_shot(db, valid_first):
    conn, load_version, count = db
    load_version(shots(), "monday")
    load_version(with_broken_copy(valid_first), "tuesday")
    assert count() == 10
    assert count("AND shot_index = 1 AND player_id = %s", (PLAYER,)) == 1


def test_a_file_that_lost_most_rows_stops_the_run(db):
    conn, load_version, count = db
    load_version(shots(30), "monday")
    with pytest.raises(ld.ShrunkFile):
        load_version(shots(5), "tuesday")                                # 5 of 30 left: a broken download?
    assert count() == 30


def test_a_file_that_became_empty_stops_the_run(db):
    conn, load_version, count = db
    load_version(shots(30), "monday")
    with pytest.raises(ld.ShrunkFile, match="now empty"):
        load_version(shots(30).head(0), "tuesday")                       # header only, no rows
    assert count() == 30                                                 # the last good data is kept


def test_a_future_gameweek_that_was_always_empty_is_skipped(db):
    conn, load_version, count = db
    res = load_version(shots(30).head(0), "monday")                      # never had rows: normal
    assert res.files_loaded == 0 and count() == 0


def test_full_reload_removes_rows_no_file_contains(db):
    conn, load_version, count = db
    load_version(shots(10), "monday")
    conn.execute("INSERT INTO silver.shots (match_id, shot_index, player_id, source_file) "
                 "VALUES (%s, 500, %s, NULL)", (MATCH, PLAYER))          # a row loaded before lineage existed
    load_version(shots(10), "monday")                                    # normal run: not touched
    assert count() == 11
    load_version(shots(10), "monday", full=True)                         # full reload: every file was read
    assert count() == 10                                                 # (rolled back with the rest of the test)


# --- a run that stops after writing silver, then the source reverts --------------------------------

def test_interrupted_load_then_source_reverts_leaves_the_right_value(db):
    from ingestion import extract as ex
    conn, load_version, count = db
    minute_of_shot_1 = lambda: conn.execute("SELECT minute FROM silver.shots WHERE match_id = %s AND shot_index = 1",
                                            (MATCH,)).fetchone()[0]
    v90 = shots(10).assign(minute=lambda d: d.minute.where(d.shot_index != "1", "90"))
    v89 = v90.assign(minute=lambda d: d.minute.where(d.shot_index != "1", "89"))
    h90, h89 = "hash-of-the-90-version", "hash-of-the-89-version"
    done = lambda h: [ex.ChangedFile(PATH, h, 10, False)]

    # a successful run with the 90 version: silver and watermark agree
    load_version(v90, "c1")
    ex.commit_state(conn, done(h90), "c1")
    assert minute_of_shot_1() == 90 and ex.pending_paths(conn) == set()

    # the source changes 90 -> 89; the run writes silver, then stops before saving the watermark
    assert ex.files_to_process({PATH: h89}, ex.load_state(conn), ex.pending_paths(conn)) == [PATH]
    load_version(v89, "c2")
    assert minute_of_shot_1() == 89 and ex.pending_paths(conn) == {PATH}

    # the source reverts to 90: same hash as the watermark, so by hash alone nothing changed...
    assert ex.detect_changes({PATH: h90}, ex.load_state(conn)) == []
    # ...but the file is pending, so the next run reprocesses it
    assert ex.files_to_process({PATH: h90}, ex.load_state(conn), ex.pending_paths(conn)) == [PATH]
    load_version(v90, "c3")
    ex.commit_state(conn, done(h90), "c3")
    assert minute_of_shot_1() == 90                                     # PostgreSQL holds the source's value
    assert ex.pending_paths(conn) == set()


def test_a_rejected_file_is_not_marked_pending(db):
    from ingestion import extract as ex
    conn, load_version, count = db
    load_version(shots(30), "c1")
    ex.commit_state(conn, [ex.ChangedFile(PATH, "h", 30, False)], "c1")
    with pytest.raises(ld.ShrunkFile):
        load_version(shots(5), "c2")                                   # rolled back as a whole
    assert ex.pending_paths(conn) == set()


# --- a source file disappears --------------------------------------------------------------------

OTHER = "GW98/shots.csv"


def fake_source(db, monkeypatch, tmp_path):
    """A fake source checkout with two shot files, run through the real extract, load and watermark."""
    from ingestion import extract as ex
    from ingestion.config import Settings
    conn, _, count = db

    class TwoFiles(Settings):
        def tracked_files(self):
            return [PATH, OTHER]

    fake = TwoFiles(data_dir=tmp_path / "data")
    monkeypatch.setattr(ex, "settings", fake)
    for t in ("meta.pipeline_state", "meta.pending_files", "meta.missing_files"):
        conn.execute(f"DELETE FROM {t}")             # only the two test files are known (rolled back at the end)
    src = fake.source_dir / "data" / fake.season

    def write(rel, df):
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(src / rel, index=False)

    def run(commit, full=False):
        changed, _ = ex.extract(conn, commit, full=full)
        if changed:
            ld.load(conn, uuid.uuid4(), ex.raw_commit_dir(commit), [c.path for c in changed], commit, full=full)
            ex.commit_state(conn, changed, commit)
        return [c.path for c in changed]

    flagged = lambda: [r[0] for r in conn.execute("SELECT source_path FROM meta.missing_files ORDER BY 1")]
    other = shots(5).assign(match_id="test-correction-other")
    write(PATH, shots(10))
    write(OTHER, other)
    return conn, ex, count, write, run, flagged, src, other


@pytest.fixture
def source(db, monkeypatch, tmp_path):
    """The fake source after one successful run."""
    conn, ex, count, write, run, flagged, src, other = parts = fake_source(db, monkeypatch, tmp_path)
    assert run("c1") == [OTHER, PATH] and count() == 10
    return parts


def test_missing_file_keeps_its_rows_on_normal_and_full_runs(source):
    conn, ex, count, write, run, flagged, src, other = source
    (src / PATH).unlink()                                               # the file disappears
    run("c2")
    assert flagged() == [PATH] and count() == 10                        # flagged, rows kept
    run("c3", full=True)                                                # --full used to delete them
    assert flagged() == [PATH] and count() == 10
    write(PATH, shots(10))                                              # it comes back unchanged
    assert run("c4") == [] and count() == 10 and flagged() == []        # nothing to do, unflagged


def test_confirmed_deletion_then_identical_file_restores_every_row_once(source):
    conn, ex, count, write, run, flagged, src, other = source
    with pytest.raises(ld.NotConfirmable):
        ld.confirm_deleted(conn, PATH)                                  # still in the source: refused
    (src / PATH).unlink()
    run("c2")
    with pytest.raises(ld.NotConfirmable):
        ld.confirm_deleted(conn, OTHER)                                 # confirmation is per file
    assert ld.confirm_deleted(conn, PATH) == 10                        # confirmed: rows and hash removed
    assert count() == 0 and flagged() == [] and PATH not in ex.load_state(conn)
    write(PATH, shots(10))                                              # the identical file comes back
    assert run("c5") == [PATH]                                          # seen as new, not as "unchanged"
    assert count() == 10
    assert conn.execute("SELECT count(DISTINCT shot_index) FROM silver.shots WHERE match_id = %s",
                        (MATCH,)).fetchone()[0] == 10                   # every row, exactly once
    assert conn.execute("SELECT count(*) FROM silver.shots WHERE match_id = 'test-correction-other'"
                        ).fetchone()[0] == 5                            # the other file is untouched


def test_file_removed_after_an_interrupted_first_load_is_flagged_and_kept(db, monkeypatch, tmp_path):
    conn, ex, count, write, run, flagged, src, other = fake_source(db, monkeypatch, tmp_path)
    # the first run writes silver, then stops before the watermark is saved
    changed, _ = ex.extract(conn, "c1")
    ld.load(conn, uuid.uuid4(), ex.raw_commit_dir("c1"), [c.path for c in changed], "c1")
    assert count() == 10 and ex.load_state(conn) == {} and ex.pending_paths(conn) == {OTHER, PATH}
    (src / PATH).unlink()                                               # then the file disappears
    run("c2")
    assert flagged() == [PATH] and count() == 10                        # flagged (used to be invisible), kept
    run("c3", full=True)
    assert flagged() == [PATH] and count() == 10
    assert ld.confirm_deleted(conn, PATH) == 10                        # explicit confirmation works
    assert count() == 0 and flagged() == [] and PATH not in ex.pending_paths(conn)
    write(PATH, shots(10))                                              # the same CSV comes back
    assert run("c4") == [PATH]
    assert count() == 10 and conn.execute(
        "SELECT count(DISTINCT shot_index) FROM silver.shots WHERE match_id = %s", (MATCH,)).fetchone()[0] == 10
    assert flagged() == [] and ex.pending_paths(conn) == set()


def test_file_restored_unchanged_after_an_interrupted_first_load_has_no_duplicates(db, monkeypatch, tmp_path):
    conn, ex, count, write, run, flagged, src, other = fake_source(db, monkeypatch, tmp_path)
    changed, _ = ex.extract(conn, "c1")
    ld.load(conn, uuid.uuid4(), ex.raw_commit_dir("c1"), [c.path for c in changed], "c1")   # stops here
    (src / PATH).unlink()
    run("c2")
    write(PATH, shots(10))                                              # back without any confirmation
    assert PATH in run("c3")                                            # still pending: reprocessed
    assert count() == 10 and flagged() == [] and ex.pending_paths(conn) == set()
