"""
Transform stage: run dbt (models + tests) to build the curated (gold) layer.

Runs on every pipeline run, even when no source file changed, because the projection window
depends on the clock: once a deadline passes, the next three gameweeks are different.
"""
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .config import settings

DBT_DIR = Path(__file__).resolve().parent.parent / "dbt"


def dbt_executable() -> str:
    """The dbt installed next to the running Python (its venv), else the one on PATH.
    In the Airflow container the pipeline's venv is not on PATH, so a bare "dbt" is not found."""
    here = Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt")
    return str(here) if here.exists() else "dbt"


@dataclass
class DbtResult:
    ok: bool
    passed: int
    warned: int
    errors: int
    summary: str


def run_dbt() -> DbtResult:
    env = {**os.environ,
           "POSTGRES_HOST": settings.pg_host, "POSTGRES_PORT": str(settings.pg_port),
           "POSTGRES_DB": settings.pg_db, "POSTGRES_USER": settings.pg_user,
           "POSTGRES_PASSWORD": settings.pg_password,
           "DBT_SEND_ANONYMOUS_USAGE_STATS": "False"}
    proc = subprocess.run([dbt_executable(), "build", "--project-dir", str(DBT_DIR), "--profiles-dir", str(DBT_DIR)],
                          env=env, capture_output=True, text=True)
    out = re.sub(r"\x1b\[[0-9;]*m", "", proc.stdout)            # strip colour codes
    m = re.search(r"PASS=(\d+) WARN=(\d+) ERROR=(\d+)", out)
    passed, warned, errors = (int(x) for x in m.groups()) if m else (0, 0, 1)
    failed_lines = [l.strip() for l in out.splitlines()
                    if (" ERROR " in l or " FAIL " in l) and "PASS=" not in l][:5]
    summary = f"dbt build: {passed} passed, {warned} warnings, {errors} errors"
    if failed_lines:
        summary += " | " + " | ".join(failed_lines)
    elif not m:                                                  # dbt stopped before its summary
        tail = (out + proc.stderr).strip().splitlines()[-5:]
        summary += " | " + " | ".join(l.strip() for l in tail)
    return DbtResult(proc.returncode == 0, passed, warned, errors, summary)
