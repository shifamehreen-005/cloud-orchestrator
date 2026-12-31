"""Offline tests for the plan DAG: graph, cycles, Mermaid, status, secrets."""

from __future__ import annotations

from pathlib import Path

import pytest

from orchestrator_core.dag import (
    DagError,
    apply_event,
    build_graph,
    detect_cycle,
    graph_payload,
    mermaid,
)
from orchestrator_core.events import Event
from orchestrator_core.plan import Plan, PlanStep
from orchestrator_core.registry import discover

REPO_ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "DummyPass-123"

DORM_STEPS = [
    {
        "id": "s1",
        "action": "storage.create_bucket",
        "params": {"bucket": "dorm-photos", "location": "us-central1"},
        "depends_on": [],
    },
    {
        "id": "s2",
        "action": "pubsub.create_topic",
        "params": {"topic": "dorm-found"},
        "depends_on": [],
    },
    {
        "id": "s3",
        "action": "pubsub.create_subscription",
        "params": {"subscription": "dorm-found-sub", "topic": "dorm-found"},
        "depends_on": ["s2"],
    },
    {
        "id": "s4",
        "action": "firestore.create_db",
        "params": {"database": "dorm-items", "location": "us-central1"},
        "depends_on": [],
    },
    {
        "id": "s5",
        "action": "iam.create_sa",
        "params": {"account_id": "dorm-app", "display_name": "Dorm SA"},
        "depends_on": [],
    },
    {
        "id": "s6",
        "action": "iam.grant_role",
        "params": {
            "member": "serviceAccount:dorm-app@demo-project.iam.gserviceaccount.com",
            "role": "roles/datastore.user",
        },
        "depends_on": ["s5"],
    },
    {
        "id": "s7",
        "action": "secret_manager.create_secret",
        "params": {"secret_id": "dorm-db-password", "value": PASSWORD},
        "depends_on": [],
    },
    {
        "id": "s8",
        "action": "monitoring.create_dashboard",
        "params": {
            "display_name": "dorm-status",
            "bucket": "dorm-photos",
            "topic": "dorm-found",
            "firestore_database": "dorm-items",
        },
        "depends_on": ["s1", "s2", "s4"],
    },
]


@pytest.fixture(autouse=True)
def _registry():
    discover()


def _dorm_plan(**kwargs) -> Plan:
    payload = {
        "project": "demo-project",
        "region": "us-central1",
        "name_prefix": "dorm",
        "steps": DORM_STEPS,
    }
    payload.update(kwargs)
    return Plan.model_validate(payload)


def test_build_graph_from_dorm_plan_groups_nodes_and_edges():
    graph = build_graph(_dorm_plan())
    assert [node.id for node in graph.nodes] == [f"s{i}" for i in range(1, 9)]
    assert graph.groups == [
        "storage",
        "pubsub",
        "firestore",
        "iam",
        "secret_manager",
        "monitoring",
    ]
    edges = {(edge.source, edge.target) for edge in graph.edges}
    assert edges == {("s2", "s3"), ("s5", "s6"), ("s1", "s8"), ("s2", "s8"), ("s4", "s8")}
    by_id = graph.node_map()
    bucket = by_id["s1"]
    assert bucket.service == "storage"
    assert bucket.icon
    assert "dorm-photos" in bucket.short_label
    assert bucket.cost_badge == "free"
    assert bucket.label.endswith("[free]")
    assert by_id["s4"].cost_badge == "low"
    assert by_id["s7"].cost_badge == "low"
    assert all(node.status == "pending" and node.color == "grey" for node in graph.nodes)


def test_secret_values_never_appear_in_labels_or_details():
    graph = build_graph(_dorm_plan(), secrets=(PASSWORD,))
    blob = str(graph.to_dict()) + graph.mermaid()
    assert PASSWORD not in blob
    secret = graph.node_map()["s7"]
    assert "dorm-db-password" in secret.short_label
    assert secret.details["params"]["value"] == "***"
    payload = graph_payload(_dorm_plan(), secrets=(PASSWORD,))
    assert PASSWORD not in str(payload)


def test_cycle_detection_raises_and_reports_the_loop():
    steps = [
        PlanStep(id="a", action="pubsub.create_topic", params={"topic": "one"}, depends_on=["b"]),
        PlanStep(id="b", action="pubsub.create_topic", params={"topic": "two"}, depends_on=["a"]),
    ]
    cycle = detect_cycle(steps)
    assert cycle
    assert cycle[0] == cycle[-1]
    with pytest.raises(DagError, match="cycle"):
        build_graph(steps)


def test_self_dependency_and_unknown_dependency_are_rejected():
    with pytest.raises(DagError, match="cycle"):
        build_graph(
            [PlanStep(id="s1", action="pubsub.create_topic", params={"topic": "one"}, depends_on=["s1"])]
        )
    with pytest.raises(DagError, match="unknown"):
        build_graph(
            [PlanStep(id="s1", action="pubsub.create_topic", params={"topic": "one"}, depends_on=["missing"])]
        )


