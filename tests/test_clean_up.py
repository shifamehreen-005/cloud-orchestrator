"""Clean-up removes only what this session made, checks first, and checks after."""

import json
import re
import time
from dataclasses import replace

import pytest

from orchestrator_core import clean_up, ledger, pieces
from orchestrator_core.registry import discover, get
from orchestrator_core.runner import RunResult, set_backend

PROJECT = "demo-project"
NOW = time.time()

# One of each kind: what finds it, and how Google names it.
WHERE = {
    "artifacts.create_repo": ({"repository": "demo-apps", "location": "us-central1"}, "projects/demo-project/locations/us-central1/repositories/demo-apps"),
    "bigquery.create_dataset": ({"dataset": "demo_data"}, "demo-project:demo_data"),
    "bigquery.create_table": ({"dataset": "demo_data", "table": "visits"}, "demo-project:demo_data.visits"),
    "cloud_run.deploy_service": ({"service": "demo-web", "region": "us-central1"}, "demo-web"),
    "cloud_sql.create_instance": ({"instance": "demo-sql"}, "demo-sql"),
    "compute.create_vm": ({"instance": "demo-vm", "zone": "us-central1-a"}, "demo-vm"),
    "dataflow.launch_flex_template": ({"job_id": "2026-12-31_01-02", "region": "us-central1"}, "demo-job"),
    "firestore.create_db": ({"database": "(default)"}, "(default)"),
    "gke.create_autopilot_cluster": ({"cluster": "demo-k8s", "region": "us-central1"}, "demo-k8s"),
    "iam.create_sa": ({"account_id": "demo-robot"}, "demo-robot@demo-project.iam.gserviceaccount.com"),
    "logging.create_sink": ({"sink": "demo-logs"}, "demo-logs"),
    "monitoring.create_dashboard": ({"dashboard_id": "ab-1"}, "projects/1/dashboards/ab-1"),
    "monitoring.create_alert": ({"policy": "12"}, "projects/demo-project/alertPolicies/12"),
    "pubsub.create_topic": ({"topic": "demo-found"}, "demo-found"),
    "pubsub.create_subscription": ({"subscription": "demo-sub", "topic": "demo-found"}, "demo-sub"),
    "secret_manager.create_secret": ({"secret_id": "demo-key"}, "demo-key"),
    "storage.create_bucket": ({"bucket": "demo-photos"}, "demo-photos"),
    "storage.upload_blob": ({"bucket": "demo-photos", "file": "a/cat.png"}, "gs://demo-photos/a/cat.png"),
    "vertex.deploy_endpoint": ({"endpoint": "123", "region": "us-central1"}, "demo-model"),
    "vertex.upload_model": ({"model": "77", "region": "us-central1"}, "demo-model"),
    "vertex.deploy_model": ({"endpoint": "123", "deployed_model": "5", "region": "us-central1"}, "demo-model"),
    "vpc.create_network": ({"network": "demo-net"}, "demo-net"),
    "vpc.create_subnet": ({"subnet": "demo-part", "region": "us-central1"}, "demo-part"),
    "vpc.create_firewall_rule": ({"name": "demo-rule"}, "demo-rule"),
    "vpc.create_serverless_connector": ({"connector": "demo-link", "region": "us-central1"}, "demo-link"),
}
REMOVED = [a for a in WHERE if a != "vpc.create_serverless_connector"]  # Nothing can prove that one.
CONNECTOR = "vpc.create_serverless_connector"


def piece(action, name=None, where=None, **more):
    known = WHERE.get(action, ({}, "demo-thing"))
    where, name = known[0] if where is None else where, name or known[1]
    kind = pieces.KINDS[action]
    proof = {"id": "4242"} if kind.uid else {"mark": "ab12"} if kind.mark else {}
    return ledger.Piece(f"{action}:{name}:{sorted(where.items())}", action, name, PROJECT, "us-central1", where, "free", NOW - 5, NOW,
                        **{"proof": proof, **more})


def answer(item, mark="ab12", uid="4242"):
    """What Google shows for this piece, with every field a check looks at."""
    kind, where = pieces.KINDS[item.action], {**item.where, "project": PROJECT}
    now = {
        "id": where.get("job_id") or uid, "uid": uid, "uniqueId": uid, "generation": uid, "etag": "x1", "currentState": "JOB_STATE_RUNNING", "network": f"https://x/networks/{where.get('network')}",
        "email": item.name, "name": item.name, "topic": f"projects/{PROJECT}/topics/{where.get('topic')}",
    }
    if item.action.startswith("vertex."):
        now["name"] = f"projects/1/locations/us-central1/endpoints/{where.get('endpoint')}"
    if item.action == "vertex.deploy_model":
        now["deployedModels"] = [{"id": where["deployed_model"]}]
    if kind.uid == "metadata.uid":
        now["metadata"] = {"uid": uid}
    if kind.mark == "description":
        now["description"] = f"for the team (cloud-orchestrator-id={mark})"
    elif kind.mark:
        *outer, last = kind.mark.split(".")
        spot = now
        for key in outer:
            spot = spot.setdefault(key, {})
        spot[last] = {"cloud-orchestrator-id": mark}
    return now


