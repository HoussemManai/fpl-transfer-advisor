"""Creates Airflow's own database ("airflow") in the existing Postgres container, once.

Airflow keeps its bookkeeping (DAG runs, task states) in a database. It lives next to the pipeline's
database ("fpl") in the same Postgres server, but separate from it. Runs before Airflow starts.
"""
import os
import time

import psycopg

params = dict(host=os.environ["POSTGRES_HOST"], port=int(os.environ["POSTGRES_PORT"]),
              user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"],
              dbname=os.environ.get("POSTGRES_DB", "fpl"), autocommit=True)

print(f"connecting to Postgres at {params['host']}:{params['port']} as {params['user']}", flush=True)
error = None
for attempt in range(30):                     # wait for Postgres to accept connections
    try:
        conn = psycopg.connect(**params)
        break
    except psycopg.OperationalError as exc:
        error = exc
        time.sleep(2)
else:
    raise SystemExit(f"Postgres is not reachable: {error}")

with conn:
    if conn.execute("SELECT 1 FROM pg_database WHERE datname = 'airflow'").fetchone():
        print("airflow database already exists")
    else:
        conn.execute("CREATE DATABASE airflow")
        print("airflow database created")
