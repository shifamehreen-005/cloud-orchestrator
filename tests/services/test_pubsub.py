"""Offline tests for the Pub/Sub plugin. Uses fake_runner only."""

from __future__ import annotations

import base64
import json

from orchestrator_core.registry import Cost, Maturity, RunContext, get
from orchestrator_core.results import Status
from orchestrator_core.services import pubsub
from orchestrator_core.testing import fake_runner

PROJECT = "demo-proj1"
CTX = RunContext(project=PROJECT, region="us-central1", name_prefix="demo")

TOPIC = "LostItems"
SUB = "LostItems-sub"
MSG = "found-keys"

ALREADY_TOPIC = (
    "ERROR: (gcloud.pubsub.topics.create) Resource already exists in the project "
    f"(resource={TOPIC}).\n"
    f"ERROR: (gcloud.pubsub.topics.create) Failed to create the following: [{TOPIC}]."
)
ALREADY_SUB = (
    "ERROR: (gcloud.pubsub.subscriptions.create) Resource already exists in the "
    f"project (resource={SUB}).\n"
    f"ERROR: (gcloud.pubsub.subscriptions.create) Failed to create the following: [{SUB}]."
)
NOT_FOUND_TOPIC = (
    "ERROR: (gcloud.pubsub.topics.describe) NOT_FOUND: Resource not found "
    f"(resource={TOPIC})."
)
NOT_FOUND_SUB = (
    "ERROR: (gcloud.pubsub.subscriptions.pull) NOT_FOUND: Resource not found "
    f"(resource={SUB})."
)


def _ctx() -> RunContext:
    return CTX


def test_actions_registered_with_honest_maturity():
    names = [
        "pubsub.create_topic",
        "pubsub.create_subscription",
        "pubsub.publish",
        "pubsub.pull",
        "pubsub.delete_topic",
        "pubsub.delete_subscription",
    ]
    for name in names:
        act = get(name)
        assert act is not None, name
        assert act.maturity == Maturity.OFFLINE_TESTED
        assert act.cost == Cost.FREE
        assert act.apis == ("pubsub.googleapis.com",)
        assert act.docs
    assert get("pubsub.delete_topic").destructive is True
    assert get("pubsub.delete_subscription").destructive is True
    assert get("pubsub.publish").creates is False
    assert get("pubsub.pull").creates is False


def test_create_topic_success_command():
    with fake_runner() as fr:
        result = pubsub.create_topic(pubsub.CreateTopic(topic=TOPIC), _ctx())
    assert result.status == Status.CREATED
    assert result.resource == TOPIC
    assert fr.commands == [
        ["gcloud", "pubsub", "topics", "create", TOPIC, f"--project={PROJECT}", "--quiet"]
    ]
    assert all("--region" not in part for cmd in fr.commands for part in cmd)


def test_create_topic_already_exists():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "topics",
            "create",
            returncode=1,
            stderr=ALREADY_TOPIC,
        )
        fr.on(
            "gcloud",
            "pubsub",
            "topics",
            "describe",
            stdout=json.dumps({"name": f"projects/{PROJECT}/topics/{TOPIC}"}),
        )
        result = pubsub.create_topic(pubsub.CreateTopic(topic=TOPIC), _ctx())
    assert result.status == Status.EXISTS_OWNED
    assert fr.commands == [
        ["gcloud", "pubsub", "topics", "create", TOPIC, f"--project={PROJECT}", "--quiet"],
        [
            "gcloud",
            "pubsub",
            "topics",
            "describe",
            TOPIC,
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
        ],
    ]


def test_create_topic_failure():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "topics",
            "create",
            returncode=1,
            stderr="ERROR: permission denied",
        )
        result = pubsub.create_topic(pubsub.CreateTopic(topic=TOPIC), _ctx())
    assert result.status == Status.FAILED
    assert "permission denied" in result.message
    assert len(fr.commands) == 1