class Cloud:
    """A small Google Cloud that remembers what was deleted."""

    def __init__(self, *items):
        self.there = {item.id: (item, json.dumps(answer(item))) for item in items}
        self.commands, self.refuse, self.slow, self.unreadable = [], set(), set(), {}

    def __call__(self, args, _stdin, _timeout, _env):
        self.commands.append(args)
        for item, shown in list(self.there.values()):
            if args == pieces.look_command(item.action, item.where, PROJECT):
                text = self.unreadable.get(item.id)
                return RunResult(args, 1, "", text) if text else RunResult(args, 0, shown, "")
            if {"describe", "show"} & set(args) and self.names(args, item):
                return RunResult(args, 0, shown, "")  # The delete action takes its own look.
            if self.deletes(args, item):
                if item.id in self.refuse:
                    return RunResult(args, 1, "", "ERROR: (gcloud.x) HTTPError 409: it is not empty")
                if item.id not in self.slow:
                    del self.there[item.id]
                return RunResult(args, 0, "", "")
        if {"delete", "rm", "cancel"} & set(args):
            return RunResult(args, 1, "", "ERROR: (gcloud.x) HTTPError 404: gone")
        if "list" in args:
            accounts = [{"email": i.name} for i, _ in self.there.values() if i.action == "iam.create_sa"]
            return RunResult(args, 0, json.dumps(accounts), "")
        return RunResult(args, 1, "", "BigQuery error in show operation: Not found: Table a" if args[0] == "bq" else "ERROR: (gcloud.x) NOT_FOUND: gone")

    @staticmethod
    def names(args, item):
        """The command names exactly this piece."""
        names = [v for k, v in item.where.items() if k not in ("region", "location", "zone", "bucket", "dataset", "network", "topic")] or [item.name]
        if item.action in ("storage.create_bucket", "bigquery.create_dataset", "vpc.create_network", "pubsub.create_topic"):
            names = [item.name]
        words = [re.sub(r"^(gs://|--database=)", "", word) for word in args]
        kind = {"storage.create_bucket": "buckets", "pubsub.create_topic": "topics", "bigquery.create_dataset": "--dataset",
                "vpc.create_network": "networks", "vpc.create_subnet": "subnets"}.get(item.action)
        return (kind is None or kind in args) and any(
            word in (names[0], item.name) or word.endswith((f"/{names[-1]}", f".{names[-1]}")) for word in words)

    def deletes(self, args, item):
        return bool({"delete", "rm", "cancel", "undeploy-model"} & set(args)) and self.names(args, item)

    @property
    def deleted(self):
        return [c for c in self.commands if {"delete", "rm", "cancel", "undeploy-model"} & set(c)]


@pytest.fixture
def cloud():
    made = []

    def make(*items):
        made.append(Cloud(*items))
        set_backend(made[-1])
        return made[-1]

    yield make
    set_backend(None)


def remove(book, items=None, **more):
    return clean_up.clean_up(book, [p.id for p in (items if items is not None else book.pieces)], **more)


def said(results):
    return [(r.piece.action, r.outcome) for r in results]


# --- every kind ---


@pytest.mark.parametrize("action", REMOVED)
def test_each_kind_is_removed_and_checked(cloud, action):
    mine = piece(action)
    google, book = cloud(mine), ledger.Ledger(None, [mine])
    [result] = remove(book)
    assert (result.status, result.outcome) == ("gone", "removed"), result.message
    assert book.pieces == [] and len(google.deleted) == 1
    look = pieces.look_command(action, mine.where, PROJECT)
    assert google.commands[0] == look and google.commands[-1] == look  # Before and after.


@pytest.mark.parametrize("action", WHERE)
def test_each_kind_can_be_gone_already(cloud, action):
    google, book = cloud(), ledger.Ledger(None, [piece(action)])
    [result] = remove(book)
    assert (result.status, result.outcome) == ("gone", "gone")
    assert book.pieces == [] and google.deleted == []


@pytest.mark.parametrize("words", ["ERROR: (gcloud.x) PERMISSION_DENIED: Permission denied (or it may not exist)", "bq: command not found", "ERROR: (gcloud.x) HTTPError 403: not found or no access", "ERROR: (gcloud.x) You do not currently have an active account selected."])
@pytest.mark.parametrize("action", ["storage.create_bucket", "pubsub.create_topic", "bigquery.create_table"])
def test_a_piece_we_cannot_check_is_left_alone(cloud, action, words):
    mine = piece(action)
    google, book = cloud(mine), ledger.Ledger(None, [mine])
    google.unreadable[mine.id] = words
    [result] = remove(book)
    assert (result.status, result.outcome) == ("failed", "left") and "left it alone" in result.message
    assert google.deleted == [] and book.pieces == [mine]


