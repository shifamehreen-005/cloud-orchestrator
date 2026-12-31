"""A small Google that keeps what a command makes, and shows it the way Google does.

Written by hand from Google's references, and not from pieces.py, so that a wrong flag or a wrong field
there makes a test fail.
"""

import json
import subprocess
from dataclasses import dataclass, field
from typing import Any, Callable

from orchestrator_core.runner import RunResult

PROJECT, REGION = "demo-project", "us-central1"
ACCOUNT = "This command is authenticated as someone@example.com which is the active account specified by the [core/account] property."
GONE = f"ERROR: (gcloud.x) NOT_FOUND: Requested entity was not found. {ACCOUNT}"
NO_NET = "ERROR: gcloud crashed (ServerNotFoundError): Unable to find the server at x.googleapis.com"
REFUSED = {
    "permission": f"ERROR: (gcloud.x) PERMISSION_DENIED: Permission denied on resource (or it may not exist). {ACCOUNT}",
    "argument": "ERROR: (gcloud.x) INVALID_ARGUMENT: Request contains an invalid argument.",
    "exists": "ERROR: (gcloud.x) ALREADY_EXISTS: Resource already exists in the project.",
}


def flag(args, name, split="="):
    """{key: value} of a flag such as --labels=key=value."""
    for word in args:
        if word.startswith(f"{name}="):
            key, _, value = word[len(name) + 1:].partition(split)
            return {key: value}
    return {}


def text(args, name):
    return next((w[len(name) + 1:] for w in args if w.startswith(f"{name}=")), "")


def labels(where):
    """The label from --labels, at this path."""
    def doc(args, _n):
        shown = value = {}
        *outer, last = where.split(".")
        for key in outer:
            value[key] = {}
            value = value[key]
        value[last] = flag(args, "--labels")
        return {"name": "x", **shown}
    return doc


@dataclass
class Row:
    """One create: what the plan says, the command that makes the piece, and what Google shows then."""

    action: str
    params: dict[str, Any]
    make: str  # The first words of the command.
    look: str = ""  # "" when Google has no way to show it that we use.
    delete: str = ""
    doc: Callable[[list[str], int], dict] = lambda _a, _n: {"name": "x"}
    kind: str = ""  # When it is not named after the action.
    marked: bool = False  # It carries our mark from the first moment, so a cut-off create can still be proved.
    named_by_google: bool = False  # Its name is Google's own id, so it can't be made again under that name.
    extra: list[tuple[str, str]] = field(default_factory=list)  # Other answers the handler needs.
    typed: dict[str, str] = field(default_factory=dict)
    answer: Callable[[dict], Any] = lambda doc: doc

    @property
    def id(self) -> str:
        return self.kind or self.action


def vm(args, n):
    return {"name": "demo-vm", "id": str(8000 + n), "labels": flag(args, "--labels")}


def bq(args, _n):
    return {"kind": "x", "labels": flag(args, "--label", ":")}


VERTEX = {"endpoint": "demo-end", "model_display_name": "demo-model", "artifact_uri": "gs://demo-files/model"}
AT = f"projects/1/locations/{REGION}"
CLUSTER = json.dumps({"name": "demo-k8s", "status": "RUNNING"})
OLD_END = json.dumps([{"name": f"{AT}/endpoints/88", "displayName": "demo-end"}])
OLD_MODEL = json.dumps([{"name": f"{AT}/models/77", "displayName": "demo-model"}])