def test_create_topic_bad_name():
    with fake_runner(strict=True) as fr:
        result = pubsub.create_topic(pubsub.CreateTopic(topic="--inject"), _ctx())
    assert result.status == Status.FAILED
    assert "invalid pubsub_id" in result.message
    assert fr.commands == []

    with fake_runner(strict=True) as fr:
        result = pubsub.create_topic(pubsub.CreateTopic(topic="googTopic"), _ctx())
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_create_subscription_success_command():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "topics",
            "describe",
            stdout=json.dumps({"name": f"projects/{PROJECT}/topics/{TOPIC}"}),
        )
        result = pubsub.create_subscription(
            pubsub.CreateSubscription(subscription=SUB, topic=TOPIC), _ctx()
        )
    assert result.status == Status.CREATED
    assert fr.commands == [
        [
            "gcloud",
            "pubsub",
            "topics",
            "describe",
            TOPIC,
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
        ],
        [
            "gcloud",
            "pubsub",
            "subscriptions",
            "create",
            SUB,
            f"--topic={TOPIC}",
            f"--project={PROJECT}",
            "--quiet",
        ],
    ]
    assert all("--region" not in part for cmd in fr.commands for part in cmd)


def test_create_subscription_already_exists_same_topic():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "topics",
            "describe",
            stdout=json.dumps({"name": f"projects/{PROJECT}/topics/{TOPIC}"}),
        )
        fr.on(
            "gcloud",
            "pubsub",
            "subscriptions",
            "create",
            returncode=1,
            stderr=ALREADY_SUB,
        )
        fr.on(
            "gcloud",
            "pubsub",
            "subscriptions",
            "describe",
            stdout=json.dumps(
                {
                    "name": f"projects/{PROJECT}/subscriptions/{SUB}",
                    "topic": f"projects/{PROJECT}/topics/{TOPIC}",
                }
            ),
        )
        result = pubsub.create_subscription(
            pubsub.CreateSubscription(subscription=SUB, topic=TOPIC), _ctx()
        )
    assert result.status == Status.EXISTS_OWNED


def test_create_subscription_already_exists_other_topic():
    with fake_runner() as fr:
        fr.on("gcloud", "pubsub", "topics", "describe", stdout="{}")
        fr.on(
            "gcloud",
            "pubsub",
            "subscriptions",
            "create",
            returncode=1,
            stderr=ALREADY_SUB,
        )
        fr.on(
            "gcloud",
            "pubsub",
            "subscriptions",
            "describe",
            stdout=json.dumps(
                {"topic": f"projects/{PROJECT}/topics/OtherTopic"}
            ),
        )
        result = pubsub.create_subscription(
            pubsub.CreateSubscription(subscription=SUB, topic=TOPIC), _ctx()
        )
    assert result.status == Status.FAILED
    assert "OtherTopic" in result.message


def test_create_subscription_missing_topic():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "topics",
            "describe",
            returncode=1,
            stderr=NOT_FOUND_TOPIC,
        )
        result = pubsub.create_subscription(
            pubsub.CreateSubscription(subscription=SUB, topic=TOPIC), _ctx()
        )
    assert result.status == Status.FAILED
    assert "does not exist" in result.message
    assert "Create the topic first" in result.message
    assert fr.commands == [
        [
            "gcloud",
            "pubsub",
            "topics",
            "describe",
            TOPIC,
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
        ]
    ]


def test_create_subscription_failure():
    with fake_runner() as fr:
        fr.on("gcloud", "pubsub", "topics", "describe", stdout="{}")
        fr.on(
            "gcloud",
            "pubsub",
            "subscriptions",
            "create",
            returncode=1,
            stderr="ERROR: quota exceeded",
        )
        result = pubsub.create_subscription(
            pubsub.CreateSubscription(subscription=SUB, topic=TOPIC), _ctx()
        )
    assert result.status == Status.FAILED
    assert "quota exceeded" in result.message


