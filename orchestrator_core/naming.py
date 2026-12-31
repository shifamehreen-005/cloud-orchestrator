"""Shared NAME_PREFIX rules.

The planner puts the prefix on resource names and the guard checks it. Both
import this module so the two cannot drift: when they disagree, every plan
comes back as a guard BLOCK.
"""

from __future__ import annotations

import os
import re

# Step params that hold the name of a resource the prefix applies to.
NAME_PARAM_KEYS = frozenset(
    {
        "name",
        "bucket",
        "bucket_name",
        "topic",
        "topic_id",
        "subscription",
        "subscription_id",
        "dataset",
        "dataset_id",
        "table",
        "table_id",
        "instance",
        "instance_name",
        "instance_id",
        "secret",
        "secret_id",
        "db",
        "database",
        "database_id",
        "network",
        "network_name",
        "subnet",
        "subnet_name",
        "sa",
        "service_account",
        "account_id",
        "repo",
        "repository",
        "service",
        "service_name",
        "cluster",
        "cluster_name",
        "job_name",
        "release",
        "connector",
        "sink",
        "snapshot",
        "resource",
        "firestore_database",
        "cloud_run_service",
    }
)

# (action, param) pairs whose name looks like a resource but is not one.
# Prefixing these corrupts the value and checking them blocks a valid plan.
NOT_A_NAME = frozenset(
    {
        # An IPv4 address or CIDR, not a VPC network name.
        ("cloud_sql.set_authorized_network", "network"),
    }
)

# BigQuery dataset and table ids accept [A-Za-z0-9_] only, so the prefix
# joins with "_" there instead of "-". So do database names on a SQL server.
UNDERSCORE_KEYS = frozenset({"dataset", "dataset_id", "table", "table_id"})

# Values that name a Google default rather than something we create.
LITERAL_VALUES = frozenset({"(default)"})

# Length ceilings from the per-kind patterns in orchestrator_core.validate.
MAX_LEN = {
    "bucket": 63,
    "bucket_name": 63,
    "topic": 255,
    "topic_id": 255,
    "subscription": 255,
    "subscription_id": 255,
    "secret": 255,
    "secret_id": 255,
    "dataset": 1024,
    "dataset_id": 1024,
    "table": 1024,
    "table_id": 1024,
    "sa": 30,
    "service_account": 30,
    "account_id": 30,
}
DEFAULT_MAX_LEN = 63
# Shorter ones that only one service has, by (service, param). The same numbers as in services/*.py.
MAX_LEN_IN = {
    ("cloud_run", "service"): 49,
    ("monitoring", "cloud_run_service"): 49,
    ("gke", "cluster"): 40,
    ("gke", "release"): 53,
    ("dataproc", "cluster"): 51,
    ("vpc", "connector"): 20,
}


def env_prefix() -> str:
    """The NAME_PREFIX this install must use. Empty means no prefix rule."""
    return (os.environ.get("NAME_PREFIX") or "").strip()


def is_name_param(action: str, key: str) -> bool:
    return key in NAME_PARAM_KEYS and (str(action), key) not in NOT_A_NAME


def _uses_underscore(key: str, action: str) -> bool:
    return key in UNDERSCORE_KEYS or (action.startswith("cloud_sql.") and key == "database")


def normalized_prefix(key: str, prefix: str, action: str = "") -> str:
    """The prefix as it must appear for this param kind."""
    prefix = (prefix or "").strip()
    return re.sub(r"[^A-Za-z0-9_]", "_", prefix) if _uses_underscore(key, action) else prefix


def has_prefix(value: str, key: str, prefix: str, action: str = "") -> bool:
    normalized = normalized_prefix(key, prefix, action)
    if not normalized:
        return True
    if value in LITERAL_VALUES:
        return True
    return isinstance(value, str) and value.startswith(normalized)


def _score(name: str, action: str, key: str) -> int:
    """How long Google counts this name. A hyphen in a connector's name counts twice."""
    return len(name) + (name.count("-") if key == "connector" else 0)


def apply_prefix(value: str, key: str, prefix: str, action: str = "") -> str:
    """Return `value` with the prefix in front, in a form this action accepts. Idempotent."""
    if not isinstance(value, str) or not value:
        return value
    if value in LITERAL_VALUES:
        return value
    normalized = normalized_prefix(key, prefix, action)
    if not normalized:
        return value
    underscore = _uses_underscore(key, action)
    if underscore:
        value = re.sub(r"[-.\s]", "_", value)  # demo-shop is not a name this kind can have.
    if value.startswith(normalized):
        joined = value
    else:
        sep = "_" if underscore else "-"
        joined = normalized + value if normalized.endswith(sep) else f"{normalized}{sep}{value}"
    limit = MAX_LEN_IN.get((action.partition(".")[0], key)) or MAX_LEN.get(key, DEFAULT_MAX_LEN)
    if _score(joined, action, key) > limit:
        while _score(joined, action, key) > limit:
            joined = joined[:-1]
        joined = joined.rstrip("-._")
    return joined
