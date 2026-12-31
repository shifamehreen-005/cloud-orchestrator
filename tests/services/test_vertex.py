"""Offline tests for the Vertex AI plugin. No real Google Cloud or Gemini calls."""
from __future__ import annotations

import json

import pytest

from orchestrator_core.registry import Cost, Maturity, RunContext, get
from orchestrator_core.results import Status
from orchestrator_core.services import vertex
from orchestrator_core.testing import fake_runner

PROJECT = "demo-proj-1"
REGION = "us-central1"
JOB = "train-job-1"
ENDPOINT = "serve-endpoint"
MODEL = "iris-model"
ARTIFACT = "gs://demo-artifacts-1/iris"
CONTAINER = "us-docker.pkg.dev/demo-proj-1/train/trainer:latest"
PACKAGE = "gs://demo-artifacts-1/trainer.tar.gz"
INPUT = "gs://demo-artifacts-1/batch/in.jsonl"
OUTPUT = "gs://demo-artifacts-1/batch/out"
IMAGE = vertex.DEFAULT_SERVING_IMAGE
CTX = RunContext(project=PROJECT, region=REGION)

LIST_JOBS = (
    "gcloud",
    "ai",
    "custom-jobs",
    "list",
    f"--region={REGION}",
    f"--project={PROJECT}",
    f"--filter=displayName={JOB}",
    "--format=json",
    "--quiet",
)
LIST_MODELS = (
    "gcloud",
    "ai",
    "models",
    "list",
    f"--region={REGION}",
    f"--project={PROJECT}",
    f"--filter=displayName={MODEL}",
    "--format=json",
    "--quiet",
)
LIST_ENDPOINTS = (
    "gcloud",
    "ai",
    "endpoints",
    "list",
    f"--region={REGION}",
    f"--project={PROJECT}",
    f"--filter=displayName={ENDPOINT}",
    "--format=json",
    "--quiet",
)


class FakeJob:
    def __init__(self, display_name="", state="JOB_STATE_SUCCEEDED", resource_name=""):
        self.display_name = display_name
        self.state = state
        self.resource_name = resource_name or "projects/demo-proj-1/locations/us-central1/batchPredictionJobs/1"
        self.name = self.resource_name


class FakeBatch:
    def __init__(self):
        self.jobs = []
        self.created = []
        self.inited = None
        self.fail = None

        client = self

        class BatchPredictionJob:
            @staticmethod
            def list(filter=None, project=None, location=None):
                client.created.append(("list", filter, project, location))
                return list(client.jobs)

            @staticmethod
            def create(**kwargs):
                if client.fail:
                    raise client.fail
                client.created.append(("create", kwargs))
                return FakeJob(
                    display_name=kwargs["job_display_name"],
                    state="JOB_STATE_PENDING",
                    resource_name="projects/demo-proj-1/locations/us-central1/batchPredictionJobs/99",
                )

        self.BatchPredictionJob = BatchPredictionJob

    def init(self, **kwargs):
        self.inited = kwargs


@pytest.fixture
def fake_batch():
    client = FakeBatch()
    vertex.set_batch_factory(lambda: client)
    yield client
    vertex.set_batch_factory(None)


def test_actions_are_registered_paid_experimental_and_need_approval():
    names = [
        "vertex.train_custom",
        "vertex.deploy_endpoint",
        "vertex.batch_predict",
        "vertex.delete_endpoint",
    ]
    for name in names:
        spec = get(name)
        assert spec is not None, name
        assert spec.cost == Cost.PAID
        assert spec.maturity == Maturity.EXPERIMENTAL
        assert spec.maturity != Maturity.STABLE
        assert spec.needs_approval is True
        assert spec.docs
    assert get("vertex.delete_endpoint").destructive is True
    assert "train a model" in get("vertex.train_custom").summary.lower()
    assert "serve predictions" in get("vertex.deploy_endpoint").summary.lower()
    fields = vertex.TrainCustom.model_fields
    assert "python_package_uri" not in fields
    assert "python_package_uris" in fields