def test_create_subscription_bad_name():
    with fake_runner(strict=True) as fr:
        result = pubsub.create_subscription(
            pubsub.CreateSubscription(subscription=SUB, topic="bad topic"), _ctx()
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_publish_success_command():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "topics",
            "publish",
            stdout=json.dumps({"messageIds": ["42"]}),
        )
        result = pubsub.publish(pubsub.Publish(topic=TOPIC, message=MSG), _ctx())
    assert result.status == Status.OK
    assert result.details["message_ids"] == ["42"]
    assert fr.commands == [
        [
            "gcloud",
            "pubsub",
            "topics",
            "publish",
            TOPIC,
            f"--message={MSG}",
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
        ]
    ]


def test_publish_with_attributes_and_ordering_key():
    with fake_runner() as fr:
        result = pubsub.publish(
            pubsub.Publish(
                topic=TOPIC,
                message=MSG,
                attributes={"kind": "found", "place": "dorm"},
                ordering_key="item-1",
            ),
            _ctx(),
        )
    assert result.status == Status.OK
    assert fr.commands[0] == [
        "gcloud",
        "pubsub",
        "topics",
        "publish",
        TOPIC,
        f"--message={MSG}",
        "--attribute=kind=found,place=dorm",
        "--ordering-key=item-1",
        f"--project={PROJECT}",
        "--quiet",
        "--format=json",
    ]


def test_publish_missing_topic():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "topics",
            "publish",
            returncode=1,
            stderr="ERROR: (gcloud.pubsub.topics.publish) NOT_FOUND: Resource not found",
        )
        result = pubsub.publish(pubsub.Publish(topic=TOPIC, message=MSG), _ctx())
    assert result.status == Status.FAILED
    assert "does not exist" in result.message
    assert "Create the topic first" in result.message


def test_publish_failure():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "topics",
            "publish",
            returncode=1,
            stderr="ERROR: unavailable",
        )
        result = pubsub.publish(pubsub.Publish(topic=TOPIC, message=MSG), _ctx())
    assert result.status == Status.FAILED
    assert "unavailable" in result.message


def test_publish_bad_name_and_newline():
    with fake_runner(strict=True) as fr:
        result = pubsub.publish(pubsub.Publish(topic="1bad", message=MSG), _ctx())
    assert result.status == Status.FAILED
    assert fr.commands == []

    with fake_runner(strict=True) as fr:
        result = pubsub.publish(
            pubsub.Publish(topic=TOPIC, message="line1\nline2"), _ctx()
        )
    assert result.status == Status.FAILED
    assert "LF" in result.message
    assert fr.commands == []


def test_publish_empty_rejected():
    with fake_runner(strict=True) as fr:
        result = pubsub.publish(pubsub.Publish(topic=TOPIC, message=""), _ctx())
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_pull_success_command_and_decode():
    payload = [
        {
            "ackId": "ack-1",
            "message": {
                "data": base64.b64encode(b"hello-dorm").decode("ascii"),
                "messageId": "99",
                "attributes": {"kind": "found"},
            },
            "ackStatus": "SUCCESS",
        }
    ]
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "subscriptions",
            "pull",
            stdout=json.dumps(payload),
        )
        result = pubsub.pull(pubsub.Pull(subscription=SUB), _ctx())
    assert result.status == Status.OK
    assert result.details["count"] == 1
    assert result.details["messages"][0]["data"] == "hello-dorm"
    assert result.details["messages"][0]["message_id"] == "99"
    assert fr.commands == [
        [
            "gcloud",
            "pubsub",
            "subscriptions",
            "pull",
            SUB,
            "--limit=10",
            "--auto-ack",
            f"--project={PROJECT}",
            "--quiet",
            "--format=json",
        ]
    ]


def test_pull_empty_is_ok():
    with fake_runner() as fr:
        fr.on("gcloud", "pubsub", "subscriptions", "pull", stdout="[]")
        result = pubsub.pull(pubsub.Pull(subscription=SUB, auto_ack=False, limit=3), _ctx())
    assert result.status == Status.OK
    assert result.details["count"] == 0
    assert "No messages available" in result.message
    assert fr.commands[0][5] == "--limit=3"
    assert fr.commands[0][6] == "--no-auto-ack"


