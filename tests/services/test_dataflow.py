"""Offline tests for the Dataflow plugin. No real Google Cloud calls."""
from __future__ import annotations

import json

from orchestrator_core.registry import Cost, Maturity, RunContext, get
from orchestrator_core.results import Status
from orchestrator_core.services import dataflow
from orchestrator_core.testing import fake_runner

PROJECT = "demo-proj-1"
REGION = "us-central1"
JOB = "pipe-job"
JOB_ID = "2026-12-27_01_02_03-1234567890123456789"
TEMPLATE = "PubSub_to_BigQuery_Flex"
TEMPLATE_URI = f"gs://dataflow-templates-{REGION}/latest/flex/{TEMPLATE}"
CTX = RunContext(project=PROJECT, region=REGION)

LIST_ALL = (
    "gcloud",
    "dataflow",
    "jobs",
    "list",
    f"--region={REGION}",
    "--status=all",
    f"--project={PROJECT}",
    "--format=json",
    "--quiet",
)
DESCRIBE = ("gcloud", "dataflow", "jobs", "describe", JOB_ID)
CANCEL = ("gcloud", "dataflow", "jobs", "cancel", JOB_ID)
LAUNCH = ("gcloud", "dataflow", "flex-template", "run", JOB)


def _jobs_json(*, name: str = JOB, state: str = "Running", job_id: str = JOB_ID) -> str:
    return json.dumps([{"id": job_id, "name": name, "state": state, "type": "Streaming"}])


def _job_json(*, state: str = "Running") -> str:
    return json.dumps({"id": JOB_ID, "name": JOB, "state": state, "type": "Streaming"})


def test_actions_are_registered_paid_experimental():
    for name in (
        "dataflow.launch_flex_template",
        "dataflow.list_jobs",
        "dataflow.cancel_job",
    ):
        spec = get(name)
        assert spec is not None, name
        assert spec.cost == Cost.PAID
        assert spec.maturity == Maturity.EXPERIMENTAL
        assert spec.needs_approval is True
        assert spec.apis == ("dataflow.googleapis.com",)
        assert spec.docs
        assert "stable" not in spec.maturity.value
    assert get("dataflow.cancel_job").destructive is True
    assert get("dataflow.list_jobs").creates is False
    summary = get("dataflow.launch_flex_template").summary.lower()
    assert "data pipeline" in summary
    assert "flex template" in summary


def test_launch_success_exact_command():
    params = {"inputTopic": f"projects/{PROJECT}/topics/events", "outputTableSpec": f"{PROJECT}:ds.tbl"}
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_ALL, stdout="[]")
        fr.on(*LAUNCH, stdout=json.dumps({"job": {"id": JOB_ID, "name": JOB}}))
        result = dataflow.launch_flex_template(
            dataflow.LaunchFlexTemplate(job_name=JOB, parameters=params, temp_location="gs://demo-temp-1/tmp"),
            CTX,
        )
    assert result.status == Status.CREATED
    assert result.details["job_id"] == JOB_ID
    assert fr.commands[0] == list(LIST_ALL)
    assert fr.commands[1] == [
        "gcloud",
        "dataflow",
        "flex-template",
        "run",
        JOB,
        f"--template-file-gcs-location={TEMPLATE_URI}",
        f"--region={REGION}",
        "--max-workers=2",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
        "--parameters=inputTopic=projects/demo-proj-1/topics/events,outputTableSpec=demo-proj-1:ds.tbl",
        "--temp-location=gs://demo-temp-1/tmp",
    ]


def test_launch_already_running_is_idempotent():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_ALL, stdout=_jobs_json(state="Running"))
        result = dataflow.launch_flex_template(dataflow.LaunchFlexTemplate(job_name=JOB), CTX)
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands == [list(LIST_ALL)]


def test_launch_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_ALL, stdout="[]")
        fr.on(*LAUNCH, returncode=1, stderr="ERROR: quota exceeded")
        result = dataflow.launch_flex_template(dataflow.LaunchFlexTemplate(job_name=JOB), CTX)
    assert result.status == Status.FAILED
    assert "quota exceeded" in result.message