def test_train_container_success_exact_commands():
    with fake_runner() as fr:
        fr.on(*LIST_JOBS, stdout="[]")
        fr.on(
            "gcloud",
            "ai",
            "custom-jobs",
            "create",
            stdout=json.dumps({"name": f"projects/{PROJECT}/locations/{REGION}/customJobs/11"}),
        )
        result = vertex.train_custom(
            vertex.TrainCustom(job_name=JOB, container_image_uri=CONTAINER),
            CTX,
        )
    assert result.status == Status.CREATED
    assert fr.commands[0] == list(LIST_JOBS)
    assert fr.commands[1] == [
        "gcloud",
        "ai",
        "custom-jobs",
        "create",
        f"--display-name={JOB}",
        f"--region={REGION}",
        f"--project={PROJECT}",
        f"--worker-pool-spec=machine-type=e2-standard-4,replica-count=1,container-image-uri={CONTAINER}",
        "--format=json",
        "--quiet",
    ]
    assert not any("python_package_uri=" in part and "python_package_uris=" not in part for part in fr.commands[1])


def test_train_python_package_uses_plural_flag():
    with fake_runner() as fr:
        fr.on(*LIST_JOBS, stdout="[]")
        result = vertex.train_custom(
            vertex.TrainCustom(
                job_name=JOB,
                python_package_uris=PACKAGE,
                python_module="trainer.task",
                executor_image_uri=CONTAINER,
            ),
            CTX,
        )
    assert result.status == Status.CREATED
    create = fr.commands[1]
    assert f"--python-package-uris={PACKAGE}" in create
    assert any("python-module=trainer.task" in part for part in create)
    assert any("executor-image-uri=" in part for part in create)


