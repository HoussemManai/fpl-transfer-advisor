"""
FPL pipeline, orchestrated by Airflow.

Every hour, should_run asks the pipeline whether a run is needed:
  - new data: the source repo has a commit not processed yet
  - daily refresh: the last successful run is more than 24 hours old
  - before each FPL deadline: once in the 3 hours before it (deadlines from the FPL API, so midweek gameweeks work too)
If not, it exits with 99 and Airflow marks the rest of the run as skipped.

Then each stage is its own task, so a failed stage is retried on its own:
  should_run -> extract -> load -> transform -> commit_watermark

The watermark (the file hashes) is saved by the last task only, so if any stage fails for good, the next run
sees the same files as changed and processes them again. Every stage is safe to repeat (upserts).

The pipeline code runs in its own Python environment (PIPELINE_PYTHON), so its libraries (pandas, dbt, ...)
never conflict with Airflow's. Triggering the DAG by hand skips the schedule check; the "full" option
reprocesses every file.
"""
import os
from datetime import datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Param

PYTHON = os.environ.get("PIPELINE_PYTHON", "python")
PROJECT = os.environ.get("PROJECT_DIR", "/opt/project")
RUN_ID = "{{ ti.xcom_pull(task_ids='should_run') }}"     # the run id printed by should_run


def pipeline(task_id: str, args: str, **kwargs) -> BashOperator:
    return BashOperator(task_id=task_id, bash_command=f"{PYTHON} -m ingestion {args}", cwd=PROJECT, **kwargs)


with DAG(
    dag_id="fpl_pipeline",
    description="FPL data: extract, validate and load into silver, build gold with dbt, then save the watermark",
    schedule=timedelta(hours=1),
    start_date=datetime(2026, 12, 1),
    catchup=False,                 # never replay missed hours: one up-to-date run is enough
    max_active_runs=1,             # two runs at once would race on the same files
    default_args={"retries": 2, "retry_delay": timedelta(minutes=2)},
    params={"full": Param(False, type="boolean", description="Reprocess every file (full build)")},
    tags=["fpl", "pipeline"],
) as dag:
    should_run = pipeline(
        "should_run", "should-run {% if dag_run.run_type == 'manual' %}--force{% endif %}",
        retries=0, skip_on_exit_code=99)
    # only should_run passes a value on (the run id): the other tasks push nothing to XCom
    extract = pipeline("extract", f"extract --run-id {RUN_ID} {{% if params.full %}}--full{{% endif %}}",
                       do_xcom_push=False)
    load = pipeline("load", f"load --run-id {RUN_ID}", do_xcom_push=False)
    transform = pipeline("transform", f"transform --run-id {RUN_ID}", do_xcom_push=False)
    commit_watermark = pipeline("commit_watermark", f"commit --run-id {RUN_ID}", do_xcom_push=False)

    should_run >> extract >> load >> transform >> commit_watermark
