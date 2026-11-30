"""Tests for the extract logic that doesn't need a database or the network."""
from pathlib import Path

from ingestion.extract import copy_atomic, count_rows, detect_changes, sha256_of


def test_new_file_is_detected():
    assert detect_changes({"a.csv": "h1"}, {}) == ["a.csv"]


def test_unchanged_file_is_skipped():
    assert detect_changes({"a.csv": "h1"}, {"a.csv": "h1"}) == []


def test_changed_old_gameweek_is_detected():
    # the source rewrites past gameweeks: same file, new content -> must be reprocessed
    current = {"By Gameweek/GW11/player_gameweek_stats.csv": "new", "players.csv": "same"}
    previous = {"By Gameweek/GW11/player_gameweek_stats.csv": "old", "players.csv": "same"}
    assert detect_changes(current, previous) == ["By Gameweek/GW11/player_gameweek_stats.csv"]


def test_hash_changes_when_content_changes(tmp_path: Path):
    f = tmp_path / "x.csv"
    f.write_text("id,minutes\n1,90\n")
    first = sha256_of(f)
    f.write_text("id,minutes\n1,89\n")
    assert sha256_of(f) != first


def test_row_count_excludes_header(tmp_path: Path):
    f = tmp_path / "x.csv"
    f.write_text("id,minutes\n1,90\n2,45\n")
    assert count_rows(f) == 2


def test_header_only_file_has_zero_rows(tmp_path: Path):
    f = tmp_path / "future.csv"
    f.write_text("id,minutes\n")
    assert count_rows(f) == 0


def test_copy_is_complete_and_leaves_no_temp_file(tmp_path: Path):
    src = tmp_path / "src.csv"
    src.write_text("id\n1\n")
    dst = tmp_path / "raw" / "commit=abc" / "GW1" / "src.csv"
    copy_atomic(src, dst)
    assert dst.read_text() == "id\n1\n"
    assert not list(dst.parent.glob("*.tmp"))