def test_launch_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = dataflow.launch_flex_template(dataflow.LaunchFlexTemplate(job_name="BAD_NAME"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_launch_custom_template_not_supported():
    with fake_runner(strict=True) as fr:
        result = dataflow.launch_flex_template(
            dataflow.LaunchFlexTemplate(
                job_name=JOB,
                template="gs://my-bucket/custom-template.json",
            ),
            CTX,
        )
    assert result.status == Status.NOT_SUPPORTED
    assert "Google-provided Flex templates" in result.message
    assert "PubSub_to_BigQuery_Flex" in result.message
    assert fr.commands == []


def test_launch_google_gcs_template_path_accepted():
    uri = f"gs://dataflow-templates/latest/flex/{TEMPLATE}"
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_ALL, stdout="[]")
        fr.on(*LAUNCH, stdout="{}")
        result = dataflow.launch_flex_template(
            dataflow.LaunchFlexTemplate(job_name=JOB, template=uri),
            CTX,
        )
    assert result.status == Status.CREATED
    assert f"--template-file-gcs-location={uri}" in fr.commands[1]


def test_launch_rejects_comma_in_parameter():
    with fake_runner(strict=True) as fr:
        result = dataflow.launch_flex_template(
            dataflow.LaunchFlexTemplate(job_name=JOB, parameters={"inputTopic": "a,b"}),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_launch_rejects_too_many_workers():
    with fake_runner(strict=True) as fr:
        result = dataflow.launch_flex_template(
            dataflow.LaunchFlexTemplate(job_name=JOB, max_workers=50),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_list_jobs_success_and_rerun():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "dataflow", "jobs", "list", stdout=_jobs_json())
        first = dataflow.list_jobs(dataflow.ListJobs(), CTX)
        second = dataflow.list_jobs(dataflow.ListJobs(), CTX)
    assert first.status == Status.OK
    assert second.status == Status.OK
    assert first.details["jobs"][0]["name"] == JOB
    expected = [
        "gcloud",
        "dataflow",
        "jobs",
        "list",
        f"--region={REGION}",
        "--status=all",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
    ]
    assert fr.commands[0] == expected
    assert fr.commands[1] == expected


def test_list_jobs_failure():
    with fake_runner(strict=True) as fr:
        fr.on("gcloud", "dataflow", "jobs", "list", returncode=1, stderr="ERROR: permission denied")
        result = dataflow.list_jobs(dataflow.ListJobs(), CTX)
    assert result.status == Status.FAILED
    assert "permission denied" in result.message


def test_list_jobs_bad_region_rejected():
    with fake_runner(strict=True) as fr:
        result = dataflow.list_jobs(dataflow.ListJobs(region="US CENTRAL"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_list_jobs_bad_status_rejected():
    with fake_runner(strict=True) as fr:
        result = dataflow.list_jobs(dataflow.ListJobs(status="nope"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_cancel_job_success_by_id():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE, stdout=_job_json(state="Running"))
        fr.on(*CANCEL)
        result = dataflow.cancel_job(dataflow.CancelJob(job_id=JOB_ID), CTX)
    assert result.status == Status.UPDATED
    assert fr.commands[0] == [
        "gcloud",
        "dataflow",
        "jobs",
        "describe",
        JOB_ID,
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
    ]
    assert fr.commands[1] == [
        "gcloud",
        "dataflow",
        "jobs",
        "cancel",
        JOB_ID,
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--quiet",
    ]


def test_cancel_job_by_name_lists_then_cancels():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_ALL, stdout=_jobs_json())
        fr.on(*DESCRIBE, stdout=_job_json(state="Running"))
        fr.on(*CANCEL)
        result = dataflow.cancel_job(dataflow.CancelJob(job_name=JOB), CTX)
    assert result.status == Status.UPDATED
    assert fr.commands[0] == list(LIST_ALL)
    assert fr.commands[-1] == [
        "gcloud",
        "dataflow",
        "jobs",
        "cancel",
        JOB_ID,
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--quiet",
    ]


def test_cancel_job_already_cancelled_is_idempotent():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE, stdout=_job_json(state="Cancelled"))
        result = dataflow.cancel_job(dataflow.CancelJob(job_id=JOB_ID), CTX)
    assert result.status == Status.OK
    assert "already" in result.message
    assert fr.commands == [
        [
            "gcloud",
            "dataflow",
            "jobs",
            "describe",
            JOB_ID,
            f"--region={REGION}",
            f"--project={PROJECT}",
            "--format=json",
            "--quiet",
        ]
    ]


def test_cancel_job_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE, stdout=_job_json(state="Running"))
        fr.on(*CANCEL, returncode=1, stderr="ERROR: cancel failed")
        result = dataflow.cancel_job(dataflow.CancelJob(job_id=JOB_ID), CTX)
    assert result.status == Status.FAILED
    assert "cancel failed" in result.message


def test_cancel_job_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = dataflow.cancel_job(dataflow.CancelJob(job_name="--evil"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_cancel_job_bad_id_rejected():
    with fake_runner(strict=True) as fr:
        result = dataflow.cancel_job(dataflow.CancelJob(job_id="--force"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_handlers_never_enable_apis():
    with fake_runner(strict=True) as fr:
        fr.on(*LIST_ALL, stdout="[]")
        fr.on(*LAUNCH, stdout="{}")
        dataflow.launch_flex_template(dataflow.LaunchFlexTemplate(job_name=JOB), CTX)
    for cmd in fr.commands:
        assert cmd[:3] != ["gcloud", "services", "enable"]
