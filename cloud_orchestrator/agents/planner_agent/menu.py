"""Build the planner action menu from the shared registry."""

from __future__ import annotations

import json
from typing import Any

from orchestrator_core.registry import Action, Maturity, all_actions, discover, secret_fields

# Names a user might say for a service prefix.
_SERVICE_ALIASES: dict[str, tuple[str, ...]] = {
    "storage": ("storage", "cloud storage", "gcs", "bucket", "buckets"),
    "pubsub": ("pubsub", "pub/sub", "pub sub"),
    "firestore": ("firestore",),
    "iam": ("iam", "service account"),
    "secretmanager": ("secret manager", "secretmanager", "secrets manager"),
    "secret_manager": ("secret manager", "secret_manager", "secretmanager", "secrets manager"),
    "cloudmonitoring": ("monitoring", "cloud monitoring", "dashboard"),
    "monitoring": ("monitoring", "cloud monitoring", "dashboard"),
    "bigquery": ("bigquery", "big query"),
    "compute": ("compute", "compute engine", "virtual machine", "gce"),
    "cloudsql": ("cloud sql", "cloudsql"),
    "cloud_sql": ("cloud sql", "cloud_sql", "cloudsql"),
    "cloudrun": ("cloud run", "cloudrun"),
    "cloud_run": ("cloud run", "cloud_run", "cloudrun"),
    "artifactregistry": ("artifact registry", "artifactregistry"),
    "artifacts": ("artifact registry", "artifacts", "cloud build", "cloudbuild"),
    "cloudbuild": ("cloud build", "cloudbuild"),
    "logging": ("cloud logging", "logging sink"),
    "vpc": ("vpc", "virtual private cloud"),
    "gke": ("gke", "kubernetes", "autopilot", "container cluster"),
    "vertex": ("vertex", "vertex ai", "train a model", "serve predictions", "batch predict"),
    "dataflow": ("dataflow", "flex template"),
    "dataproc": ("dataproc", "pyspark"),
    "clouddeploy": ("cloud deploy", "clouddeploy", "cloud_deploy"),
    "cloud_deploy": ("cloud deploy", "clouddeploy", "cloud_deploy"),
}


def load_registry() -> dict[str, Action]:
    """Import service plugins, then return every registered action."""
    try:
        discover()
    except Exception:
        # Plugins may be missing on a partial checkout. The menu is then empty
        # until tests or later merges register actions.
        pass
    return all_actions()


def service_of(action_name: str) -> str:
    return (action_name or "").split(".", 1)[0]


def user_named_service(user_text: str, service: str) -> bool:
    text = (user_text or "").lower()
    aliases = _SERVICE_ALIASES.get(service, (service,))
    return any(alias in text for alias in aliases)


def action_menu(user_text: str = "") -> list[dict[str, Any]]:
    """Return planner-visible actions.

    Experimental actions are omitted unless the user names that service.
    """
    menu: list[dict[str, Any]] = []
    for action in sorted(load_registry().values(), key=lambda a: a.name):
        if action.maturity == Maturity.EXPERIMENTAL and not user_named_service(
            user_text, service_of(action.name)
        ):
            continue
        schema = {}
        try:
            schema = action.params.model_json_schema()
        except Exception:
            schema = {"title": getattr(action.params, "__name__", "Params")}
        # The user types these in a box on the plan, so the model does not hear of them.
        for name in secret_fields(action.name):
            schema.get("properties", {}).pop(name, None)
            schema["required"] = [key for key in schema.get("required") or [] if key != name]
        menu.append(
            {
                "name": action.name,
                "summary": action.summary,
                "params": schema,
                "cost": action.cost.value,
                "maturity": action.maturity.value,
                "destructive": bool(action.destructive),
                "needs_approval": bool(action.needs_approval),
            }
        )
    return menu


def menu_json(user_text: str = "") -> str:
    return json.dumps(action_menu(user_text), separators=(",", ":"), default=str)  # Spaces only make Gemini slower.
