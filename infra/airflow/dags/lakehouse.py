import json
import os
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from airflow import DAG
from airflow.exceptions import AirflowFailException
from airflow.operators.python import PythonOperator, ShortCircuitOperator


def step_request(step, run_id):
    request = Request(
        f"{os.environ['PIPELINE_URL']}/steps/{step}",
        data=json.dumps({"airflow_run_id": run_id}).encode(),
        headers={
            "Authorization": f"Bearer {os.environ['PIPELINE_TOKEN']}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=300) as response:
            return json.load(response)
    except HTTPError as exc:
        if exc.code == 422:
            failure = json.load(exc)
            raise AirflowFailException(f"Contract rejected Silver; {failure['quarantine']}") from None
        raise RuntimeError(f"Pipeline step {step} returned HTTP {exc.code}") from None


def new_bronze(run_id):
    return step_request("bronze", run_id)["pending"]


SETTINGS = {
    "start_date": datetime(2025, 1, 1, tzinfo=timezone.utc),
    "catchup": False,
    "max_active_runs": 1,
    "is_paused_upon_creation": False,
    "default_args": {"retries": 2, "retry_delay": timedelta(seconds=15)},
}


with DAG("lakehouse_cdc", schedule="* * * * *", **SETTINGS):
    bronze = ShortCircuitOperator(task_id="cdc_to_bronze", python_callable=new_bronze)
    silver = PythonOperator(task_id="bronze_to_silver", python_callable=step_request, op_kwargs={"step": "silver"})
    contract = PythonOperator(
        task_id="contract_check", python_callable=step_request, op_kwargs={"step": "contract"}, retries=0
    )
    gold = PythonOperator(task_id="silver_to_gold", python_callable=step_request, op_kwargs={"step": "gold"})
    publish = PythonOperator(task_id="publish", python_callable=step_request, op_kwargs={"step": "publish"})
    bronze >> silver >> contract >> gold >> publish


with DAG("lakehouse_documents", schedule="*/10 * * * *", **SETTINGS):
    docs_bronze = PythonOperator(
        task_id="docs_bronze", python_callable=step_request, op_kwargs={"step": "docs_bronze"}
    )
    docs_silver = PythonOperator(
        task_id="docs_silver", python_callable=step_request, op_kwargs={"step": "docs_silver"}
    )
    docs_contract = PythonOperator(
        task_id="docs_contract", python_callable=step_request,
        op_kwargs={"step": "docs_contract"}, retries=0,
    )
    docs_embed = PythonOperator(
        task_id="docs_embed", python_callable=step_request, op_kwargs={"step": "docs_embed"}
    )
    docs_bronze >> docs_silver >> docs_contract >> docs_embed
