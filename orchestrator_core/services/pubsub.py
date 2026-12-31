"""Pub/Sub service plugin. Topics and subscriptions are global; no region is used."""

from __future__ import annotations

import base64
import json
import re
from typing import Any

from pydantic import BaseModel, Field

from orchestrator_core import runner, validate
from orchestrator_core.registry import Cost, Maturity, RunContext, action
from orchestrator_core.results import ActionResult, Status
from orchestrator_core.services._existing import compare, different
from orchestrator_core.validate import ValidationError

_APIS = ("pubsub.googleapis.com",)
_MAX_MESSAGE_BYTES = 10 * 1024 * 1024
_MAX_ATTRIBUTES = 100
_MAX_ATTR_KEY = 256
_MAX_ATTR_VALUE = 1024
_ATTR_KEY_RE = re.compile(r"[A-Za-z][A-Za-z0-9._~+%-]{0,255}")
_DELETED_TOPIC = "_deleted-topic_"


class CreateTopic(BaseModel):
    topic: str


class CreateSubscription(BaseModel):
    subscription: str
    topic: str


class Publish(BaseModel):
    topic: str
    message: str = ""
    attributes: dict[str, str] = Field(default_factory=dict)
    ordering_key: str = ""


class Pull(BaseModel):
    subscription: str
    limit: int = Field(default=10, ge=1, le=1000)
    auto_ack: bool = True


class DeleteTopic(BaseModel):
    topic: str


class DeleteSubscription(BaseModel):
    subscription: str


def _flags(ctx: RunContext, *, json_out: bool = False) -> list[str]:
    flags = [f"--project={ctx.project}", "--quiet"]
    if json_out:
        flags.append("--format=json")
    return flags


def _text(r: runner.RunResult) -> str:
    return f"{r.stderr or ''}\n{r.stdout or ''}"


def _clip(msg: str) -> str:
    return (msg or "").strip()[:500]


def _failed(name: str, resource: str, message: str) -> ActionResult:
    return ActionResult(name, Status.FAILED, resource, _clip(message))


def _check_project(ctx: RunContext) -> None:
    validate.check("project", ctx.project)


def _check_pubsub_id(value: str) -> str:
    return validate.check("pubsub_id", value)


def _has_control(value: str) -> bool:
    return "\x00" in value or "\n" in value or "\r" in value


def _already_exists(text: str) -> bool:
    lower = text.lower()
    return "already exists" in lower or "already_exists" in lower


def _not_found(text: str) -> bool:
    lower = text.lower()
    return (
        "not_found" in lower
        or "not found" in lower
        or "does not exist" in lower
        or "was not found" in lower
    )


def _missing_topic_message(topic: str, project: str) -> str:
    return (
        f"Pub/Sub topic {topic!r} does not exist in project {project!r}. "
        "Create the topic first."
    )


def _missing_subscription_message(subscription: str, project: str) -> str:
    return (
        f"Pub/Sub subscription {subscription!r} does not exist in project {project!r}. "
        "Create the subscription first."
    )


def _describe_topic(topic: str, ctx: RunContext) -> runner.RunResult:
    return runner.run_gcloud(
        ["pubsub", "topics", "describe", topic, *_flags(ctx, json_out=True)]
    )


def _describe_subscription(subscription: str, ctx: RunContext) -> runner.RunResult:
    return runner.run_gcloud(
        ["pubsub", "subscriptions", "describe", subscription, *_flags(ctx, json_out=True)]
    )


def _parse_json(stdout: str) -> Any:
    blob = (stdout or "").strip()
    if not blob:
        return None
    return json.loads(blob)


