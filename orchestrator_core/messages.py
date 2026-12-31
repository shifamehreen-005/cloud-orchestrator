"""Markdown templates for the single-voice chat.

Question cards, plan cards, progress lines, results cards, and error
explanations. User-visible text never includes agent names, raw JSON, or
secret values. Console links follow official Google Cloud console URL
patterns and always carry the project id.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import quote

from orchestrator_core.registry import get
from orchestrator_core.results import redact

CONSOLE = "https://console.cloud.google.com"
MAX_QUESTIONS = 3

# Official console entry points, checked against Google Cloud docs:
# Storage: https://cloud.google.com/storage/docs/request-endpoints
# Pub/Sub topics: https://cloud.google.com/pubsub/docs/publish-receive-messages-console
# Pub/Sub create: https://cloud.google.com/pubsub/docs/create-topic
# Firestore: https://cloud.google.com/firestore/docs/manage-databases
# Secret Manager: https://cloud.google.com/secret-manager/docs/view-secret-details
# IAM service accounts: https://cloud.google.com/iam/docs/service-accounts-create
# Monitoring dashboards: https://cloud.google.com/monitoring/charts/dashboards
# BigQuery: https://cloud.google.com/bigquery/docs/tables
# Compute: https://cloud.google.com/compute/docs/instances/create-start-instance
# Cloud SQL: https://cloud.google.com/sql/docs/mysql/create-instance
# Cloud Run: https://cloud.google.com/run/docs/managing/services
# Artifact Registry: https://cloud.google.com/artifact-registry/docs/repositories/create-repos
# Logging sinks: https://cloud.google.com/logging/docs/export/configure_export_v2
# VPC: https://cloud.google.com/vpc/docs/create-modify-vpc-networks
# GKE: https://cloud.google.com/kubernetes-engine/docs/how-to/creating-an-autopilot-cluster

_AGENT_NAME_RE = re.compile(
    r"\b(planner_agent|guard_agent(?:_v1)?|worker_hub_agent|planner|guard|worker|"
    r"orchestrator|sub-?agent|agenttool)\b",
    re.I,
)
_JSONISH_RE = re.compile(r"(\{\s*\"|\[\s*\{|\"needs_clarification\"|\"tool_calls\")")

_QUESTION_TOPICS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("region", ("region", "región", "location", "zona", "zone")),
    ("prefix", ("prefix", "prefijo", "name prefix")),
    ("password", ("password", "secret", "contraseña", "secreto")),
    ("project", ("project", "proyecto")),
    ("approval", ("approv", "aprueb", "autoriz")),
)

_PURPOSE_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("storage", ("photo", "photos", "upload", "file", "files", "bucket", "foto", "fotos", "archivo")),
    ("pubsub_topic", ("notify", "message", "messages", "event", "events", "listening", "aviso", "mensaje")),
    ("pubsub_sub", ("listen", "listening", "subscri", "escuch")),
    ("firestore", ("record", "records", "list", "database", "item", "items", "registro", "lista")),
    ("iam", ("account", "identity", "app account", "cuenta")),
    ("secret", ("password", "secret", "hidden", "contraseña", "secreto")),
    ("monitoring", ("status", "dashboard", "working", "page", "estado", "tablero")),
    ("compute", ("vm", "server", "virtual machine", "máquina")),
    ("sql", ("sql", "postgres", "mysql", "database")),
    ("run", ("run", "container", "service", "contenedor")),
    ("bigquery", ("bigquery", "analytics", "warehouse", "table")),
)


def _t(language: str, english: str, spanish: str) -> str:
    return spanish if language == "es" else english


def _project_q(project: str) -> str:
    project = (project or "").strip()
    if not project:
        return ""
    return f"?project={quote(project, safe='')}"


def _seg(value: str) -> str:
    return quote(str(value or ""), safe="-_.~")


def console_url(
    action: str,
    resource: str = "",
    project: str = "",
    params: Mapping[str, Any] | None = None,
    region: str = "",
) -> str:
    """Build a Google Cloud console URL from the action, resource, and project."""
    params = dict(params or {})
    service = (action or "").split(".", 1)[0]
    name = str(resource or "")
    q = _project_q(project)
    zone = str(params.get("zone") or "")
    location = str(params.get("location") or params.get("region") or region or "")

    if service == "storage":
        bucket = str(params.get("bucket") or params.get("bucket_name") or name)
        if bucket:
            return f"{CONSOLE}/storage/browser/{_seg(bucket)}{q}"
        return f"{CONSOLE}/storage/browser{q}"
    if service == "pubsub":
        if "subscription" in (action or "") or params.get("subscription"):
            sub = str(params.get("subscription") or name)
            if sub:
                return f"{CONSOLE}/cloudpubsub/subscription/detail/{_seg(sub)}{q}"
            return f"{CONSOLE}/cloudpubsub/subscription/list{q}"
        topic = str(params.get("topic") or name)
        if topic:
            return f"{CONSOLE}/cloudpubsub/topic/detail/{_seg(topic)}{q}"
        return f"{CONSOLE}/cloudpubsub/topicList{q}"
    if service == "firestore":
        db = str(params.get("database") or params.get("database_id") or name or "(default)")
        db_path = "-default-" if db == "(default)" else _seg(db)
        return f"{CONSOLE}/firestore/databases/{db_path}/data{q}"
    if service in {"secret_manager", "secretmanager", "secret"}:
        secret = str(params.get("secret_id") or name)
        if secret:
            return f"{CONSOLE}/security/secret-manager/secret/{_seg(secret)}/versions{q}"
        return f"{CONSOLE}/security/secret-manager{q}"
    if service == "iam":
        return f"{CONSOLE}/iam-admin/serviceaccounts{q}"
    if service in {"monitoring", "cloudmonitoring"}:
        return f"{CONSOLE}/monitoring/dashboards{q}"
    if service == "bigquery":
        dataset = str(params.get("dataset") or params.get("dataset_id") or "")
        table = str(params.get("table") or params.get("table_id") or "")
        if dataset and table:
            return (
                f"{CONSOLE}/bigquery?p={quote(project, safe='')}&d={_seg(dataset)}"
                f"&t={_seg(table)}&page=table"
            )
        if dataset:
            return (
                f"{CONSOLE}/bigquery?p={quote(project, safe='')}&d={_seg(dataset)}&page=dataset"
            )
        return f"{CONSOLE}/bigquery{q}"
    if service == "compute":
        instance = str(params.get("instance") or name)
        if instance and zone:
            return (
                f"{CONSOLE}/compute/instancesDetail/zones/{_seg(zone)}"
                f"/instances/{_seg(instance)}{q}"
            )
        return f"{CONSOLE}/compute/instances{q}"
    if service in {"cloud_sql", "cloudsql", "sql"}:
        instance = str(params.get("instance") or name)
        if instance:
            return f"{CONSOLE}/sql/instances/{_seg(instance)}/overview{q}"
        return f"{CONSOLE}/sql/instances{q}"
    if service in {"cloud_run", "cloudrun", "run"}:
        service_name = str(params.get("service") or name)
        run_region = location or "us-central1"
        if service_name:
            return (
                f"{CONSOLE}/run/detail/{_seg(run_region)}/{_seg(service_name)}/metrics{q}"
            )
        return f"{CONSOLE}/run/services{q}"
    if service in {"artifacts", "artifactregistry", "cloudbuild"}:
        repo = str(params.get("repository") or name)
        if repo and location:
            return (
                f"{CONSOLE}/artifacts/docker/{quote(project, safe='')}/{_seg(location)}"
                f"/{_seg(repo)}{q}"
            )
        return f"{CONSOLE}/artifacts{q}"
    if service == "logging":
        return f"{CONSOLE}/logs/router{q}"
    if service == "vpc":
        network = str(params.get("network") or name)
        if network:
            return f"{CONSOLE}/networking/networks/details/{_seg(network)}{q}"
        return f"{CONSOLE}/networking/networks/list{q}"
    if service == "gke":
        cluster = str(params.get("cluster_name") or name)
        if cluster and location:
            return (
                f"{CONSOLE}/kubernetes/clusters/details/{_seg(location)}/{_seg(cluster)}"
                f"/details{q}"
            )
        return f"{CONSOLE}/kubernetes/list{q}"
    if service in {"vertex", "vertex_ai"}:
        return f"{CONSOLE}/vertex-ai{q}"
    if service == "dataflow":
        return f"{CONSOLE}/dataflow/jobs{q}"
    if service == "dataproc":
        return f"{CONSOLE}/dataproc/clusters{q}"
    if service in {"clouddeploy", "deploy"}:
        return f"{CONSOLE}/deploy/delivery-pipelines{q}"
    return f"{CONSOLE}/home/dashboard{q}"


def cost_tier(action: str) -> str:
    registered = get(action) if action else None
    if registered is None:
        return "unknown"
    return registered.cost.value


def friendly_kind(action: str, language: str = "en") -> str:
    service = (action or "").split(".", 1)[0]
    labels = {
        "storage": ("storage bucket", "depósito de almacenamiento"),
        "pubsub": ("Pub/Sub resource", "recurso de Pub/Sub"),
        "firestore": ("Firestore database", "base de datos Firestore"),
        "iam": ("app account", "cuenta de la aplicación"),
        "secret_manager": ("secret", "secreto"),
        "secretmanager": ("secret", "secreto"),
        "monitoring": ("status dashboard", "tablero de estado"),
        "cloudmonitoring": ("status dashboard", "tablero de estado"),
        "bigquery": ("BigQuery resource", "recurso de BigQuery"),
        "compute": ("virtual machine", "máquina virtual"),
        "cloud_sql": ("Cloud SQL instance", "instancia de Cloud SQL"),
        "cloudsql": ("Cloud SQL instance", "instancia de Cloud SQL"),
        "cloud_run": ("Cloud Run service", "servicio de Cloud Run"),
        "cloudrun": ("Cloud Run service", "servicio de Cloud Run"),
        "artifacts": ("Artifact Registry repository", "repositorio de Artifact Registry"),
        "logging": ("logging sink", "sumidero de registros"),
        "vpc": ("network", "red"),
        "gke": ("Kubernetes cluster", "clúster de Kubernetes"),
        "vertex": ("Vertex AI resource", "recurso de Vertex AI"),
        "dataflow": ("Dataflow job", "trabajo de Dataflow"),
        "dataproc": ("Dataproc cluster", "clúster de Dataproc"),
    }
    pair = labels.get(service, ("resource", "recurso"))
    return pair[1] if language == "es" else pair[0]


def _hint_key(action: str) -> str:
    action = action or ""
    if action.startswith("storage."):
        return "storage"
    if action == "pubsub.create_subscription" or "subscription" in action:
        return "pubsub_sub"
    if action.startswith("pubsub."):
        return "pubsub_topic"
    if action.startswith("firestore."):
        return "firestore"
    if action.startswith("iam."):
        return "iam"
    if "secret" in action:
        return "secret"
    if action.startswith("monitoring.") or action.startswith("cloudmonitoring."):
        return "monitoring"
    if action.startswith("compute."):
        return "compute"
    if "sql" in action:
        return "sql"
    if "cloud_run" in action or action.startswith("run."):
        return "run"
    if action.startswith("bigquery."):
        return "bigquery"
    return ""


def purpose_in_user_words(
    action: str,
    user_text: str,
    language: str = "en",
    resource: str = "",
) -> str:
    """Describe the resource with a phrase taken from the user's request."""
    text = user_text or ""
    lowered = text.lower()
    key = _hint_key(action)
    hints = dict(_PURPOSE_HINTS).get(key, ())
    for hint in hints:
        idx = lowered.find(hint)
        if idx < 0:
            continue
        window = text[max(0, idx - 24) : min(len(text), idx + len(hint) + 36)]
        window = re.sub(r"\s+", " ", window).strip(" .,;:")
        if window:
            return window
    fallback = friendly_kind(action, language)
    if resource:
        return _t(
            language,
            f"{fallback} for this app",
            f"{fallback} para esta aplicación",
        )
    return fallback


