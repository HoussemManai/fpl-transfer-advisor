"""When Postgres is down, the commands say so in one line (exit code 2) instead of a traceback."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("command", [["ingestion", "status"], ["ingestion", "quarantine"],
                                     ["advisor", "verdict", "--squad", "1"]])
def test_database_down_gives_a_clear_message(command):
    env = {**os.environ, "POSTGRES_HOST": "127.0.0.1", "POSTGRES_PORT": "1"}    # nothing listens on port 1
    out = subprocess.run([sys.executable, "-m", *command], cwd=PROJECT, env=env,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 2
    assert "Postgres isn't reachable at 127.0.0.1:1" in out.stderr
    assert "docker compose up -d" in out.stderr
    assert "Traceback" not in out.stderr


def test_negative_examples_is_refused_before_connecting():
    env = {**os.environ, "POSTGRES_HOST": "127.0.0.1", "POSTGRES_PORT": "1"}    # no database needed
    out = subprocess.run([sys.executable, "-m", "ingestion", "quarantine", "--examples", "-1"], cwd=PROJECT,
                         env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 2
    assert "--examples must be zero or greater" in out.stderr
    assert "Postgres" not in out.stderr                     # it stopped before trying to connect