@pytest.mark.parametrize("action", [a for a in REMOVED if not pieces.KINDS[a].itself])
def test_a_piece_someone_else_made_under_the_same_name_is_left_alone(cloud, action):
    mine = piece(action)
    google, book = cloud(mine), ledger.Ledger(None, [mine])
    google.there[mine.id] = (mine, json.dumps(answer(mine, "cd34", "4343")))
    [result] = remove(book)
    assert (result.status, result.outcome) == ("failed", "left") and "not the one I made" in result.message
    assert google.deleted == [] and book.pieces == [mine]


def test_a_piece_without_a_proof_is_never_deleted(cloud):
    items = [piece(CONNECTOR), *(piece(a, proof={}) for a in REMOVED if not pieces.KINDS[a].itself)]
    google, book = cloud(*items), ledger.Ledger(None, items)
    assert {r.outcome for r in remove(book)} == {"by_hand"} and google.deleted == [] and len(book.pieces) == len(items)
    assert all("Check this one yourself" in row["note"] and not row["can_remove"] for row in clean_up.standing(book))


def test_one_that_can_cost_money_and_has_no_proof_is_said_in_red():
    rows = clean_up.standing(ledger.Ledger(None, [replace(piece(CONNECTOR), cost="paid"), piece("pubsub.create_topic", proof={}), SERVER]))
    assert [bool(row["warning"]) for row in rows] == [True, False, False]


@pytest.mark.parametrize("shown", ["", "[]", "{}", "not json"])
def test_an_answer_that_shows_nothing_is_not_a_yes(cloud, shown):
    mine = piece("storage.create_bucket")
    google = cloud(mine)
    google.there[mine.id] = (mine, shown)
    assert said(remove(ledger.Ledger(None, [mine]))) == [("storage.create_bucket", "left")]
    assert google.deleted == []


def test_every_action_that_makes_something_is_known_here():
    makes = {name for name, action in discover().items() if action.creates}
    changes = {"cloud_run.update_env", "firestore.set_ttl"}  # They change a setting. Nothing new is made.
    assert makes - changes <= set(pieces.KINDS)
    for name, kind in pieces.KINDS.items():
        assert (get(name) or name in pieces.PARTS["vertex.deploy_endpoint"]) and (not kind.delete or (get(kind.delete).destructive and kind.look)), name
        assert not kind.delete or name in WHERE, f"{name} has no test here"


def test_every_look_only_reads():
    for action, (where, _name) in WHERE.items():
        command = pieces.look_command(action, where, PROJECT)
        assert ({"describe", "show"} & set(command)) and not {"delete", "rm", "cancel", "update"} & set(command)
        assert f"--project={PROJECT}" in command or f"--project_id={PROJECT}" in command
        assert "--quiet" in command and "--format=json" in command


# --- more than one ---


def test_the_newest_goes_first(cloud):
    net, part, vm = piece("vpc.create_network"), piece("vpc.create_subnet"), piece("compute.create_vm")
    google, book = cloud(net, part, vm), ledger.Ledger(None, [net, part, vm])
    assert [r.piece for r in remove(book)] == [vm, part, net]
    assert [c[2] for c in google.deleted] == ["instances", "networks", "networks"]


def test_only_what_was_asked_for_is_touched(cloud):
    keep, go = piece("pubsub.create_topic"), piece("storage.create_bucket")
    google, book = cloud(keep, go), ledger.Ledger(None, [keep, go])
    remove(book, [go])
    assert book.pieces == [keep] and not any("topics" in c for c in google.commands)


def test_an_id_that_is_not_on_the_list_is_refused_before_anything_runs(cloud):
    mine = piece("storage.create_bucket")
    google = cloud(mine)
    with pytest.raises(clean_up.NotOnTheList):
        clean_up.clean_up(ledger.Ledger(None, [mine]), [mine.id, "demo-photos"])
    assert google.commands == []


def test_one_that_fails_stays_and_the_rest_go_on(cloud):
    topic, bucket = piece("pubsub.create_topic"), piece("storage.create_bucket")
    google, book = cloud(topic, bucket), ledger.Ledger(None, [topic, bucket])
    google.refuse.add(bucket.id)
    results = remove(book)
    assert [(r.status, r.outcome) for r in results] == [("failed", "failed"), ("gone", "removed")]
    assert "files" in results[0].message and book.pieces == [bucket]