def status_label(status: str, language: str = "en") -> str:
    mapping = {
        "created": ("created", "creado"),
        "exists_owned": ("already yours", "ya es tuyo"),
        "updated": ("updated", "actualizado"),
        "deleted": ("deleted", "eliminado"),
        "ok": ("ok", "ok"),
        "failed": ("failed", "falló"),
        "not_supported": ("not supported", "no compatible"),
        "needs_approval": ("needs approval", "necesita aprobación"),
        "planned": ("planned", "planificado"),
    }
    pair = mapping.get(str(status or "").lower(), (str(status or "unknown"), str(status or "desconocido")))
    return pair[1] if language == "es" else pair[0]


def cost_label(tier: str, language: str = "en") -> str:
    mapping = {
        "free": ("free", "gratis"),
        "low": ("low cost", "bajo costo"),
        "paid": ("paid", "de pago"),
        "unknown": ("unknown", "desconocido"),
    }
    pair = mapping.get(str(tier or "unknown").lower(), mapping["unknown"])
    return pair[1] if language == "es" else pair[0]


def conversation_blob(state: Any) -> str:
    if state is None:
        return ""
    getter = getattr(state, "get", None)
    if not callable(getter):
        return ""
    parts = [str(getter("original_user_request") or "")]
    for item in list(getter("conversation") or []):
        parts.append(str(item))
    for item in list(getter("user_answers") or []):
        parts.append(str(item))
    return "\n".join(p for p in parts if p)