def test_mermaid_output_for_the_dorm_plan():
    text = mermaid(_dorm_plan())
    assert text.startswith("flowchart LR")
    assert 'subgraph grp_storage["' in text
    assert 'subgraph grp_pubsub["' in text
    assert "dorm-photos" in text
    assert "dorm-found-sub" in text
    assert "[free]" in text
    assert "[low]" in text
    assert "s2 --> s3" in text
    assert "s5 --> s6" in text
    assert "s1 --> s8" in text
    assert "s2 --> s8" in text
    assert "s4 --> s8" in text
    assert "classDef pending" in text
    assert "classDef running" in text
    assert "classDef created" in text
    assert "classDef approval" in text
    assert "classDef failed" in text
    assert "class s1,s2,s3,s4,s5,s6,s7,s8 pending" in text
    assert PASSWORD not in text
    assert "dag-images" not in text
    assert "signed" not in text.lower()
    assert "gs://" not in text


def test_step_end_events_drive_status_colors():
    graph = build_graph(_dorm_plan())
    apply_event(graph, Event(kind="step_start", agent="worker", message="start", step_id="s1"))
    assert graph.node_map()["s1"].status == "running"
    assert graph.node_map()["s1"].color == "blue"
    apply_event(
        graph,
        {"kind": "step_end", "step_id": "s1", "status": "created"},
    )
    assert graph.node_map()["s1"].color == "green"
    apply_event(graph, {"kind": "step_end", "step_id": "s2", "status": "exists_owned"})
    assert graph.node_map()["s2"].color == "green"
    apply_event(graph, {"kind": "step_end", "step_id": "s3", "status": "needs_approval"})
    assert graph.node_map()["s3"].color == "amber"
    apply_event(graph, {"kind": "step_end", "step_id": "s4", "status": "failed"})
    assert graph.node_map()["s4"].color == "red"
    text = graph.mermaid()
    assert "class s1,s2 created" in text
    assert "class s3 approval" in text
    assert "class s4 failed" in text


def test_paid_unapproved_step_starts_amber():
    plan = Plan(
        project="demo-project",
        steps=[
            PlanStep(
                id="vm1",
                action="compute.create_vm",
                params={"instance": "web", "zone": "us-central1-a"},
            )
        ],
    )
    graph = build_graph(plan)
    node = graph.nodes[0]
    assert node.cost == "paid"
    assert node.status == "needs_approval"
    assert node.color == "amber"
    approved = build_graph(
        Plan(
            project="demo-project",
            approved=["vm1"],
            steps=plan.steps,
        )
    )
    assert approved.nodes[0].status == "pending"
    assert approved.nodes[0].color == "grey"


def test_cytoscape_payload_is_left_to_right_and_grouped():
    payload = graph_payload(_dorm_plan())
    cy = payload["cytoscape"]
    assert cy["layout"]["rankDir"] == "LR"
    kinds = {el["data"].get("kind") for el in cy["elements"] if "source" not in el["data"]}
    assert "group" in kinds
    assert "step" in kinds
    assert payload["mermaid"].startswith("flowchart LR")
    live = graph_payload(_dorm_plan(), {"s1": "created", "s2": "exists_owned"})
    by_id = {node["id"]: node for node in live["nodes"]}
    assert by_id["s1"]["color"] == "green"
    assert by_id["s2"]["status"] == "exists_owned"
    assert live["cytoscape"]["layout"]["rankDir"] == "LR"


def test_interactive_view_files_are_embeddable():
    dag_dir = REPO_ROOT / "web" / "dag"
    html = (dag_dir / "index.html").read_text()
    js = (dag_dir / "dag.js").read_text()
    css = (dag_dir / "dag.css").read_text()
    assert "cytoscape@3.30.4" in html
    assert "cdn.jsdelivr.net" in html
    assert "Export PNG" in html
    assert "Export SVG" in html
    assert "rankDir" in js
    assert "CloudDag" in js
    assert "step_end" in js
    assert "dag-event" in js
    assert "/dag" in js
    assert "EventSource" in js
    assert "pending" in css and "failed" in css


def test_repo_has_no_signed_url_diagram_path():
    diagram = (REPO_ROOT / "cloud_orchestrator" / "agents" / "planner_agent" / "diagram.py").read_text()
    dag = (REPO_ROOT / "orchestrator_core" / "dag.py").read_text()
    assert "Mermaid only" in diagram
    assert "signs URLs" in diagram
    assert "generate_signed_url" not in diagram
    assert "generate_signed_url" not in dag
    assert "storage.Client" not in dag
    signed_impl = []
    skip_docs = {"PLAN.md", "CHANGELOG.md", "TESTING.md", "session_state.md"}
    for path in REPO_ROOT.rglob("*"):
        skip_dirs = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache"}
        if skip_dirs.intersection(path.relative_to(REPO_ROOT).parts):
            continue
        if not path.is_file() or path.suffix not in {".py", ".html", ".js"}:
            continue
        if path.name in skip_docs or path.name.startswith("test_"):
            continue
        text = path.read_text(errors="ignore")
        if "generate_signed_url" in text:
            signed_impl.append(str(path.relative_to(REPO_ROOT)))
    assert signed_impl == []