def test_a_delete_google_has_not_finished_is_not_called_gone(cloud):
    database = piece("firestore.create_db")
    google, book = cloud(database), ledger.Ledger(None, [database])
    google.slow.add(database.id)
    [result] = remove(book)
    assert (result.status, result.outcome) == ("failed", "asked") and book.pieces == [database]
    google.there.clear()
    assert said(remove(book)) == [("firestore.create_db", "gone")] and book.pieces == []


def test_a_crash_on_one_piece_does_not_stop_the_rest(cloud, monkeypatch):
    topic, bucket = piece("pubsub.create_topic"), piece("storage.create_bucket")
    cloud(topic)
    monkeypatch.setitem(pieces.KINDS, "storage.create_bucket", pieces.Kind(("bucket",), "storage.delete_bucket", look=lambda _w: ["x"] if _w["project"] == "x" else 1 / 0, mark="labels"))
    results = remove(ledger.Ledger(None, [topic, bucket]))
    assert [r.outcome for r in results] == ["left", "removed"]


# --- what goes with something else ---


SERVER = piece("cloud_sql.create_instance")
SHOP = piece("cloud_sql.create_database", "demo_shop", {"instance": "demo-sql", "database": "demo_shop"})
OTHER_SHOP = piece("cloud_sql.create_database", "demo_shop", {"instance": "users-own-sql", "database": "demo_shop"})


def test_a_database_goes_with_the_server_we_made(cloud):
    google, book = cloud(SERVER), ledger.Ledger(None, [SERVER, SHOP])
    assert said(remove(book)) == [("cloud_sql.create_database", "removed"), ("cloud_sql.create_instance", "removed")]
    assert book.pieces == [] and len(google.deleted) == 1


def test_it_stays_listed_when_the_server_stays(cloud):
    google, book = cloud(SERVER), ledger.Ledger(None, [SERVER, SHOP])
    google.refuse.add(SERVER.id)
    assert {r.status for r in remove(book)} == {"failed"}
    assert len(book.pieces) == 2


def test_a_server_that_goes_takes_its_databases_off_even_when_only_the_server_was_named(cloud):
    cloud(SERVER)
    book = ledger.Ledger(None, [SERVER, SHOP])
    assert len(remove(book, [SERVER])) == 2 and book.pieces == []


def test_a_database_on_a_server_you_already_had_is_yours_to_delete(cloud):
    google, book = cloud(SERVER), ledger.Ledger(None, [SERVER, OTHER_SHOP])
    [result] = remove(book, [OTHER_SHOP])
    assert (result.status, result.outcome) == ("by_hand", "by_hand") and "Google Cloud" in result.message
    assert google.commands == [] and len(book.pieces) == 2


def test_the_list_says_which_ones_we_can_remove():
    snapshot = piece("compute.snapshot_disk", "demo-copy", {"snapshot": "demo-copy"})
    rows = clean_up.standing(ledger.Ledger(None, [SERVER, SHOP, OTHER_SHOP, snapshot]))
    assert [(r["name"], r["can_remove"]) for r in rows] == [("demo-sql", True), ("demo_shop", True), ("demo_shop", False), ("demo-copy", False)]
    assert all(set(r) >= {"id", "action", "label", "name", "cost", "console_url", "can_remove", "note"} for r in rows)
    assert rows[0]["label"] == "SQL database server" and "demo-sql" in rows[0]["console_url"]
    assert "with" in rows[1]["note"] and "Google Cloud" in rows[2]["note"]


# --- limits ---


def test_practice_mode_removes_nothing(cloud, monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    mine = piece("storage.create_bucket")
    google, book = cloud(mine), ledger.Ledger(None, [mine])
    [result] = remove(book)
    assert result.status == "failed" and "Practice mode" in result.message
    assert google.commands == [] and book.pieces == [mine]


def test_a_project_that_is_not_allowed_is_left_alone(cloud, monkeypatch):
    monkeypatch.setenv("ALLOWED_PROJECTS", "another-project")
    mine = piece("storage.create_bucket")
    google = cloud(mine)
    assert said(remove(ledger.Ledger(None, [mine]))) == [("storage.create_bucket", "left")]
    assert google.commands == []


def test_the_words_come_in_spanish_too(cloud):
    mine = piece("storage.create_bucket")
    cloud(mine)
    [result] = remove(ledger.Ledger(None, [mine]), language="es")
    assert result.message == "Quitado."


def test_a_table_is_looked_at_without_a_flag_bq_does_not_have():
    """`bq show` has --dataset and no --table: a name without a flag is a table. See scripts/check_commands.py."""
    look = pieces.look_command("bigquery.create_table", WHERE["bigquery.create_table"][0], PROJECT)
    assert look[-2:] == ["show", "demo-project:demo_data.visits"] and "--table" not in look