def _topic_of(question: str) -> str:
    lowered = (question or "").lower()
    for topic, needles in _QUESTION_TOPICS:
        if any(n in lowered for n in needles):
            return topic
    return ""


def _already_answered(topic: str, conversation: str) -> bool:
    text = conversation or ""
    lowered = text.lower()
    if topic == "region":
        return bool(re.search(r"\b[a-z]+-[a-z0-9]+[0-9]\b", lowered))
    if topic == "prefix":
        return bool(re.search(r"\b(prefix|prefijo)\b", lowered))
    if topic == "password":
        match = re.search(
            r"\b(?:password|passwd|secret|contraseña)\b\s*[:=]?\s*(\S+)",
            lowered,
        )
        if not match:
            return False
        value = match.group(1).strip(".,;:!?")
        skip = {
            "safely",
            "safe",
            "please",
            "in",
            "for",
            "the",
            "a",
            "store",
            "hidden",
            "value",
        }
        if value in skip:
            return False
        return any(ch.isdigit() for ch in value) or len(value) >= 8
    if topic == "project":
        return bool(re.search(r"\bproject\s+[a-z][a-z0-9-]{4,28}[a-z0-9]\b", lowered))
    return False


def select_questions(
    questions: Sequence[str],
    conversation: str = "",
    limit: int = MAX_QUESTIONS,
) -> list[str]:
    """Keep at most `limit` questions and drop ones the user already answered."""
    kept: list[str] = []
    seen: set[str] = set()
    for raw in questions or []:
        question = str(raw or "").strip()
        if not question or question in seen:
            continue
        topic = _topic_of(question)
        if topic and topic != "approval" and _already_answered(topic, conversation):
            continue
        seen.add(question)
        kept.append(question)
        if len(kept) >= limit:
            break
    return kept