ROWS = [
    Row("artifacts.create_repo", {"repository": "demo-apps", "location": REGION}, "gcloud artifacts repositories create",
        "gcloud artifacts repositories describe", "gcloud artifacts repositories delete", labels("labels"), marked=True),
    Row("artifacts.build_image", {"repository": "demo-apps", "image": "web", "source": ".", "location": REGION}, "gcloud builds submit",
        extra=[("gcloud artifacts repositories describe", '{"format": "DOCKER"}')]),
    Row("bigquery.create_dataset", {"dataset": "demo_data"}, "bq mk", "bq show", "bq rm", bq, marked=True),
    Row("bigquery.create_table", {"dataset": "demo_data", "table": "visits", "schema_": "day:DATE"}, "bq mk", "bq show", "bq rm", bq, marked=True),
    Row("cloud_run.deploy_service", {"service": "demo-web"}, "gcloud run deploy", "gcloud run services describe", "gcloud run services delete",
        lambda a, n: {"metadata": {"name": "demo-web", "uid": f"run-{n}", "generation": 1, "labels": flag(a, "--labels")}}, marked=True),
    Row("cloud_sql.create_instance", {"instance": "demo-sql"}, "gcloud sql instances create", "gcloud sql instances describe",
        "gcloud sql instances delete", lambda _a, _n: {"name": "demo-sql", "settings": {}}, typed={"root_password": "DummyPass-123"}),
    Row("cloud_sql.create_database", {"instance": "old-sql", "database": "demo_shop"}, "gcloud sql databases create"),
    Row("compute.create_vm", {"instance": "demo-vm", "zone": "us-central1-a"}, "gcloud compute instances create",
        "gcloud compute instances describe", "gcloud compute instances delete", vm, marked=True, answer=lambda doc: [doc]),
    Row("compute.snapshot_disk", {"instance": "demo-vm", "zone": "us-central1-a", "snapshot": "demo-copy"}, "gcloud compute disks snapshot",
        "gcloud compute snapshots describe", extra=[("gcloud compute instances describe", json.dumps(
            {"name": "demo-vm", "disks": [{"boot": True, "source": "projects/demo-project/zones/us-central1-a/disks/demo-vm"}]}))]),
    Row("dataflow.launch_flex_template", {"job_name": "demo-job", "parameters": {"inputTopic": "projects/demo-project/topics/a", "outputTableSpec": "demo-project:a.b"},
                                          "temp_location": "gs://demo-files/tmp"}, "gcloud dataflow flex-template run",
        "gcloud dataflow jobs describe", "gcloud dataflow jobs cancel",
        lambda _a, n: {"id": f"2026-12-31_01-0{n}", "name": "demo-job", "currentState": "JOB_STATE_RUNNING"}, named_by_google=True,
        extra=[("gcloud dataflow jobs list", "[]")], answer=lambda doc: {"job": doc}),
    Row("dataproc.submit_pyspark_batch", {"batch": "demo-batch", "main_python_file": "gs://demo-files/a.py"}, "gcloud dataproc batches submit"),
    Row("firestore.create_db", {"database": "demo-db"}, "gcloud firestore databases create", "gcloud firestore databases describe",
        "gcloud firestore databases delete", lambda _a, n: {"name": "projects/p/databases/demo-db", "uid": f"uid-{n}", "etag": f"etag{n}=="},
        answer=lambda _doc: {"name": "projects/p/databases/demo-db/operations/x"}),
    Row("firestore.export_gcs", {"bucket": "demo-files"}, "gcloud firestore export",
        extra=[("gcloud firestore databases describe", '{"name": "x"}'), ("gcloud storage buckets describe", '{"name": "demo-files"}')]),
    Row("gke.create_autopilot_cluster", {"cluster": "demo-k8s"}, "gcloud container clusters create-auto", "gcloud container clusters describe",
        "gcloud container clusters delete", labels("resourceLabels"), marked=True),
    Row("gke.helm_install", {"cluster": "demo-k8s", "release": "demo-app", "chart": "nginx", "repo_url": "https://charts.example.com/stable"}, "helm upgrade",
        extra=[("gcloud container clusters describe", CLUSTER)]),
    Row("iam.create_sa", {"account_id": "demo-robot"}, "gcloud iam service-accounts create", "gcloud iam service-accounts describe",
        "gcloud iam service-accounts delete", lambda _a, n: {"email": "demo-robot@demo-project.iam.gserviceaccount.com", "uniqueId": str(1000 + n)}),
    Row("logging.create_sink", {"sink": "demo-logs", "dest_type": "storage", "dest_id": "demo-files", "description": "for the team"}, "gcloud logging sinks create",
        "gcloud logging sinks describe", "gcloud logging sinks delete",
        lambda a, _n: {"name": "demo-logs", "description": text(a, "--description")}, marked=True),
    Row("monitoring.create_dashboard", {"display_name": "Demo page", "bucket": "demo-files"}, "gcloud monitoring dashboards create",
        "gcloud monitoring dashboards describe", "gcloud monitoring dashboards delete",
        lambda _a, n: {"name": f"projects/1/dashboards/ab-{n}", "displayName": "Demo page"}, named_by_google=True,
        extra=[("gcloud monitoring dashboards list", "[]")]),
    Row("monitoring.create_alert", {"display_name": "Demo alert", "bucket": "demo-files", "threshold_value": 5}, "gcloud monitoring policies create",
        "gcloud monitoring policies describe", "gcloud monitoring policies delete",
        lambda _a, n: {"name": f"projects/demo-project/alertPolicies/12{n}", "displayName": "Demo alert"}, named_by_google=True,
        extra=[("gcloud monitoring policies list", "[]")]),
    Row("pubsub.create_topic", {"topic": "demo-found"}, "gcloud pubsub topics create", "gcloud pubsub topics describe",
        "gcloud pubsub topics delete", labels("labels"), marked=True),
    Row("pubsub.create_subscription", {"subscription": "demo-sub", "topic": "demo-found"}, "gcloud pubsub subscriptions create",
        "gcloud pubsub subscriptions describe", "gcloud pubsub subscriptions delete", labels("labels"), marked=True,
        extra=[("gcloud pubsub topics describe", '{"name": "projects/demo-project/topics/demo-found"}')]),
    Row("secret_manager.create_secret", {"secret_id": "db-credentials"}, "gcloud secrets create", "gcloud secrets describe", "gcloud secrets delete",
        lambda a, n: {"name": "projects/1/secrets/db-credentials", "labels": flag(a, "--labels"), "etag": f'"{n}e"'}, marked=True, typed={"value": "PLANTED-value-9"}),
    Row("secret_manager.add_version", {"secret_id": "db-credentials"}, "gcloud secrets versions add", typed={"value": "PLANTED-value-9"},
        doc=lambda _a, n: {"name": f"projects/1/secrets/db-credentials/versions/{n}"}),
    Row("storage.create_bucket", {"bucket": "demo-photos"}, "gcloud storage buckets create", "gcloud storage buckets describe",
        "gcloud storage buckets delete", lambda _a, _n: {"name": "demo-photos"}),
    Row("storage.upload_blob", {"bucket": "demo-photos", "source": "README.md", "destination": "a/readme.md"}, "gcloud storage cp",
        "gcloud storage objects describe", "gcloud storage rm",
        lambda a, n: {"name": "a/readme.md", "generation": str(1700000000 + n), "custom_fields": flag(a, "--custom-metadata")}, marked=True),
    Row("vertex.train_custom", {"job_name": "demo-train", "container_image_uri": "gcr.io/demo/train:1"}, "gcloud ai custom-jobs create",
        extra=[("gcloud ai custom-jobs list", "[]")]),
    Row("vertex.deploy_endpoint", VERTEX, "gcloud ai endpoints create", "gcloud ai endpoints describe", "gcloud ai endpoints delete",
        lambda _a, _n: {"name": f"{AT}/endpoints/99", "displayName": "demo-end"}, named_by_google=True,
        extra=[("gcloud ai models list", OLD_MODEL.replace("demo-model", "demo-model")), ("gcloud ai endpoints list", "[]")]),
    Row("vertex.deploy_endpoint", VERTEX, "gcloud ai models upload", "gcloud ai models describe", "gcloud ai models delete",
        lambda a, _n: {"name": f"{AT}/models/77", "displayName": "demo-model", "labels": flag(a, "--labels")}, kind="vertex.upload_model",
        extra=[("gcloud ai models list", "[]"), ("gcloud ai endpoints list", OLD_END), ("gcloud ai endpoints describe", f'{{"name": "{AT}/endpoints/88"}}')]),
    Row("vertex.deploy_endpoint", VERTEX, "gcloud ai endpoints deploy-model", "gcloud ai endpoints describe", "gcloud ai endpoints undeploy-model",
        lambda a, _n: {"name": f"{AT}/endpoints/88", "deployedModels": [{"id": text(a, "--deployed-model-id"), "model": f"{AT}/models/77"}]},
        kind="vertex.deploy_model", marked=True, named_by_google=True,
        extra=[("gcloud ai models list", OLD_MODEL), ("gcloud ai endpoints list", OLD_END)]),
    Row("vpc.create_network", {"network": "demo-net"}, "gcloud compute networks create", "gcloud compute networks describe",
        "gcloud compute networks delete", lambda _a, n: {"name": "demo-net", "id": str(7000 + n)}, answer=lambda doc: [doc]),
    Row("vpc.create_subnet", {"subnet": "demo-part", "network": "demo-net", "range": "10.0.0.0/24"}, "gcloud compute networks subnets create",
        "gcloud compute networks subnets describe", "gcloud compute networks subnets delete", lambda _a, n: {"name": "demo-part", "id": str(7000 + n)}, answer=lambda doc: [doc]),
    Row("vpc.create_firewall_rule", {"name": "demo-rule", "network": "demo-net", "allow": ["tcp:443"], "source_ranges": ["10.0.0.0/8"]}, "gcloud compute firewall-rules create",
        "gcloud compute firewall-rules describe", "gcloud compute firewall-rules delete", lambda _a, n: {"name": "demo-rule", "id": str(7000 + n)}, answer=lambda doc: [doc]),
    Row("vpc.create_serverless_connector", {"connector": "demo-link", "network": "demo-net", "range": "10.8.0.0/28"},
        "gcloud compute networks vpc-access connectors create", "gcloud compute networks vpc-access connectors describe",
        "gcloud compute networks vpc-access connectors delete", lambda _a, _n: {"name": "x", "network": "demo-net"}),
    Row("cloud_deploy.promote_release", {"pipeline": "demo-pipe", "release": "rel-1", "to_target": "prod"}, "gcloud deploy releases promote", extra=[
        ("gcloud deploy delivery-pipelines describe", json.dumps({"name": "demo-pipe", "serialPipeline": {"stages": [{"targetId": "prod"}]}})),
        ("gcloud deploy releases describe", json.dumps({"name": "rel-1", "renderState": "SUCCEEDED"})),
        ("gcloud deploy rollouts list", "[]")]),
]


