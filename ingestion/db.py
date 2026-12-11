"""Database connection and the run log (one row per stage per run)."""
import psycopg

from .config import settings


DB_DOWN_HINT = ("Postgres isn't reachable at {host}:{port}. Is Docker running? Start the database with "
                "`docker compose up -d` and check it with `docker compose ps` (fpl-postgres should be healthy).")


def db_down_message(err: Exception) -> str:
    from .config import settings
    return DB_DOWN_HINT.format(host=settings.pg_host, port=settings.pg_port) + f"\n(details: {str(err).strip().splitlines()[0]})"


def connect() -> psycopg.Connection:
    # every session in UTC, like the FPL deadlines (the dashboard converts to local time)
    return psycopg.connect(host=settings.pg_host, port=settings.pg_port, dbname=settings.pg_db,
                           user=settings.pg_user, password=settings.pg_password, options="-c TimeZone=UTC")


def log_stage_start(conn, run_id, stage: str, source_commit: str | None = None) -> None:
    # an upsert: when Airflow retries a stage of the same run, its row is reset instead of failing on the key
    conn.execute(
        """INSERT INTO meta.pipeline_run_log (run_id, stage, source_commit, status) VALUES (%s, %s, %s, 'running')
           ON CONFLICT (run_id, stage) DO UPDATE SET status = 'running', started_at = now(), finished_at = NULL,
               error_message = NULL, source_commit = EXCLUDED.source_commit""",
        (run_id, stage, source_commit))
    conn.commit()


def log_stage_end(conn, run_id, stage: str, status: str, error: str | None = None, **counts) -> None:
    """status: success / failed / skipped. counts: source_commit, files_checked, files_changed, rows_read, ..."""
    sets = ", ".join(f"{k} = %({k})s" for k in counts)
    conn.execute(
        f"UPDATE meta.pipeline_run_log SET finished_at = now(), status = %(status)s, error_message = %(error)s"
        f"{', ' + sets if sets else ''} WHERE run_id = %(run_id)s AND stage = %(stage)s",
        {"run_id": run_id, "stage": stage, "status": status, "error": error, **counts})
    conn.commit()