def _subscription_topic_id(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    topic = str(payload.get("topic") or "")
    if not topic:
        return ""
    return topic.rsplit("/", 1)[-1]


def _delivery(info: dict[str, Any]) -> str:
    for key, field in (("pushConfig", "pushEndpoint"), ("bigqueryConfig", "table"), ("cloudStorageConfig", "bucket")):
        where = (info.get(key) or {}).get(field)
        if where:
            return f"sent to {where}"
    return "your app pulls them"


def _validate_publish_payload(p: Publish) -> str | None:
    if _has_control(p.message):
        return "message cannot contain NUL, CR, or LF; gcloud --message is a single argument"
    encoded = p.message.encode("utf-8")
    if len(encoded) > _MAX_MESSAGE_BYTES:
        return f"message exceeds Pub/Sub limit of {_MAX_MESSAGE_BYTES} bytes"
    if len(p.attributes) > _MAX_ATTRIBUTES:
        return f"at most {_MAX_ATTRIBUTES} attributes are allowed"
    if not p.message and not p.attributes:
        return "publish requires a message, at least one attribute, or both"
    for key, value in p.attributes.items():
        if not isinstance(key, str) or not isinstance(value, str):
            return "attribute keys and values must be strings"
        if _has_control(key) or _has_control(value):
            return "attribute keys and values cannot contain NUL, CR, or LF"
        if "," in key or "=" in key or '"' in key:
            return f"invalid attribute key: {key!r}"
        if "," in value or '"' in value:
            return f"attribute values cannot contain comma or quote: {key!r}"
        if not _ATTR_KEY_RE.fullmatch(key) or len(key) > _MAX_ATTR_KEY:
            return f"invalid attribute key: {key!r}"
        if len(value.encode("utf-8")) > _MAX_ATTR_VALUE:
            return f"attribute {key!r} exceeds {_MAX_ATTR_VALUE} bytes"
        if key.lower().startswith("goog"):
            return f"attribute keys cannot start with 'goog': {key!r}"
    if p.ordering_key:
        if _has_control(p.ordering_key):
            return "ordering_key cannot contain NUL, CR, or LF"
        if len(p.ordering_key.encode("utf-8")) > 1024:
            return "ordering_key exceeds 1024 bytes"
    return None


def _attribute_flag(attributes: dict[str, str]) -> str:
    parts = [f"{k}={attributes[k]}" for k in sorted(attributes)]
    return "--attribute=" + ",".join(parts)


def _decode_message_data(data: str) -> str:
    if not data:
        return ""
    try:
        raw = base64.b64decode(data, validate=False)
    except (ValueError, TypeError):
        return data
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return data


def _normalize_pulled(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        return {"data": str(item)}
    message = item.get("message") if isinstance(item.get("message"), dict) else item
    data = ""
    if isinstance(message, dict):
        data = _decode_message_data(str(message.get("data") or ""))
        out = {
            "message_id": str(message.get("messageId") or message.get("message_id") or ""),
            "data": data,
            "attributes": message.get("attributes") or {},
            "publish_time": str(message.get("publishTime") or message.get("publish_time") or ""),
            "ordering_key": str(message.get("orderingKey") or message.get("ordering_key") or ""),
        }
    else:
        out = {"data": str(message)}
    if "ackStatus" in item:
        out["ack_status"] = item.get("ackStatus")
    if "deliveryAttempt" in item:
        out["delivery_attempt"] = item.get("deliveryAttempt")
    return out


@action(
    "pubsub.create_topic",
    params=CreateTopic,
    summary="Create a Pub/Sub topic (global, no region needed)",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    docs=("https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/create",),
)
def create_topic(p: CreateTopic, ctx: RunContext) -> ActionResult:
    name = "pubsub.create_topic"
    try:
        _check_project(ctx)
        _check_pubsub_id(p.topic)
    except ValidationError as exc:
        return _failed(name, getattr(p, "topic", ""), str(exc))

    r = runner.run_gcloud(["pubsub", "topics", "create", p.topic, *_flags(ctx)])
    if r.ok:
        return ActionResult(name, Status.CREATED, p.topic)
    text = _text(r)
    if _already_exists(text):
        described = _describe_topic(p.topic, ctx)
        if described.ok:
            return ActionResult(
                name,
                Status.EXISTS_OWNED,
                p.topic,
                f"Topic {p.topic!r} already exists in project {ctx.project!r}.",
            )
        return _failed(
            name,
            p.topic,
            f"Topic {p.topic!r} already exists but could not be described in "
            f"project {ctx.project!r}: {_text(described)}",
        )
    return _failed(name, p.topic, text)


@action(
    "pubsub.create_subscription",
    params=CreateSubscription,
    summary="Create a pull subscription on an existing Pub/Sub topic (global, no region needed)",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    docs=("https://cloud.google.com/sdk/gcloud/reference/pubsub/subscriptions/create",),
)
def create_subscription(p: CreateSubscription, ctx: RunContext) -> ActionResult:
    name = "pubsub.create_subscription"
    try:
        _check_project(ctx)
        _check_pubsub_id(p.subscription)
        _check_pubsub_id(p.topic)
    except ValidationError as extra:
        resource = getattr(p, "subscription", "") or getattr(p, "topic", "")
        return _failed(name, resource, str(extra))

    topic_desc = _describe_topic(p.topic, ctx)
    if not topic_desc.ok:
        if _not_found(_text(topic_desc)):
            return _failed(name, p.subscription, _missing_topic_message(p.topic, ctx.project))
        return _failed(
            name,
            p.subscription,
            f"Could not describe topic {p.topic!r} in project {ctx.project!r}: {_text(topic_desc)}",
        )

    r = runner.run_gcloud(
        [
            "pubsub",
            "subscriptions",
            "create",
            p.subscription,
            f"--topic={p.topic}",
            *_flags(ctx),
        ]
    )
    if r.ok:
        return ActionResult(name, Status.CREATED, p.subscription)
    text = _text(r)
    if _already_exists(text):
        described = _describe_subscription(p.subscription, ctx)
        if not described.ok:
            return _failed(
                name,
                p.subscription,
                f"Subscription {p.subscription!r} already exists but could not be "
                f"described in project {ctx.project!r}: {_text(described)}",
            )
        try:
            payload = _parse_json(described.stdout)
        except json.JSONDecodeError:
            payload = None
        attached = _subscription_topic_id(payload)
        if attached == _DELETED_TOPIC:
            return _failed(
                name,
                p.subscription,
                f"Subscription {p.subscription!r} exists but its topic was deleted.",
            )
        info = payload if isinstance(payload, dict) else {}
        if info.get("detached"):
            return different(name, p.subscription, "it is cut off from its topic")
        checks = [
            ("its topic", attached or None, p.topic),
            ("how messages leave", _delivery(info) if attached else None, "your app pulls them"),
            ("its filter", str(info.get("filter") or "") if attached else None, ""),
        ]
        return compare(
            name, p.subscription, checks, f"Subscription {p.subscription!r} already exists in project {ctx.project!r}."
        )
    if _not_found(text):
        return _failed(name, p.subscription, _missing_topic_message(p.topic, ctx.project))
    return _failed(name, p.subscription, text)


@action(
    "pubsub.publish",
    params=Publish,
    summary="Publish one message to an existing Pub/Sub topic",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    creates=False,
    docs=("https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/publish",),
)
def publish(p: Publish, ctx: RunContext) -> ActionResult:
    name = "pubsub.publish"
    try:
        _check_project(ctx)
        _check_pubsub_id(p.topic)
    except ValidationError as extra:
        return _failed(name, getattr(p, "topic", ""), str(extra))
    problem = _validate_publish_payload(p)
    if problem:
        return _failed(name, p.topic, problem)

    cmd = ["pubsub", "topics", "publish", p.topic]
    if p.message:
        cmd.append(f"--message={p.message}")
    if p.attributes:
        cmd.append(_attribute_flag(p.attributes))
    if p.ordering_key:
        cmd.append(f"--ordering-key={p.ordering_key}")
    cmd.extend(_flags(ctx, json_out=True))

    r = runner.run_gcloud(cmd)
    if r.ok:
        details: dict[str, Any] = {}
        try:
            payload = _parse_json(r.stdout)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict) and payload.get("messageIds"):
            details["message_ids"] = payload["messageIds"]
        return ActionResult(name, Status.OK, p.topic, "Message published.", details)
    text = _text(r)
    if _not_found(text):
        return _failed(name, p.topic, _missing_topic_message(p.topic, ctx.project))
    return _failed(name, p.topic, text)


@action(
    "pubsub.pull",
    params=Pull,
    summary="Pull messages from a Pub/Sub subscription",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    creates=False,
    docs=("https://cloud.google.com/sdk/gcloud/reference/pubsub/subscriptions/pull",),
)
def pull(p: Pull, ctx: RunContext) -> ActionResult:
    name = "pubsub.pull"
    try:
        _check_project(ctx)
        _check_pubsub_id(p.subscription)
    except ValidationError as extra:
        return _failed(name, getattr(p, "subscription", ""), str(extra))

    ack_flag = "--auto-ack" if p.auto_ack else "--no-auto-ack"
    r = runner.run_gcloud(
        [
            "pubsub",
            "subscriptions",
            "pull",
            p.subscription,
            f"--limit={p.limit}",
            ack_flag,
            *_flags(ctx, json_out=True),
        ]
    )
    if not r.ok:
        text = _text(r)
        if _not_found(text):
            return _failed(
                name,
                p.subscription,
                _missing_subscription_message(p.subscription, ctx.project),
            )
        return _failed(name, p.subscription, text)

    try:
        payload = _parse_json(r.stdout)
    except json.JSONDecodeError:
        return _failed(name, p.subscription, "pull returned output that is not JSON")

    items: list[Any]
    if payload is None:
        items = []
    elif isinstance(payload, list):
        items = payload
    else:
        return _failed(name, p.subscription, "pull JSON was not a list of messages")

    messages = [_normalize_pulled(item) for item in items]
    if not messages:
        return ActionResult(
            name,
            Status.OK,
            p.subscription,
            f"No messages available in subscription {p.subscription!r}.",
            {"messages": [], "count": 0},
        )
    return ActionResult(
        name,
        Status.OK,
        p.subscription,
        f"Pulled {len(messages)} message(s) from subscription {p.subscription!r}.",
        {"messages": messages, "count": len(messages)},
    )


@action(
    "pubsub.delete_topic",
    params=DeleteTopic,
    summary="Delete a Pub/Sub topic",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    creates=False,
    destructive=True,
    docs=("https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/delete",),
)
def delete_topic(p: DeleteTopic, ctx: RunContext) -> ActionResult:
    name = "pubsub.delete_topic"
    try:
        _check_project(ctx)
        _check_pubsub_id(p.topic)
    except ValidationError as extra:
        return _failed(name, getattr(p, "topic", ""), str(extra))

    r = runner.run_gcloud(["pubsub", "topics", "delete", p.topic, *_flags(ctx)])
    if r.ok:
        return ActionResult(name, Status.DELETED, p.topic)
    text = _text(r)
    if _not_found(text):
        return ActionResult(
            name,
            Status.DELETED,
            p.topic,
            f"Topic {p.topic!r} is already absent from project {ctx.project!r}.",
        )
    return _failed(name, p.topic, text)


@action(
    "pubsub.delete_subscription",
    params=DeleteSubscription,
    summary="Delete a Pub/Sub subscription",
    cost=Cost.FREE,
    maturity=Maturity.OFFLINE_TESTED,
    apis=_APIS,
    creates=False,
    destructive=True,
    docs=("https://cloud.google.com/sdk/gcloud/reference/pubsub/subscriptions/delete",),
)
def delete_subscription(p: DeleteSubscription, ctx: RunContext) -> ActionResult:
    name = "pubsub.delete_subscription"
    try:
        _check_project(ctx)
        _check_pubsub_id(p.subscription)
    except ValidationError as extra:
        return _failed(name, getattr(p, "subscription", ""), str(extra))

    r = runner.run_gcloud(
        ["pubsub", "subscriptions", "delete", p.subscription, *_flags(ctx)]
    )
    if r.ok:
        return ActionResult(name, Status.DELETED, p.subscription)
    text = _text(r)
    if _not_found(text):
        return ActionResult(
            name,
            Status.DELETED,
            p.subscription,
            f"Subscription {p.subscription!r} is already absent from project {ctx.project!r}.",
        )
    return _failed(name, p.subscription, text)