def question_card(
    questions: Sequence[str],
    language: str = "en",
    conversation: str = "",
) -> str:
    chosen = select_questions(questions, conversation)
    if not chosen:
        chosen = [
            _t(
                language,
                "What else should I know before I plan this?",
                "¿Qué más debo saber antes de planificar esto?",
            )
        ]
    lines = [
        _t(language, "### A few questions", "### Unas preguntas"),
        "",
        _t(
            language,
            "Please answer these in one reply:",
            "Responde esto en un solo mensaje:",
        ),
        "",
    ]
    for index, question in enumerate(chosen, start=1):
        lines.append(f"{index}. {question}")
    return "\n".join(lines)


def _step_rows(plan: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(plan, Mapping):
        return []
    rows = []
    for step in plan.get("steps") or []:
        if isinstance(step, Mapping):
            rows.append(dict(step))
    return rows


def _resource_from_step(step: Mapping[str, Any]) -> str:
    params = step.get("params") or {}
    if not isinstance(params, Mapping):
        params = {}
    for key in (
        "bucket",
        "bucket_name",
        "topic",
        "subscription",
        "database",
        "secret_id",
        "account_id",
        "display_name",
        "instance",
        "service",
        "dataset",
        "repository",
        "network",
        "sink",
        "cluster_name",
        "name",
    ):
        value = params.get(key)
        if value:
            return str(value)
    return str(step.get("action") or "")


def plan_card(
    plan: Mapping[str, Any] | None,
    *,
    language: str = "en",
    mermaid: str = "",
    user_text: str = "",
    create_resources: bool = False,
    offers: Sequence[str] | None = None,
) -> str:
    plan = plan or {}
    project = str(plan.get("project") or "")
    region = str(plan.get("region") or "")
    steps = _step_rows(plan)
    lines = [
        _t(language, "### Plan", "### Plan"),
        "",
        _t(
            language,
            f"Project `{project}`" + (f", region `{region}`" if region else "") + ".",
            f"Proyecto `{project}`" + (f", región `{region}`" if region else "") + ".",
        ),
        "",
        _t(
            language,
            "| Step | What it is for | Cost |",
            "| Paso | Para qué sirve | Costo |",
        ),
        "| --- | --- | --- |",
    ]
    paid = []
    for step in steps:
        action = str(step.get("action") or "")
        resource = _resource_from_step(step)
        purpose = purpose_in_user_words(action, user_text, language, resource)
        tier = cost_tier(action)
        label = resource or friendly_kind(action, language)
        lines.append(f"| `{label}` | {purpose} | {cost_label(tier, language)} |")
        registered = get(action)
        if registered is not None and registered.needs_approval:
            paid.append(label)
    lines.append("")
    if paid:
        lines.append(
            _t(
                language,
                "Paid or destructive steps need your explicit approval: "
                + ", ".join(f"`{name}`" for name in paid)
                + ".",
                "Los pasos de pago o destructivos necesitan tu aprobación explícita: "
                + ", ".join(f"`{name}`" for name in paid)
                + ".",
            )
        )
        lines.append("")
    else:
        lines.append(
            _t(
                language,
                "These steps stay on free or low-cost services.",
                "Estos pasos usan servicios gratuitos o de bajo costo.",
            )
        )
        lines.append("")
    if mermaid:
        lines.append("```mermaid")
        lines.append(mermaid.strip())
        lines.append("```")
        lines.append("")
    for offer in offers or []:
        lines.append(str(offer))
    if offers:
        lines.append("")
    if create_resources:
        lines.append(
            _t(
                language,
                "I will check the project, then build this.",
                "Revisaré el proyecto y luego lo construiré.",
            )
        )
    else:
        lines.append(
            _t(
                language,
                "This is a plan only. Nothing will be created yet. Reply **yes** to build it.",
                "Esto es solo un plan. Todavía no se creará nada. Responde **sí** para construirlo.",
            )
        )
    return "\n".join(lines)


def progress_lines(
    *,
    language: str = "en",
    planning: str = "done",
    checking: str = "pending",
    building: str = "pending",
    built: int = 0,
    total: int = 0,
) -> str:
    def mark(state: str) -> str:
        if state == "done":
            return "✓"
        if state == "running":
            return "…"
        if state == "skipped":
            return "–"
        return ""

    build_label = _t(language, "Building", "Construyendo")
    if building == "running" and total:
        build_label = _t(
            language,
            f"Building ({built}/{total})",
            f"Construyendo ({built}/{total})",
        )
    elif building == "done":
        build_label = _t(language, "Done", "Listo")
    parts = [
        f"{_t(language, 'Planning', 'Planificando')} {mark(planning)}".strip(),
        f"{_t(language, 'Checking', 'Revisando')} {mark(checking)}".strip(),
        f"{build_label} {mark(building)}".strip(),
    ]
    return _t(language, "Progress: ", "Progreso: ") + " → ".join(parts)


def next_steps(
    results: Sequence[Mapping[str, Any]],
    language: str = "en",
) -> list[str]:
    steps: list[str] = []
    by_action = {str(item.get("action") or ""): item for item in results or []}
    bucket = ""
    topic = ""
    dashboard = ""
    for item in results or []:
        action = str(item.get("action") or "")
        resource = str(item.get("resource") or "")
        if action.startswith("storage.") and resource:
            bucket = resource
        if action == "pubsub.create_topic" and resource:
            topic = resource
        if "dashboard" in action and resource:
            dashboard = resource
    if bucket:
        steps.append(
            _t(
                language,
                f"Upload a test photo with: `gcloud storage cp ./photo.jpg gs://{bucket}/`",
                f"Sube una foto de prueba con: `gcloud storage cp ./photo.jpg gs://{bucket}/`",
            )
        )
    if topic:
        steps.append(
            _t(
                language,
                f"Send a test message with: `gcloud pubsub topics publish {topic} --message=hello`",
                f"Envía un mensaje de prueba con: `gcloud pubsub topics publish {topic} --message=hola`",
            )
        )
    if dashboard:
        steps.append(
            _t(
                language,
                f"Open the `{dashboard}` status page from the console link above.",
                f"Abre la página de estado `{dashboard}` con el enlace de la consola.",
            )
        )
    if not steps:
        steps.append(
            _t(
                language,
                "Open each console link and confirm the resource is there.",
                "Abre cada enlace de la consola y confirma que el recurso está ahí.",
            )
        )
        steps.append(
            _t(
                language,
                "Tell me if you want to add or remove anything.",
                "Dime si quieres agregar o quitar algo.",
            )
        )
    return steps[:3]


def results_card(
    results: Sequence[Mapping[str, Any]],
    *,
    plan: Mapping[str, Any] | None = None,
    language: str = "en",
    user_text: str = "",
    success: bool = True,
) -> str:
    plan = plan or {}
    project = str(plan.get("project") or "")
    region = str(plan.get("region") or "")
    steps_by_action = {
        str(step.get("action") or ""): step for step in _step_rows(plan)
    }
    title = _t(language, "### Results", "### Resultados")
    if not success:
        title = _t(language, "### Results (not finished)", "### Resultados (sin terminar)")
    lines = [
        title,
        "",
        _t(
            language,
            "| Resource | What it is for | Console | Cost | Status |",
            "| Recurso | Para qué sirve | Consola | Costo | Estado |",
        ),
        "| --- | --- | --- | --- | --- |",
    ]
    for item in results or []:
        action = str(item.get("action") or "")
        resource = str(item.get("resource") or "")
        step = steps_by_action.get(action) or {}
        params = step.get("params") if isinstance(step, Mapping) else {}
        url = console_url(action, resource, project, params if isinstance(params, Mapping) else {}, region)
        purpose = purpose_in_user_words(action, user_text, language, resource)
        label = resource or friendly_kind(action, language)
        link = f"[open]({url})" if language != "es" else f"[abrir]({url})"
        lines.append(
            f"| `{label}` | {purpose} | {link} | {cost_label(cost_tier(action), language)} | "
            f"{status_label(str(item.get('status') or ''), language)} |"
        )
    lines.append("")
    lines.append(_t(language, "**Next steps**", "**Siguientes pasos**"))
    lines.append("")
    for index, step in enumerate(next_steps(results, language), start=1):
        lines.append(f"{index}. {step}")
    return "\n".join(lines)


def error_card(
    problem: str,
    suggestion: str = "",
    language: str = "en",
) -> str:
    problem = str(redact(problem or "")).strip() or _t(
        language, "Something went wrong.", "Algo salió mal."
    )
    if not suggestion:
        suggestion = _t(
            language,
            "Rephrase the request or answer the missing detail, then send it again.",
            "Reformula la petición o responde el dato que falta, y envíala de nuevo.",
        )
    return "\n".join(
        [
            _t(language, "### Could not finish", "### No se pudo terminar"),
            "",
            problem,
            "",
            _t(language, f"**Try this:** {suggestion}", f"**Prueba esto:** {suggestion}"),
        ]
    )


def sanitize_user_text(text: str, secrets: Iterable[str] = ()) -> str:
    """Redact secrets. Leave Markdown intact."""
    cleaned = str(redact(text or "", tuple(s for s in secrets if s)))
    return cleaned


def looks_internal(text: str) -> bool:
    sample = text or ""
    if _JSONISH_RE.search(sample):
        return True
    if _AGENT_NAME_RE.search(sample):
        return True
    return False