def words(args):
    return " ".join(w for w in args if not w.startswith("-"))


class Google:
    """Has nothing from this row until its command runs. `ends` is how that command ends."""

    def __init__(self, row: Row, ends="ok", makes=True):
        self.row, self.ends, self.makes = row, ends, makes
        self.live, self.count, self.commands, self.watch = None, 0, [], None
        self.refuse_delete = ""  # What Google says to every delete.
        self.blind_after = False  # After the create, looking at it is not allowed.
        self.swap_after = False  # Right after the create somebody puts another one in its place.

    def put(self, args):
        self.count += 1
        self.live = self.row.doc(args, self.count)

    def remake(self):
        """Somebody deletes ours and makes their own under the same name."""
        self.put([])

    def label_sql(self, body):
        self.live["settings"] = {**self.live.get("settings", {}), **body["settings"]}

    def __call__(self, args, _stdin, timeout, _env):
        self.commands.append(args)
        said, row = words(args), self.row
        if said.startswith(row.make) and not (row.look and said.startswith(row.look)):
            if self.watch:
                self.watch()
            if self.makes:
                self.put(args)
            if self.swap_after:
                self.put([])
            if self.ends == "timeout":
                raise subprocess.TimeoutExpired(args, timeout)
            if self.ends != "ok":
                return RunResult(args, 1, "", self.ends)
            return RunResult(args, 0, json.dumps(row.answer(self.live or {})), "")
        if row.look and said.startswith(row.look):
            if self.blind_after and self.count:
                return RunResult(args, 1, "", REFUSED["permission"])
            if self.live is None:
                known = next((out for start, out in row.extra if said.startswith(start)), None)
                if known and row.kind != "vertex.deploy_endpoint":
                    return RunResult(args, 0, known, "")
                if row.id == "vertex.deploy_model":
                    return RunResult(args, 0, json.dumps({"name": f"{AT}/endpoints/88"}), "")
                gone = "BigQuery error in show operation: Not found: Dataset demo-project:x" if args[0] == "bq" else GONE
                return RunResult(args, 1, "", gone)
            return RunResult(args, 0, json.dumps(self.live), "")
        if row.delete and said.startswith(row.delete):
            if self.refuse_delete:
                return RunResult(args, 1, "", self.refuse_delete)
            if self.live is None:
                return RunResult(args, 1, "", GONE)
            self.live = None
            return RunResult(args, 0, "", "")
        if said.startswith("gcloud storage buckets update") and self.live is not None:
            self.live["labels"] = flag(args, "--update-labels")
            return RunResult(args, 0, "", "")
        for start, out in row.extra:
            if said.startswith(start):
                return RunResult(args, 0, out, "")
        if said.startswith("helm status"):
            return RunResult(args, 1, "", "Error: release: not found")
        if "describe" in args or "show" in args:
            return RunResult(args, 1, "", GONE)
        if "list" in args:
            return RunResult(args, 0, json.dumps([self.live] if self.live and row.action == "iam.create_sa" else []), "")
        return RunResult(args, 0, "{}", "")

    @property
    def deletes(self):
        return [c for c in self.commands if {"delete", "rm", "cancel", "undeploy-model"} & set(c)]


class Admin:
    """The Cloud SQL Admin API: sets passwords, and puts labels on the server."""

    def __init__(self, google, refuse=()):
        self.google, self.refuse, self.asked = google, refuse, ""

    def __getattr__(self, name):
        def call(**more):
            if name == "patch":
                self.asked = "patch"
                if "patch" not in self.refuse:
                    self.google.label_sql(more["body"])
            elif name in ("update", "insert"):
                self.asked = name
            return self
        return call

    def execute(self):
        if self.asked and self.asked in self.refuse:
            raise RuntimeError(f"Google refused the {self.asked}")
        return {"status": "DONE", "name": "op"}
