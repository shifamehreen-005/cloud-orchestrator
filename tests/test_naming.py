"""The prefix never makes a name that the action itself refuses."""

from __future__ import annotations

import pytest

from orchestrator_core import naming, validate
from orchestrator_core.registry import all_actions, discover, get
from orchestrator_core.services import cloud_sql, dataproc, gke, monitoring, vpc

discover()

LONG = "a-very-long-name-that-someone-chose-for-this-piece-of-their-app-because-they-could"


def rule(action: str, key: str):
    """The check that this action runs on this name."""
    service = action.partition(".")[0]
    if (service, key) == ("cloud_sql", "database"):
        return cloud_sql._DB_NAME.fullmatch
    if (service, key) == ("gke", "cluster"):
        return gke._CLUSTER_RE.fullmatch
    if key == "release" and service == "gke":
        return gke._RELEASE_RE.fullmatch
    if (service, key) == ("dataproc", "cluster"):
        return lambda v: len(v) <= dataproc._CLUSTER_MAX and validate.check("resource", v)
    if key == "connector":
        return vpc._check_connector_name
    if key == "service":
        return lambda v: len(v) <= 49 and validate.check("resource", v)
    if key == "cloud_run_service":
        return monitoring._CLOUD_RUN.fullmatch
    kind = {
        "bucket": "bucket", "topic": "pubsub_id", "subscription": "pubsub_id", "secret_id": "secret", "account_id": "service_account",
        "dataset": "bq_id", "table": "bq_id", "database": "firestore_db", "firestore_database": "firestore_db",
    }.get(key, "resource")
    return lambda v: validate.check(kind, v)


NAMES = sorted({(name, key) for name in all_actions() for key in get(name).params.model_fields if naming.is_name_param(name, key)})


@pytest.mark.parametrize("action, key", NAMES)
def test_a_prefixed_name_passes_the_actions_own_rule(action, key):
    for prefix in ("demo", "demo-", "my-team"):
        for value in ("shop", "demo-shop", "shop-data", LONG):
            made = naming.apply_prefix(value, key, prefix, action)
            assert rule(action, key)(made), made
            assert naming.has_prefix(made, key, prefix, action)
            assert naming.apply_prefix(made, key, prefix, action) == made


def test_a_sql_database_name_with_a_prefix_is_built(monkeypatch):
    """The bug: demo-shop, which cloud_sql.create_database refuses."""
    assert naming.apply_prefix("shop", "database", "demo", "cloud_sql.create_database") == "demo_shop"
    assert naming.apply_prefix("demo-shop", "database", "demo", "cloud_sql.create_database") == "demo_shop"
    assert naming.apply_prefix("shop", "database", "demo", "firestore.create_db") == "demo-shop"


def test_the_whole_way_from_plan_to_command():
    from cloud_orchestrator.agents.orchestrator.tests.test_consent import Chat, plan, step

    patch = pytest.MonkeyPatch()
    patch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    patch.setenv("NAME_PREFIX", "demo")
    try:
        chat = Chat(lambda cloud: cloud.on("gcloud", "sql", "databases", "describe", returncode=1, stderr="NOT_FOUND: 404"))
        chat.say("add a database called shop to demo-sql", plan(step("cloud_sql.create_database", instance="demo-sql", database="shop")))
        chat.say("yes, I accept the cost")
    finally:
        patch.undo()
    assert any(c[:4] == ["gcloud", "sql", "databases", "create"] and "demo_shop" in c for c in chat.changes), chat.changes
