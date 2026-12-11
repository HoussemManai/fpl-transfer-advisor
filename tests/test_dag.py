"""The Airflow DAG loads and has the right shape. Skipped where Airflow isn't installed (it runs in its own container)."""
from pathlib import Path

import pytest

airflow = pytest.importorskip("airflow.sdk")   # the real Airflow, not just any folder named airflow

DAGS = Path(__file__).parent.parent / "orchestration" / "dags"


@pytest.fixture(scope="module")
def dag():
    from airflow.dag_processing.dagbag import DagBag
    bag = DagBag(dag_folder=str(DAGS))
    assert not bag.import_errors, bag.import_errors
    return bag.dags["fpl_pipeline"]


def test_stages_run_in_order(dag):
    order = ["should_run", "extract", "load", "transform", "commit_watermark"]
    for a, b in zip(order, order[1:]):
        assert b in dag.get_task(a).downstream_task_ids


def test_watermark_is_the_last_step(dag):
    assert dag.get_task("commit_watermark").downstream_task_ids == set()


def test_schedule_check_can_skip_the_run(dag):
    assert dag.get_task("should_run").skip_on_exit_code == [99]


def test_one_run_at_a_time_and_retries(dag):
    assert dag.max_active_runs == 1 and not dag.catchup
    assert dag.get_task("load").retries == 2


def test_only_should_run_pushes_to_xcom(dag):
    assert dag.get_task("should_run").do_xcom_push
    for task_id in ("extract", "load", "transform", "commit_watermark"):
        assert not dag.get_task(task_id).do_xcom_push
