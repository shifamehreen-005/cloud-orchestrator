"""What a plan can cost, in one plain line. Written by code, never by the model.

Prices are only the ones in PRICES, copied from Google's own pages on PRICES_CHECKED.
Any other paid piece gets a link to its price page, not a guess.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from orchestrator_core.plain_words import type_name
from orchestrator_core.registry import get

PRICES_CHECKED = "2026-12-30"
_PAGE = "https://cloud.google.com/"
_SQL_PAGE = f"{_PAGE}sql/docs/mysql/pricing"
_GKE_PAGE = f"{_PAGE}kubernetes-engine/pricing"

# action: (starts at, in English, in Spanish)
PRICES: dict[str, tuple[str, str]] = {
    # For db-f1-micro, the only size cloud_sql.create_instance makes.
    "cloud_sql.create_instance": (
        "about $8 a month ($0.0105 an hour), storage extra",
        "unos $8 al mes ($0.0105 por hora), más el almacenamiento",
    ),
    "gke.create_autopilot_cluster": (
        "$0.10 an hour for each cluster, computing extra",
        "$0.10 por hora por cada clúster, más el cómputo",
    ),
}

_PRICE_PAGES = {
    "cloud_sql": _SQL_PAGE,
    "gke": _GKE_PAGE,
    "compute": f"{_PAGE}compute/pricing",
    "dataflow": f"{_PAGE}dataflow/pricing",
    "dataproc": f"{_PAGE}dataproc/pricing",
    "vertex": f"{_PAGE}vertex-ai/pricing",
    "artifacts": f"{_PAGE}build/pricing",
    "cloud_deploy": f"{_PAGE}deploy/pricing",
    "vpc": f"{_PAGE}vpc/pricing",
}

# These cost money while they work, not while they sit there.
_RUNS_ONCE = {
    "artifacts.build_image",
    "cloud_deploy.promote_release",
    "cloud_deploy.rollback",
    "dataflow.launch_flex_template",
    "dataproc.submit_pyspark_batch",
    "vertex.batch_predict",
    "vertex.train_custom",
}


# paid action: (the action that does the job for less, in English, in Spanish)
CHEAPER: dict[str, tuple[str, str, str]] = {
    "cloud_sql.create_instance": (
        "firestore.create_db",
        "For a simple list, a Firestore database usually costs nothing instead.",
        "Para una lista sencilla, una base Firestore normalmente no cuesta nada.",
    ),
    "compute.create_vm": (
        "cloud_run.deploy_service",
        "For a website or an app, a small test on Cloud Run usually costs nothing instead.",
        "Para una web o una app, una prueba pequeña en Cloud Run normalmente no cuesta nada.",
    ),
    "gke.create_autopilot_cluster": (
        "cloud_run.deploy_service",
        "For a website or an app, a small test on Cloud Run usually costs nothing instead.",
        "Para una web o una app, una prueba pequeña en Cloud Run normalmente no cuesta nada.",
    ),
}


def _t(language: str, english: str, spanish: str) -> str:
    return spanish if language == "es" else english


# Pieces that one step makes on the way. They are on the list, and are no action of their own.
_PARTS = {"vertex.upload_model": "low", "vertex.deploy_model": "paid"}


def tier(action: str) -> str:
    """free, low, paid or unknown. Taking something away never adds a cost."""
    if action in _PARTS:
        return _PARTS[action]
    found = get(action) if action else None
    if found is None:
        return "unknown"
    return "free" if removes(action) else found.cost.value


def removes(action: str) -> bool:
    """True when the step only takes something away, so there is no cost to talk about."""
    found = get(action) if action else None
    return bool(found and found.destructive and re.search(r"\.(?:delete|cancel|undeploy)_", action))


def tier_label(name: str, language: str = "en") -> str:
    """A few words for a table cell."""
    return {
        "free": _t(language, "usually $0", "normalmente $0"),
        "low": _t(language, "usually $0, more with heavy use", "normalmente $0, más con mucho uso"),
        "paid": _t(language, "can cost money", "puede costar dinero"),
    }.get(name, _t(language, "not known", "no se sabe"))


def cost_text(action: str, language: str = "en") -> str:
    """The cost of one piece, for the website's plan. A delete has none."""
    if removes(action):
        return ""
    name = tier(action)
    if action in PRICES:
        return _t(language, "starts at ", "desde ") + PRICES[action][1 if language == "es" else 0]
    if name == "free":
        return _t(language, "usually $0 for a small test", "normalmente $0 para una prueba pequeña")
    if name == "paid":
        return _when(action, language)
    return tier_label(name, language)


def _when(action: str, language: str) -> str:
    if action in _RUNS_ONCE:
        return _t(language, "can cost money while it runs", "puede costar dinero mientras se ejecuta")
    return _t(language, "can cost money even when nobody uses it", "puede costar dinero aunque nadie la use")


def _paid_sentence(action: str, language: str) -> str:
    said = f"{type_name(action, language)} {_when(action, language)}."
    page = _PRICE_PAGES.get(action.split(".", 1)[0], f"{_PAGE}pricing/list")
    if action in PRICES:
        see = _t(language, "see the price", "ver el precio")
        start = _t(language, "It starts at", "Cuesta desde")
        return f"{said} {start} {PRICES[action][1 if language == 'es' else 0]} ([{see}]({page}))."
    return f"{said} [{_t(language, 'Check the price first', 'Mira el precio primero')}]({page})."


def cost_line(steps: Iterable[Any], language: str = "en") -> str:
    """The cost of the whole plan, and the reminder to clean up. "" when it only removes things."""
    actions = [str(s.get("action") if isinstance(s, dict) else s.action) for s in steps]
    actions = [action for action in actions if not removes(action)]
    if not actions:
        return ""
    paid: dict[str, str] = {}  # One sentence per service. A piece with a known price speaks for it.
    small = False
    for action in actions:
        if tier(action) in ("free", "low"):
            small = True
        elif action in PRICES or action.split(".", 1)[0] not in paid:
            paid[action.split(".", 1)[0]] = action
    if paid:
        parts = [_paid_sentence(action, language) for action in paid.values()]
        better = [CHEAPER[a] for a in paid.values() if a in CHEAPER and CHEAPER[a][0] not in actions]
        parts += dict.fromkeys(_t(language, english, spanish) for _action, english, spanish in better)
        if small:
            parts.append(
                _t(language, "The rest is usually $0 for a small test.",
                   "Lo demás normalmente cuesta $0 para una prueba pequeña.")
            )
    else:
        parts = [
            _t(language, "usually $0 for a small test, within Google's monthly free limits.",
               "normalmente $0 para una prueba pequeña, dentro de los límites gratuitos mensuales de Google.")
        ]
    if "firestore.create_db" in actions:
        parts.append(
            _t(language, "If this project already has a database, a second one can cost money.",
               "Si este proyecto ya tiene una base de datos, una segunda puede costar dinero.")
        )
    parts.append(
        _t(language, "When you're done, remove everything so you don't keep paying.",
           "Cuando termines, borra todo para no seguir pagando.")
    )
    return _t(language, "Cost: ", "Costo: ") + " ".join(parts)
