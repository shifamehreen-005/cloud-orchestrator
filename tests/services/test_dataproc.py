"""Offline tests for the Dataproc plugin. No real Google Cloud calls."""
from __future__ import annotations

import json

from orchestrator_core.registry import Cost, Maturity, RunContext, get
from orchestrator_core.results import Status
from orchestrator_core.services import dataproc
from orchestrator_core.testing import fake_runner

PROJECT = "demo-proj-1"
REGION = "us-central1"
BATCH = "spark-job"
CLUSTER = "spark-cl"
PYFILE = "gs://demo-code-1/jobs/wordcount.py"
CTX = RunContext(project=PROJECT, region=REGION)

DESCRIBE_BATCH = ("gcloud", "dataproc", "batches", "describe", BATCH)
SUBMIT = ("gcloud", "dataproc", "batches", "submit", "pyspark", PYFILE)
DESCRIBE_CLUSTER = ("gcloud", "dataproc", "clusters", "describe", CLUSTER)
DELETE_CLUSTER = ("gcloud", "dataproc", "clusters", "delete", CLUSTER)

BATCH_NOT_FOUND = (
    f"ERROR: (gcloud.dataproc.batches.describe) NOT_FOUND: Batch '{BATCH}' not found"
)
CLUSTER_NOT_FOUND = (
    f"ERROR: (gcloud.dataproc.clusters.describe) NOT_FOUND: Cluster '{CLUSTER}' not found"
)


def _batch_json(state: str = "RUNNING") -> str:
    return json.dumps({"name": f"projects/{PROJECT}/locations/{REGION}/batches/{BATCH}", "state": state})


def _cluster_json() -> str:
    return json.dumps({"clusterName": CLUSTER, "status": {"state": "RUNNING"}})


def test_actions_are_registered_paid_experimental():
    for name in ("dataproc.submit_pyspark_batch", "dataproc.delete_dataproc_cluster"):
        spec = get(name)
        assert spec is not None, name
        assert spec.cost == Cost.PAID
        assert spec.maturity == Maturity.EXPERIMENTAL
        assert spec.needs_approval is True
        assert spec.apis == ("dataproc.googleapis.com",)
        assert spec.docs
    assert get("dataproc.delete_dataproc_cluster").destructive is True
    summary = get("dataproc.submit_pyspark_batch").summary.lower()
    assert "spark batch" in summary
    assert "pyspark" in summary


def test_submit_success_exact_command():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_BATCH, returncode=1, stderr=BATCH_NOT_FOUND)
        fr.on(*SUBMIT, stdout=_batch_json("PENDING"))
        result = dataproc.submit_pyspark_batch(
            dataproc.SubmitPysparkBatch(batch=BATCH, main_python_file=PYFILE, deps_bucket="demo-deps-1"),
            CTX,
        )
    assert result.status == Status.CREATED
    assert fr.commands[0] == [
        "gcloud",
        "dataproc",
        "batches",
        "describe",
        BATCH,
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
    ]
    assert fr.commands[1] == [
        "gcloud",
        "dataproc",
        "batches",
        "submit",
        "pyspark",
        PYFILE,
        f"--batch={BATCH}",
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--async",
        "--format=json",
        "--quiet",
        "--deps-bucket=demo-deps-1",
    ]


def test_submit_already_exists():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_BATCH, stdout=_batch_json())
        result = dataproc.submit_pyspark_batch(
            dataproc.SubmitPysparkBatch(batch=BATCH, main_python_file=PYFILE),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands == [
        [
            "gcloud",
            "dataproc",
            "batches",
            "describe",
            BATCH,
            f"--region={REGION}",
            f"--project={PROJECT}",
            "--format=json",
            "--quiet",
        ]
    ]


def test_submit_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_BATCH, returncode=1, stderr=BATCH_NOT_FOUND)
        fr.on(*SUBMIT, returncode=1, stderr="ERROR: quota exceeded")
        result = dataproc.submit_pyspark_batch(
            dataproc.SubmitPysparkBatch(batch=BATCH, main_python_file=PYFILE),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "quota exceeded" in result.message


def test_submit_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = dataproc.submit_pyspark_batch(
            dataproc.SubmitPysparkBatch(batch="BAD_NAME", main_python_file=PYFILE),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_submit_short_batch_id_rejected():
    with fake_runner(strict=True) as fr:
        result = dataproc.submit_pyspark_batch(
            dataproc.SubmitPysparkBatch(batch="ab", main_python_file=PYFILE),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_submit_local_file_not_supported():
    with fake_runner(strict=True) as fr:
        result = dataproc.submit_pyspark_batch(
            dataproc.SubmitPysparkBatch(batch=BATCH, main_python_file="wordcount.py"),
            CTX,
        )
    assert result.status == Status.NOT_SUPPORTED
    assert "gcloud storage cp" in result.message
    assert "gs://" in result.message
    assert fr.commands == []


def test_delete_cluster_success_exact_command():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_CLUSTER, stdout=_cluster_json())
        fr.on(*DELETE_CLUSTER)
        result = dataproc.delete_dataproc_cluster(
            dataproc.DeleteDataprocCluster(cluster=CLUSTER),
            CTX,
        )
    assert result.status == Status.DELETED
    assert fr.commands[0] == [
        "gcloud",
        "dataproc",
        "clusters",
        "describe",
        CLUSTER,
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
    ]
    assert fr.commands[1] == [
        "gcloud",
        "dataproc",
        "clusters",
        "delete",
        CLUSTER,
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--async",
        "--quiet",
    ]


def test_delete_cluster_already_absent():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_CLUSTER, returncode=1, stderr=CLUSTER_NOT_FOUND)
        result = dataproc.delete_dataproc_cluster(
            dataproc.DeleteDataprocCluster(cluster=CLUSTER),
            CTX,
        )
    assert result.status == Status.DELETED
    assert "already absent" in result.message
    assert fr.commands == [
        [
            "gcloud",
            "dataproc",
            "clusters",
            "describe",
            CLUSTER,
            f"--region={REGION}",
            f"--project={PROJECT}",
            "--format=json",
            "--quiet",
        ]
    ]


def test_delete_cluster_failure():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_CLUSTER, stdout=_cluster_json())
        fr.on(*DELETE_CLUSTER, returncode=1, stderr="ERROR: permission denied")
        result = dataproc.delete_dataproc_cluster(
            dataproc.DeleteDataprocCluster(cluster=CLUSTER),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "permission denied" in result.message


def test_delete_cluster_bad_name_rejected():
    with fake_runner(strict=True) as fr:
        result = dataproc.delete_dataproc_cluster(
            dataproc.DeleteDataprocCluster(cluster="Cluster_1"),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_handlers_never_enable_apis():
    with fake_runner(strict=True) as fr:
        fr.on(*DESCRIBE_BATCH, returncode=1, stderr=BATCH_NOT_FOUND)
        fr.on(*SUBMIT, stdout=_batch_json())
        dataproc.submit_pyspark_batch(
            dataproc.SubmitPysparkBatch(batch=BATCH, main_python_file=PYFILE),
            CTX,
        )
    for cmd in fr.commands:
        assert cmd[:3] != ["gcloud", "services", "enable"]