def test_pull_missing_subscription():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "subscriptions",
            "pull",
            returncode=1,
            stderr=NOT_FOUND_SUB,
        )
        result = pubsub.pull(pubsub.Pull(subscription=SUB), _ctx())
    assert result.status == Status.FAILED
    assert "does not exist" in result.message


def test_pull_failure():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "subscriptions",
            "pull",
            returncode=1,
            stderr="ERROR: deadline exceeded",
        )
        result = pubsub.pull(pubsub.Pull(subscription=SUB), _ctx())
    assert result.status == Status.FAILED
    assert "deadline exceeded" in result.message


def test_pull_bad_name():
    with fake_runner(strict=True) as fr:
        result = pubsub.pull(pubsub.Pull(subscription="googSub"), _ctx())
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_delete_topic_success_command():
    with fake_runner() as fr:
        result = pubsub.delete_topic(pubsub.DeleteTopic(topic=TOPIC), _ctx())
    assert result.status == Status.DELETED
    assert fr.commands == [
        ["gcloud", "pubsub", "topics", "delete", TOPIC, f"--project={PROJECT}", "--quiet"]
    ]


def test_delete_topic_already_absent():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "topics",
            "delete",
            returncode=1,
            stderr="ERROR: (gcloud.pubsub.topics.delete) NOT_FOUND: Resource not found",
        )
        result = pubsub.delete_topic(pubsub.DeleteTopic(topic=TOPIC), _ctx())
    assert result.status == Status.DELETED
    assert "already absent" in result.message


def test_delete_topic_failure():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "topics",
            "delete",
            returncode=1,
            stderr="ERROR: permission denied",
        )
        result = pubsub.delete_topic(pubsub.DeleteTopic(topic=TOPIC), _ctx())
    assert result.status == Status.FAILED


def test_delete_topic_bad_name():
    with fake_runner(strict=True) as fr:
        result = pubsub.delete_topic(pubsub.DeleteTopic(topic="; rm -rf"), _ctx())
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_delete_subscription_success_command():
    with fake_runner() as fr:
        result = pubsub.delete_subscription(
            pubsub.DeleteSubscription(subscription=SUB), _ctx()
        )
    assert result.status == Status.DELETED
    assert fr.commands == [
        [
            "gcloud",
            "pubsub",
            "subscriptions",
            "delete",
            SUB,
            f"--project={PROJECT}",
            "--quiet",
        ]
    ]


def test_delete_subscription_already_absent():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "subscriptions",
            "delete",
            returncode=1,
            stderr="ERROR: (gcloud.pubsub.subscriptions.delete) NOT_FOUND: Resource not found (resource=LostItems-sub).",
        )
        result = pubsub.delete_subscription(
            pubsub.DeleteSubscription(subscription=SUB), _ctx()
        )
    assert result.status == Status.DELETED


def test_delete_subscription_failure():
    with fake_runner() as fr:
        fr.on(
            "gcloud",
            "pubsub",
            "subscriptions",
            "delete",
            returncode=1,
            stderr="ERROR: backend error",
        )
        result = pubsub.delete_subscription(
            pubsub.DeleteSubscription(subscription=SUB), _ctx()
        )
    assert result.status == Status.FAILED
    assert "backend error" in result.message


def test_delete_subscription_bad_name():
    with fake_runner(strict=True) as fr:
        result = pubsub.delete_subscription(
            pubsub.DeleteSubscription(subscription="no"), _ctx()
        )
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_invalid_project_never_calls_gcloud():
    bad = RunContext(project="BAD_PROJECT")
    with fake_runner(strict=True) as fr:
        result = pubsub.create_topic(pubsub.CreateTopic(topic=TOPIC), bad)
    assert result.status == Status.FAILED
    assert fr.commands == []


def test_handlers_do_not_print(capsys):
    with fake_runner():
        pubsub.create_topic(pubsub.CreateTopic(topic=TOPIC), _ctx())
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
