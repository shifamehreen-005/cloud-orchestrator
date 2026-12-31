"""What is already there is never replaced quietly, and a password that was not saved is said out loud."""

from __future__ import annotations

import json

import pytest

from cloud_orchestrator.agents.orchestrator.plan_view import plan_view
from cloud_orchestrator.agents.orchestrator.tests.test_consent import Chat, _env, plan, step  # noqa: F401
from orchestrator_core import built, notes, plan_facts
from orchestrator_core.messages import results_card
from orchestrator_core.registry import RunContext, get
from orchestrator_core.results import Status

R = "us-central1"
OLD, NEW = "gcr.io/demo/shop:1", "gcr.io/demo/shop:2"
CTX = RunContext(project="demo-project", region=R)


def service(image: str = OLD) -> str:
    return json.dumps({"spec": {"template": {"spec": {"containers": [{"image": image}]}}}, "status": {"url": "https://x.run.app"}})


def run(action: str, answers: dict[str, dict], **params):
    from orchestrator_core.testing import fake_runner

    with fake_runner() as cloud:
        for command, answer in answers.items():
            cloud.on("gcloud", *command.split(), **answer)
        result = get(action).handler(get(action).params(**params), CTX)
    return result, [c for c in cloud.commands if {"deploy", "create", "update", "add"} & set(c)]


def deploy(live: str, **params):
    return run("cloud_run.deploy_service", {"run services describe": {"stdout": live}, "run services get-iam-policy": {"stdout": "{}"},
                                            "run deploy": {"stdout": service(NEW)}}, service="demo-shop", **params)


# --- Cloud Run ---


def test_a_live_service_with_another_image_is_left_alone():
    result, changes = deploy(service(), image=NEW)
    assert result.status == Status.FAILED and changes == []
    assert result.message.startswith("already there, but different") and OLD in result.message and NEW in result.message
    said = notes.note({"status": "failed", "message": result.message}, "es")
    assert "Ya existe, pero es distinto" in said and "replace" not in said and "runs" not in said


def test_it_is_replaced_when_the_plan_says_so():
    result, changes = deploy(service(), image=NEW, replaces=OLD)
    assert result.status == Status.UPDATED and len(changes) == 1


def test_it_is_not_replaced_when_something_else_runs_by_now():
    result, changes = deploy(service("gcr.io/demo/other:9"), image=NEW, replaces=OLD)
    assert result.status == Status.FAILED and changes == [] and "gcr.io/demo/other:9" in result.message


def test_the_same_image_written_two_ways_is_the_same():
    result, changes = deploy(service("gcr.io/demo/shop"), image="gcr.io/demo/shop:latest")
    assert result.status == Status.EXISTS_OWNED and changes == []


@pytest.mark.parametrize("live", ["", "not json", "[]", "{}", '{"spec": {}}', service("")])
@pytest.mark.parametrize("extra", [{}, {"public": True}, {"replaces": OLD}])
def test_an_answer_that_can_not_be_read_stops_it(live, extra):
    from dataclasses import replace

    from orchestrator_core.testing import fake_runner

    with fake_runner() as cloud:
        cloud.on("gcloud", "run", "services", "describe", stdout=live)
        cloud.on("gcloud", "run", "services", "get-iam-policy", stdout="{}")
        found = get("cloud_run.deploy_service")
        result = found.handler(found.params(service="demo-shop", image=NEW, **extra), replace(CTX, approved=frozenset({"public"})))
    assert result.status == Status.FAILED and not any("deploy" in c for c in cloud.commands)
    assert "I could not read what runs on it" in result.message


def test_the_plan_shows_both_images_and_needs_its_own_approval():
    chat = Chat(lambda cloud: (cloud.on("gcloud", "run", "services", "describe", stdout=service()),
                               cloud.on("gcloud", "run", "services", "get-iam-policy", stdout="{}"),
                               cloud.on("gcloud", "run", "deploy", stdout=service(NEW))))
    chat.say(f"replace {OLD} with {NEW} on demo-shop", plan(step("cloud_run.deploy_service", service="demo-shop", image=NEW, replaces=OLD)))
    [piece] = plan_view(chat.state)["plan_steps"]
    assert f"Replaces the image that runs there now, `{OLD}`, with `{NEW}`." in piece["facts"] and piece["approval"]
    chat.say("yes")
    assert not any("deploy" in c for c in chat.changes)
    chat.say("yes, I approve s1")
    assert any("deploy" in c for c in chat.changes)
    assert f"Cambia la imagen que está ahí ahora, `{OLD}`, por `{NEW}`." in plan_facts.facts(
        "cloud_run.deploy_service", {"service": "demo-shop", "image": NEW, "replaces": OLD}, "es")


# --- a password that was not saved ---

UNSAVED = "Your new password was not saved."


def test_an_existing_secret_is_never_called_done():
    chat = Chat(lambda cloud: cloud.on("gcloud", "secrets", "describe", stdout="{}"))
    chat.say("keep my password", plan(step("secret_manager.create_secret", secret_id="demo-login")))
    from cloud_orchestrator.agents.orchestrator.conversation import run_turn
    from cloud_orchestrator.agents.orchestrator.tests.test_conversation_ux import _happy_cloud
    from orchestrator_core.testing import fake_runner

    with fake_runner() as cloud:
        _happy_cloud(cloud)
        cloud.on("gcloud", "secrets", "describe", stdout="{}")
        reply = run_turn("yes", state=chat.state, secrets={"s1": {"value": "DummyPass-123"}})
    first, card = reply.split("### Results")
    assert UNSAVED.rstrip(".") in first and "Done" not in first
    assert f"**{UNSAVED}**" in card and "already there" in card and "already yours" not in card
    assert "DummyPass" not in reply


