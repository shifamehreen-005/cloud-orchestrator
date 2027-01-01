"""Plan DAG: graph, Mermaid, and live status. No buckets or signed URLs."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

from orchestrator_core.costs import removes, tier, tier_label
from orchestrator_core.plan import Plan, PlanStep
from orchestrator_core.registry import discover, get as registry_get
from orchestrator_core.results import redact

STATUS_COLORS = {
    "pending": "grey",
    "running": "blue",
    "created": "green",
    "exists": "green",
    "exists_owned": "green",
    "updated": "green",
    "deleted": "green",
    "ok": "green",
    "needs_approval": "amber",
    "failed": "red",
    "not_supported": "red",
}

MERMAID_CLASS = {
    "pending": "pending",
    "running": "running",
    "created": "created",
    "exists": "created",
    "exists_owned": "created",
    "updated": "created",
    "deleted": "created",
    "ok": "created",
    "needs_approval": "approval",
    "failed": "failed",
    "not_supported": "failed",
}

SERVICE_ICONS = {
    "storage": "🪣",
    "pubsub": "📨",
    "firestore": "📄",
    "iam": "🔑",
    "secret_manager": "🔒",
    "monitoring": "📊",
    "compute": "💻",
    "cloud_sql": "🗄️",
    "cloud_run": "🏃",
    "artifacts": "📦",
    "logging": "📝",
    "vpc": "🌐",
    "bigquery": "📈",
    "gke": "☸️",
    "vertex": "🤖",
    "vertex_ai": "🤖",
    "dataflow": "🌊",
    "dataproc": "⚡",
    "cloud_deploy": "🚀",
}

RESOURCE_KEYS = (
    "subscription",
    "secret_id",
    "account_id",
    "display_name",
    "database",
    "bucket",
    "topic",
    "instance",
    "dataset",
    "table",
    "service",
    "repo",
    "image",
    "network",
    "subnet",
    "firewall",
    "connector",
    "sink",
    "cluster",
    "endpoint",
    "job",
    "pipeline",
    "role",
    "name",
)

ACTION_RESOURCE_KEYS = {
    "storage.create_bucket": ("bucket",),
    "storage.upload_blob": ("bucket",),
    "storage.set_lifecycle_rule": ("bucket",),
    "storage.set_public_read": ("bucket",),
    "storage.delete_bucket": ("bucket",),
    "pubsub.create_topic": ("topic",),
    "pubsub.create_subscription": ("subscription",),
    "pubsub.publish": ("topic",),
    "pubsub.pull": ("subscription",),
    "pubsub.delete_topic": ("topic",),
    "pubsub.delete_subscription": ("subscription",),
    "firestore.create_db": ("database",),
    "iam.create_sa": ("account_id",),
    "iam.grant_role": ("role",),
    "iam.grant_resource_role": ("role",),
    "secret_manager.create_secret": ("secret_id",),
    "secret_manager.add_version": ("secret_id",),
    "secret_manager.access_secret": ("secret_id",),
    "secret_manager.delete_secret": ("secret_id",),
    "monitoring.create_dashboard": ("display_name",),
    "monitoring.create_alert": ("display_name",),
    "compute.create_vm": ("instance",),
}

DEFAULT_ICON = "☁️"


class DagError(ValueError):
    """Invalid plan graph: duplicate ids, missing dependencies, or a cycle."""


@dataclass
class DagNode:
    id: str
    action: str
    service: str
    icon: str
    label: str
    short_label: str
    cost: str
    cost_badge: str
    status: str = "pending"
    color: str = "grey"
    depends_on: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
    needs_approval: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "action": self.action,
            "service": self.service,
            "icon": self.icon,
            "label": self.label,
            "short_label": self.short_label,
            "cost": self.cost,
            "cost_badge": self.cost_badge,
            "status": self.status,
            "color": self.color,
            "depends_on": list(self.depends_on),
            "details": dict(self.details),
            "needs_approval": self.needs_approval,
        }


@dataclass
class DagEdge:
    source: str
    target: str

    def to_dict(self) -> dict[str, str]:
        return {"source": self.source, "target": self.target}


@dataclass
class DagGraph:
    nodes: list[DagNode]
    edges: list[DagEdge]
    groups: list[str] = field(default_factory=list)

    def node_map(self) -> dict[str, DagNode]:
        return {node.id: node for node in self.nodes}

    def mermaid(self) -> str:
        return mermaid_from_graph(self)

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": [node.to_dict() for node in self.nodes],
            "edges": [edge.to_dict() for edge in self.edges],
            "groups": list(self.groups),
        }

    def to_cytoscape(self) -> dict[str, Any]:
        elements: list[dict[str, Any]] = []
        for service in self.groups:
            icon = SERVICE_ICONS.get(service, DEFAULT_ICON)
            elements.append(
                {
                    "data": {
                        "id": f"group_{_safe_id(service)}",
                        "label": f"{icon} {service}",
                        "kind": "group",
                    }
                }
            )
        for node in self.nodes:
            elements.append(
                {
                    "data": {
                        "id": node.id,
                        "parent": f"group_{_safe_id(node.service)}",
                        "label": node.label,
                        "kind": "step",
                        "service": node.service,
                        "icon": node.icon,
                        "action": node.action,
                        "cost": node.cost,
                        "cost_badge": node.cost_badge,
                        "status": node.status,
                        "color": node.color,
                        "short_label": node.short_label,
                        "details": dict(node.details),
                    }
                }
            )
        for edge in self.edges:
            elements.append(
                {
                    "data": {
                        "id": f"{edge.source}->{edge.target}",
                        "source": edge.source,
                        "target": edge.target,
                    }
                }
            )
        return {"elements": elements, "layout": {"name": "dagre", "rankDir": "LR"}}

    def apply_event(self, event: Any) -> "DagGraph":
        apply_event(self, event)
        return self

    def apply_events(self, events: Iterable[Any]) -> "DagGraph":
        for event in events or []:
            apply_event(self, event)
        return self


def _safe_id(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "_" for ch in (value or "step"))
    if not cleaned or cleaned[0].isdigit():
        cleaned = "n_" + cleaned
    return cleaned


def _as_step(raw: Any, index: int) -> PlanStep:
    if isinstance(raw, PlanStep):
        return raw
    if isinstance(raw, Mapping):
        return PlanStep(
            id=str(raw.get("id") or f"s{index}"),
            action=str(raw.get("action") or "step"),
            params=dict(raw.get("params") or {}),
            depends_on=list(raw.get("depends_on") or []),
        )
    return PlanStep(
        id=str(getattr(raw, "id", None) or f"s{index}"),
        action=str(getattr(raw, "action", None) or "step"),
        params=dict(getattr(raw, "params", None) or {}),
        depends_on=list(getattr(raw, "depends_on", None) or []),
    )


def _plan_parts(plan: Any) -> tuple[list[PlanStep], list[str]]:
    if plan is None:
        return [], []
    if isinstance(plan, Plan):
        return list(plan.steps), list(plan.approved)
    if isinstance(plan, Mapping) and "steps" in plan:
        steps = [_as_step(step, i) for i, step in enumerate(plan.get("steps") or [], start=1)]
        return steps, list(plan.get("approved") or [])
    if isinstance(plan, Sequence) and not isinstance(plan, (str, bytes)):
        return [_as_step(step, i) for i, step in enumerate(plan, start=1)], []
    raise DagError("plan must be a Plan, a mapping with steps, or a list of steps")


def _service_of(action: str) -> str:
    if "." in (action or ""):
        return action.split(".", 1)[0]
    return "other"


def _verb_of(action: str) -> str:
    if "." in (action or ""):
        return action.split(".", 1)[1]
    return action or "step"


def _icon_for(service: str) -> str:
    return SERVICE_ICONS.get(service, DEFAULT_ICON)


def _cost_for(action: str) -> tuple[str, bool]:
    registered = registry_get(action)
    if registered is None:
        discover()
        registered = registry_get(action)
    if registered is None:
        return "unknown", False
    return registered.cost.value, bool(registered.needs_approval)


def _resource_name(action: str, params: Mapping[str, Any]) -> str:
    safe = redact(dict(params or {}))
    keys = ACTION_RESOURCE_KEYS.get(action, ()) + RESOURCE_KEYS
    seen: set[str] = set()
    for key in keys:
        if key in seen:
            continue
        seen.add(key)
        value = safe.get(key)
        if isinstance(value, str) and value and value != "***":
            return value
    return ""


def _short_label(action: str, params: Mapping[str, Any]) -> str:
    verb = _verb_of(action).replace("_", " ")
    resource = _resource_name(action, params)
    if resource:
        return f"{verb} {resource}"
    return verb


def _public_details(step: PlanStep, cost: str, needs_approval: bool) -> dict[str, Any]:
    params = redact(dict(step.params or {}))
    return {
        "id": step.id,
        "action": step.action,
        "params": params,
        "depends_on": list(step.depends_on),
        "cost": cost,
        "needs_approval": needs_approval,
    }


def _contains_secret(text: str, secrets: Sequence[str]) -> bool:
    blob = text or ""
    return any(secret and secret in blob for secret in secrets)


def detect_cycle(steps: Sequence[PlanStep]) -> list[str]:
    """Return a cycle of step ids, or an empty list when the graph is acyclic."""
    by_id = {step.id: step for step in steps}
    outgoing: dict[str, list[str]] = defaultdict(list)
    for step in steps:
        for dep in step.depends_on:
            if dep in by_id:
                outgoing[dep].append(step.id)

    WHITE, GREY, BLACK = 0, 1, 2
    color = {step.id: WHITE for step in steps}
    stack: list[str] = []

    def visit(node_id: str) -> list[str]:
        color[node_id] = GREY
        stack.append(node_id)
        for nxt in outgoing[node_id]:
            if color[nxt] == GREY:
                start = stack.index(nxt)
                return stack[start:] + [nxt]
            if color[nxt] == WHITE:
                found = visit(nxt)
                if found:
                    return found
        stack.pop()
        color[node_id] = BLACK
        return []

    for step in steps:
        if color[step.id] == WHITE:
            found = visit(step.id)
            if found:
                return found
    return []


def _validate_steps(steps: Sequence[PlanStep]) -> None:
    seen: set[str] = set()
    for step in steps:
        if not step.id:
            raise DagError("step id is required")
        if step.id in seen:
            raise DagError(f"duplicate step id: {step.id}")
        seen.add(step.id)
    ids = seen
    for step in steps:
        for dep in step.depends_on:
            if dep == step.id:
                raise DagError(f"cycle: step {step.id!r} depends on itself")
            if dep not in ids:
                raise DagError(f"step {step.id!r} depends on unknown step {dep!r}")
    cycle = detect_cycle(steps)
    if cycle:
        raise DagError("cycle in depends_on: " + " -> ".join(cycle))


def topo_ids(steps: Sequence[PlanStep]) -> list[str]:
    _validate_steps(steps)
    incoming = {step.id: 0 for step in steps}
    outgoing: dict[str, list[str]] = defaultdict(list)
    for step in steps:
        for dep in step.depends_on:
            outgoing[dep].append(step.id)
            incoming[step.id] += 1
    ready = deque(step.id for step in steps if incoming[step.id] == 0)
    ordered: list[str] = []
    while ready:
        current = ready.popleft()
        ordered.append(current)
        for nxt in outgoing[current]:
            incoming[nxt] -= 1
            if incoming[nxt] == 0:
                ready.append(nxt)
    if len(ordered) != len(steps):
        raise DagError("cycle in depends_on")
    return ordered


def _without_shortcuts(steps: Sequence[PlanStep], order: Sequence[str]) -> dict[str, list[str]]:
    """What each step needs, without what it already gets through another need: with a -> b -> c, a -> c says nothing new."""
    given = {step.id: list(dict.fromkeys(step.depends_on)) for step in steps}
    before: dict[str, set[str]] = {}
    for step_id in order:
        before[step_id] = set(given[step_id]).union(*(before[need] for need in given[step_id]))
    return {
        step_id: [need for need in needs if not any(need in before[other] for other in needs)]
        for step_id, needs in given.items()
    }


def first_to_last(steps: Sequence[PlanStep]) -> dict[str, Any]:
    """The steps in the order they run, and an arrow from each one to what needs it.

    Give it the steps as the worker runs them (with_real_dependencies). Empty when they can't run.
    """
    try:
        order = topo_ids(steps)
    except DagError:
        return {"order": [], "edges": []}
    needs = _without_shortcuts(steps, order)
    return {"order": order, "edges": [DagEdge(need, step_id).to_dict() for step_id in order for need in needs[step_id]]}


def text_tree(steps: Sequence[PlanStep], words: Callable[[PlanStep], str]) -> list[str]:
    """The same graph as lines of text. Each step is there once, under the last one it needs."""
    graph = first_to_last(steps)
    said = {step.id: words(step) for step in steps}
    place = {step_id: at for at, step_id in enumerate(graph["order"])}
    needs: dict[str, list[str]] = {step_id: [] for step_id in graph["order"]}
    for edge in graph["edges"]:
        needs[edge["target"]].append(edge["source"])
    under: dict[str, list[str]] = defaultdict(list)
    for step_id, wanted in needs.items():
        wanted.sort(key=place.__getitem__)
        under[wanted[-1] if wanted else ""].append(step_id)

    def lines(parent: str, depth: int) -> list[str]:
        out = []
        for step_id in under[parent]:
            also = ", ".join(said[need] for need in needs[step_id][:-1])
            mark = "|  " * (depth - 1) + "|- " if depth else ""
            out += [f"{mark}{said[step_id]}{f' (also needs {also})' if also else ''}", *lines(step_id, depth + 1)]
        return out

    return lines("", 0)


def _status_color(status: str) -> str:
    return STATUS_COLORS.get(status, "grey")


def _set_status(node: DagNode, status: str) -> None:
    node.status = status
    node.color = _status_color(status)


def _normalize_status(raw: str) -> str:
    status = (raw or "").strip().lower()
    aliases = {
        "exists": "exists_owned",
        "exist": "exists_owned",
        "approval": "needs_approval",
        "needs-approval": "needs_approval",
        "error": "failed",
        "success": "ok",
    }
    return aliases.get(status, status or "pending")


def build_graph(plan: Any, secrets: Sequence[str] = ()) -> DagGraph:
    """Build a DAG from Plan.steps and depends_on. Raises DagError on a bad graph."""
    steps, approved = _plan_parts(plan)
    _validate_steps(steps)
    approved_set = {str(item) for item in approved}
    nodes: list[DagNode] = []
    edges: list[DagEdge] = []
    groups: list[str] = []
    secret_values = tuple(s for s in secrets if s)

    for step in steps:
        service = _service_of(step.action)
        if service not in groups:
            groups.append(service)
        cost, action_needs_approval = _cost_for(step.action)
        approved_here = step.id in approved_set or step.action in approved_set
        needs_approval = action_needs_approval and not approved_here
        short = _short_label(step.action, step.params)
        icon = _icon_for(service)
        badge = "" if removes(step.action) else tier_label(tier(step.action))
        price = f" [{badge}]" if badge else ""
        label = f"{icon} {short}{price}"
        if _contains_secret(label, secret_values) or _contains_secret(short, secret_values):
            short = _verb_of(step.action).replace("_", " ")
            label = f"{icon} {short}{price}"
        node = DagNode(
            id=step.id,
            action=step.action,
            service=service,
            icon=icon,
            label=label,
            short_label=short,
            cost=cost,
            cost_badge=badge,
            depends_on=list(step.depends_on),
            details=_public_details(step, cost, action_needs_approval),
            needs_approval=action_needs_approval,
        )
        if needs_approval:
            _set_status(node, "needs_approval")
        else:
            _set_status(node, "pending")
        nodes.append(node)
        for dep in step.depends_on:
            edges.append(DagEdge(source=dep, target=step.id))

    return DagGraph(nodes=nodes, edges=edges, groups=groups)


def mermaid_from_graph(graph: DagGraph) -> str:
    if not graph.nodes:
        return ""
    lines = ["flowchart LR"]
    by_service: dict[str, list[DagNode]] = {service: [] for service in graph.groups}
    for node in graph.nodes:
        by_service.setdefault(node.service, []).append(node)
    for service in graph.groups:
        icon = _icon_for(service)
        group_id = f"grp_{_safe_id(service)}"
        lines.append(f'    subgraph {group_id}["{icon} {service}"]')
        for node in by_service.get(service) or []:
            nid = _safe_id(node.id)
            label = node.label.replace('"', "'")
            lines.append(f'        {nid}["{label}"]')
        lines.append("    end")
    id_map = {node.id: _safe_id(node.id) for node in graph.nodes}
    for edge in graph.edges:
        lines.append(f"    {id_map[edge.source]} --> {id_map[edge.target]}")
    lines.extend(
        [
            "    classDef pending fill:#9ca3af,stroke:#4b5563,color:#111827",
            "    classDef running fill:#3b82f6,stroke:#1d4ed8,color:#ffffff",
            "    classDef created fill:#22c55e,stroke:#15803d,color:#052e16",
            "    classDef approval fill:#f59e0b,stroke:#b45309,color:#111827",
            "    classDef failed fill:#ef4444,stroke:#b91c1c,color:#ffffff",
        ]
    )
    buckets: dict[str, list[str]] = defaultdict(list)
    for node in graph.nodes:
        buckets[MERMAID_CLASS.get(node.status, "pending")].append(_safe_id(node.id))
    for class_name, ids in buckets.items():
        lines.append(f"    class {','.join(ids)} {class_name}")
    return "\n".join(lines)


def mermaid(plan: Any, secrets: Sequence[str] = ()) -> str:
    """Mermaid flowchart with class styles, for chat. No keys or buckets."""
    return mermaid_from_graph(build_graph(plan, secrets=secrets))


def _event_fields(event: Any) -> tuple[str, str, str]:
    if isinstance(event, Mapping):
        kind = str(event.get("kind") or "")
        step_id = str(event.get("step_id") or "")
        status = str(event.get("status") or "")
        data = event.get("data") or {}
        if not status and isinstance(data, Mapping):
            status = str(data.get("status") or "")
        return kind, step_id, status
    kind = str(getattr(event, "kind", "") or "")
    step_id = str(getattr(event, "step_id", "") or "")
    status = str(getattr(event, "status", "") or "")
    data = getattr(event, "data", None) or {}
    if not status and isinstance(data, Mapping):
        status = str(data.get("status") or "")
    return kind, step_id, status


def apply_event(graph: DagGraph, event: Any) -> DagGraph:
    """Update node colors from step_start (running) and step_end (final status)."""
    kind, step_id, status = _event_fields(event)
    node = graph.node_map().get(step_id)
    if node is None:
        return graph
    if kind == "step_start":
        _set_status(node, "running")
        return graph
    if kind == "step_end":
        _set_status(node, _normalize_status(status) or "failed")
        return graph
    return graph


def apply_events(graph: DagGraph, events: Iterable[Any]) -> DagGraph:
    for event in events or []:
        apply_event(graph, event)
    return graph


def apply_statuses(graph: DagGraph, statuses: Mapping[str, str] | None) -> DagGraph:
    """Paint nodes from a step_id -> status map, as produced from step_end events."""
    for step_id, status in (statuses or {}).items():
        if status:
            apply_event(graph, {"kind": "step_end", "step_id": str(step_id), "status": str(status)})
    return graph


def graph_payload(
    plan: Any,
    statuses: Mapping[str, str] | Sequence[str] | None = None,
    secrets: Sequence[str] = (),
) -> dict[str, Any]:
    """JSON-ready graph plus Mermaid, for chat and the web view.

    U2 calls this as graph_payload(plan, statuses). A mapping is treated as
    live step statuses. A sequence in that position is treated as secrets.
    """
    status_map: Mapping[str, str] | None
    secret_values: Sequence[str]
    if isinstance(statuses, Mapping):
        status_map = statuses
        secret_values = secrets
    elif statuses is None:
        status_map = None
        secret_values = secrets
    else:
        status_map = None
        secret_values = statuses
    if not plan:
        return {"graph": {"nodes": [], "edges": [], "groups": []}, "cytoscape": {"elements": [], "layout": {"name": "dagre", "rankDir": "LR"}}, "mermaid": "", "nodes": [], "edges": [], "groups": []}
    graph = build_graph(plan, secrets=secret_values)
    apply_statuses(graph, status_map)
    payload = graph.to_dict()
    payload["graph"] = graph.to_dict()
    payload["cytoscape"] = graph.to_cytoscape()
    payload["mermaid"] = graph.mermaid()
    payload["nodes"] = payload["graph"]["nodes"]
    payload["edges"] = payload["graph"]["edges"]
    payload["groups"] = payload["graph"]["groups"]
    return payload


def web_payload(
    plan: Any,
    statuses: Mapping[str, str] | Sequence[str] | None = None,
    secrets: Sequence[str] = (),
) -> dict[str, Any]:
    return graph_payload(plan, statuses, secrets=secrets)


def to_mermaid(plan: Any, secrets: Sequence[str] = ()) -> str:
    return mermaid(plan, secrets=secrets)