def test_train_already_exists():
    with fake_runner() as fr:
        fr.on(
            *LIST_JOBS,
            stdout=json.dumps(
                [{"displayName": JOB, "name": "projects/x/locations/y/customJobs/1", "state": "JOB_STATE_RUNNING"}]
            ),
        )
        result = vertex.train_custom(
            vertex.TrainCustom(job_name=JOB, container_image_uri=CONTAINER),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands == [list(LIST_JOBS)]


def test_train_failure():
    with fake_runner() as fr:
        fr.on(*LIST_JOBS, stdout="[]")
        fr.on("gcloud", "ai", "custom-jobs", "create", returncode=1, stderr="ERROR: quota")
        result = vertex.train_custom(
            vertex.TrainCustom(job_name=JOB, container_image_uri=CONTAINER),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "quota" in result.message


def test_train_rejects_bad_name_and_missing_package_args():
    with fake_runner() as fr:
        bad = vertex.train_custom(
            vertex.TrainCustom(job_name="-bad", container_image_uri=CONTAINER),
            CTX,
        )
        missing = vertex.train_custom(vertex.TrainCustom(job_name=JOB), CTX)
    assert bad.status == Status.FAILED
    assert missing.status == Status.FAILED
    assert "container_image_uri" in missing.message
    assert fr.commands == []


def test_deploy_success_exact_commands():
    with fake_runner() as fr:
        fr.on(*LIST_MODELS, stdout="[]")
        fr.on(
            "gcloud",
            "ai",
            "models",
            "upload",
            stdout=json.dumps({"name": f"projects/{PROJECT}/locations/{REGION}/models/55"}),
        )
        fr.on(*LIST_ENDPOINTS, stdout="[]")
        fr.on(
            "gcloud",
            "ai",
            "endpoints",
            "create",
            stdout=json.dumps({"name": f"projects/{PROJECT}/locations/{REGION}/endpoints/77"}),
        )
        fr.on(
            "gcloud",
            "ai",
            "endpoints",
            "describe",
            "77",
            stdout=json.dumps({"name": "77", "deployedModels": []}),
        )
        result = vertex.deploy_endpoint(
            vertex.DeployEndpoint(
                endpoint=ENDPOINT,
                model_display_name=MODEL,
                artifact_uri=ARTIFACT,
            ),
            CTX,
        )
    assert result.status == Status.CREATED
    assert fr.commands[0] == list(LIST_MODELS)
    assert fr.commands[1] == [
        "gcloud",
        "ai",
        "models",
        "upload",
        f"--display-name={MODEL}",
        f"--artifact-uri={ARTIFACT}",
        f"--container-image-uri={IMAGE}",
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
    ]
    assert fr.commands[2] == list(LIST_ENDPOINTS)
    assert fr.commands[3] == [
        "gcloud",
        "ai",
        "endpoints",
        "create",
        f"--display-name={ENDPOINT}",
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
    ]
    assert fr.commands[4][:5] == ["gcloud", "ai", "endpoints", "describe", "77"]
    assert fr.commands[5] == [
        "gcloud",
        "ai",
        "endpoints",
        "deploy-model",
        "77",
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--model=55",
        f"--display-name={MODEL}",
        "--machine-type=n1-standard-2",
        "--min-replica-count=1",
        "--max-replica-count=1",
        "--traffic-split=0=100",
        "--quiet",
    ]


def test_deploy_already_exists():
    with fake_runner() as fr:
        fr.on(
            *LIST_MODELS,
            stdout=json.dumps(
                [{"displayName": MODEL, "name": f"projects/{PROJECT}/locations/{REGION}/models/55"}]
            ),
        )
        fr.on(
            *LIST_ENDPOINTS,
            stdout=json.dumps(
                [{"displayName": ENDPOINT, "name": f"projects/{PROJECT}/locations/{REGION}/endpoints/77"}]
            ),
        )
        fr.on(
            "gcloud",
            "ai",
            "endpoints",
            "describe",
            "77",
            stdout=json.dumps(
                {
                    "deployedModels": [
                        {"id": "1", "model": f"projects/{PROJECT}/locations/{REGION}/models/55"}
                    ]
                }
            ),
        )
        result = vertex.deploy_endpoint(
            vertex.DeployEndpoint(
                endpoint=ENDPOINT,
                model_display_name=MODEL,
                artifact_uri=ARTIFACT,
            ),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert not any(cmd[1:4] == ["ai", "endpoints", "deploy-model"] for cmd in fr.commands)


def test_deploy_failure():
    with fake_runner() as fr:
        fr.on(*LIST_MODELS, returncode=1, stderr="ERROR: permission denied")
        result = vertex.deploy_endpoint(
            vertex.DeployEndpoint(
                endpoint=ENDPOINT,
                model_display_name=MODEL,
                artifact_uri=ARTIFACT,
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "permission denied" in result.message


def test_deploy_rejects_bad_name():
    with fake_runner() as fr:
        result = vertex.deploy_endpoint(
            vertex.DeployEndpoint(
                endpoint="bad name",
                model_display_name=MODEL,
                artifact_uri=ARTIFACT,
            ),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_batch_predict_success(fake_batch):
    with fake_runner() as fr:
        result = vertex.batch_predict(
            vertex.BatchPredict(
                job_name=JOB,
                model="55",
                input_uri=INPUT,
                output_uri=OUTPUT,
            ),
            CTX,
        )
    assert result.status == Status.CREATED
    assert fake_batch.inited == {"project": PROJECT, "location": REGION}
    create = [row for row in fake_batch.created if row[0] == "create"][0][1]
    assert create["job_display_name"] == JOB
    assert create["model_name"] == "55"
    assert create["gcs_source"] == INPUT
    assert create["gcs_destination_prefix"] == OUTPUT
    assert create["sync"] is False
    assert create["max_replica_count"] == 1
    assert create["project"] == PROJECT
    assert create["location"] == REGION
    assert fr.commands == []


def test_batch_predict_looks_up_display_name(fake_batch):
    with fake_runner() as fr:
        fr.on(
            *LIST_MODELS,
            stdout=json.dumps(
                [{"displayName": MODEL, "name": f"projects/{PROJECT}/locations/{REGION}/models/55"}]
            ),
        )
        result = vertex.batch_predict(
            vertex.BatchPredict(
                job_name=JOB,
                model=MODEL,
                input_uri=INPUT,
                output_uri=OUTPUT,
            ),
            CTX,
        )
    assert result.status == Status.CREATED
    create = [row for row in fake_batch.created if row[0] == "create"][0][1]
    assert create["model_name"] == "55"
    assert fr.commands[0] == list(LIST_MODELS)


def test_batch_already_exists(fake_batch):
    fake_batch.jobs = [FakeJob(display_name=JOB, state="JOB_STATE_RUNNING")]
    with fake_runner():
        result = vertex.batch_predict(
            vertex.BatchPredict(job_name=JOB, model="55", input_uri=INPUT, output_uri=OUTPUT),
            CTX,
        )
    assert result.status == Status.EXISTS_OWNED
    assert not any(row[0] == "create" for row in fake_batch.created)


def test_batch_failure(fake_batch):
    fake_batch.fail = RuntimeError("batch quota exceeded")
    with fake_runner():
        result = vertex.batch_predict(
            vertex.BatchPredict(job_name=JOB, model="55", input_uri=INPUT, output_uri=OUTPUT),
            CTX,
        )
    assert result.status == Status.FAILED
    assert "quota exceeded" in result.message


def test_batch_rejects_bad_name(fake_batch):
    with fake_runner() as fr:
        result = vertex.batch_predict(
            vertex.BatchPredict(job_name="-bad", model="55", input_uri=INPUT, output_uri=OUTPUT),
            CTX,
        )
    assert result.status == Status.FAILED
    assert fr.commands == []
    assert fake_batch.created == []


def test_batch_missing_client_is_not_supported(monkeypatch):
    vertex.set_batch_factory(None)

    def boom():
        raise RuntimeError(vertex.AIPLATFORM_MISSING)

    monkeypatch.setattr(vertex, "_batch_client", boom)
    with fake_runner():
        result = vertex.batch_predict(
            vertex.BatchPredict(job_name=JOB, model="55", input_uri=INPUT, output_uri=OUTPUT),
            CTX,
        )
    assert result.status == Status.NOT_SUPPORTED
    assert "google-cloud-aiplatform is not installed" in result.message
    assert "pip install" in result.message


def test_delete_success_undeploys_then_deletes():
    with fake_runner() as fr:
        fr.on(
            *LIST_ENDPOINTS,
            stdout=json.dumps(
                [{"displayName": ENDPOINT, "name": f"projects/{PROJECT}/locations/{REGION}/endpoints/77"}]
            ),
        )
        fr.on(
            "gcloud",
            "ai",
            "endpoints",
            "describe",
            "77",
            stdout=json.dumps({"deployedModels": [{"id": "88"}]}),
        )
        result = vertex.delete_endpoint(vertex.DeleteEndpoint(endpoint=ENDPOINT), CTX)
    assert result.status == Status.DELETED
    assert fr.commands[0] == list(LIST_ENDPOINTS)
    assert fr.commands[1] == [
        "gcloud",
        "ai",
        "endpoints",
        "describe",
        "77",
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--format=json",
        "--quiet",
    ]
    assert fr.commands[2] == [
        "gcloud",
        "ai",
        "endpoints",
        "undeploy-model",
        "77",
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--deployed-model-id=88",
        "--quiet",
    ]
    assert fr.commands[3] == [
        "gcloud",
        "ai",
        "endpoints",
        "delete",
        "77",
        f"--region={REGION}",
        f"--project={PROJECT}",
        "--quiet",
    ]


def test_delete_already_absent():
    with fake_runner() as fr:
        fr.on(*LIST_ENDPOINTS, stdout="[]")
        result = vertex.delete_endpoint(vertex.DeleteEndpoint(endpoint=ENDPOINT), CTX)
    assert result.status == Status.DELETED
    assert fr.commands == [list(LIST_ENDPOINTS)]


def test_delete_failure():
    with fake_runner() as fr:
        fr.on(
            *LIST_ENDPOINTS,
            stdout=json.dumps(
                [{"displayName": ENDPOINT, "name": f"projects/{PROJECT}/locations/{REGION}/endpoints/77"}]
            ),
        )
        fr.on(
            "gcloud",
            "ai",
            "endpoints",
            "describe",
            "77",
            stdout=json.dumps({"deployedModels": []}),
        )
        fr.on("gcloud", "ai", "endpoints", "delete", returncode=1, stderr="ERROR: still in use")
        result = vertex.delete_endpoint(vertex.DeleteEndpoint(endpoint=ENDPOINT), CTX)
    assert result.status == Status.FAILED
    assert "still in use" in result.message


def test_delete_rejects_bad_name():
    with fake_runner() as fr:
        result = vertex.delete_endpoint(vertex.DeleteEndpoint(endpoint="bad name"), CTX)
    assert result.status == Status.FAILED
    assert fr.commands == []