@pytest.mark.parametrize("action, resource", [
    ("secret_manager.create_secret", "demo-login"), ("cloud_sql.create_user", "app"), ("cloud_sql.create_instance", "demo-sql"),
])
def test_the_table_and_the_page_say_it_in_both_languages(action, resource):
    item = {"action": action, "resource": resource, "status": "exists_owned", "message": f"{UNSAVED} It was already there."}
    assert built.outcome(item) == "not_saved"
    assert "Tu contraseña nueva no se guardó." in notes.note(item, "es")
    card = results_card([item], language="es")
    assert "**Tu contraseña nueva no se guardó.**" in card and "ya es tuyo" not in card


def test_every_handler_that_drops_a_password_says_it(monkeypatch):
    from orchestrator_core.services import cloud_sql

    now = json.dumps({"databaseVersion": "POSTGRES_16", "region": R, "settings": {"tier": "db-f1-micro"}})
    found = [
        run("secret_manager.create_secret", {"secrets describe": {"stdout": "{}"}}, secret_id="demo-login", value="DummyPass-123")[0],
        run("secret_manager.create_secret", {"secrets describe": {"returncode": 1, "stderr": "NOT_FOUND"}, "secrets create": {"returncode": 1, "stderr": "ALREADY_EXISTS"}},
            secret_id="demo-login", value="DummyPass-123")[0],
        run("cloud_sql.create_instance", {"sql instances describe": {"stdout": now}}, instance="demo-sql", root_password="DummyPass-123")[0],
        cloud_sql._existing_user("cloud_sql.create_user", "app", [{"name": "app"}], "%"),
    ]
    for result in found:
        assert result.status == Status.EXISTS_OWNED and result.message.startswith(UNSAVED), result
        said = notes.note({"status": "exists_owned", "message": result.message}, "es")
        assert not {"the", "was", "your", "its"} & set(said.lower().replace(".", "").split()), said


# --- what else is already there ---


def sql_now(*ranges: str) -> dict[str, dict]:
    info = {"databaseVersion": "POSTGRES_16", "region": R, "settings": {
        "tier": "db-f1-micro", "ipConfiguration": {"ipv4Enabled": True, "authorizedNetworks": [{"value": r} for r in ranges]}}}
    return {"sql instances describe": {"stdout": json.dumps(info)}}


@pytest.mark.parametrize("ranges", [("0.0.0.0/0",), ("0.0.0.0/1", "128.0.0.0/1"), ("34.0.0.0/8",), ("2000::/3",)])
def test_a_server_that_many_can_reach_is_different(ranges):
    result, _ = run("cloud_sql.create_instance", sql_now(*ranges), instance="demo-sql", root_password="DummyPass-123")
    assert result.status == Status.FAILED and all(r in result.message for r in ranges)
    assert "puede llegar a este servidor" in notes.note({"status": "failed", "message": result.message}, "es")


def test_single_addresses_are_named():
    result, _ = run("cloud_sql.create_instance", sql_now("203.0.113.7", "10.0.0.0/8"), instance="demo-sql", root_password="DummyPass-123")
    assert result.status == Status.EXISTS_OWNED and "203.0.113.7/32" in result.message and "10.0.0.0/8" in result.message


DEBIAN = "https://x/projects/debian-cloud/global/licenses/debian-12-bookworm"
VM = {"status": "RUNNING", "machineType": "x/e2-micro", "networkInterfaces": [{"network": "x/networks/default"}], "disks": [{"boot": True, "licenses": [DEBIAN]}]}


@pytest.mark.parametrize("change, word", [
    ({"networkInterfaces": [{"network": "x/networks/open-net"}]}, "open-net"),
    ({"disks": [{"boot": True, "licenses": ["x/licenses/windows-server-2022-dc"]}]}, "windows-server-2022-dc"),
    ({"tags": {"items": ["web", "open-to-all"]}}, "open-to-all, web"),
])
def test_a_vm_that_differs_in_network_image_or_tags(change, word):
    result, _ = run("compute.create_vm", {"compute instances describe": {"stdout": json.dumps({**VM, **change})}}, instance="demo-vm", zone="us-central1-a")
    assert result.status == Status.FAILED and word in result.message
    assert "the plan says" not in notes.note({"status": "failed", "message": result.message}, "es")


def test_the_same_vm_is_fine():
    result, _ = run("compute.create_vm", {"compute instances describe": {"stdout": json.dumps(VM)}}, instance="demo-vm", zone="us-central1-a")
    assert result.status == Status.EXISTS_OWNED and "could not check" not in result.message


@pytest.mark.parametrize("extra, word", [({"sourceTags": ["other-vms"]}, "other-vms"), ({"sourceServiceAccounts": ["a@b.iam.gserviceaccount.com"]}, "a@b.iam")])
def test_a_firewall_rule_that_lets_in_more(extra, word):
    rule = {"network": "x/networks/demo-net", "allowed": [{"IPProtocol": "tcp", "ports": ["443"]}], "sourceRanges": ["203.0.113.7/32"], "direction": "INGRESS"}
    params = {"name": "demo-web", "network": "demo-net", "allow": ["tcp:443"], "source_ranges": ["203.0.113.7/32"]}
    taken = {"returncode": 1, "stderr": "ERROR: The resource already exists"}
    for more, status in (({}, Status.EXISTS_OWNED), (extra, Status.FAILED)):
        answers = {"compute firewall-rules create": taken, "compute firewall-rules describe": {"stdout": json.dumps({**rule, **more})}}
        result, _ = run("vpc.create_firewall_rule", answers, **params)
        assert result.status == status, result
    assert word in result.message
