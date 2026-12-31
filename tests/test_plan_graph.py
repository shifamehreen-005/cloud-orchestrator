"""The plan as a graph for the website and the terminal, in the order the worker really runs it."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from cloud_orchestrator.agents.worker_hub_agent.execute_plan import topo_sort, with_real_dependencies
from orchestrator_core.dag import first_to_last, text_tree
from orchestrator_core.plan import PlanStep
from orchestrator_core.server import progress_items, resource_cards
from orchestrator_core.testing import fake_runner
from test_dag import DORM_STEPS
from test_terminal import screen  # noqa: F401
from test_web_ui import _happy_cloud, scripted_server, yes_to


def step(sid, action="storage.create_bucket", needs=(), **params):
    return PlanStep(id=sid, action=action, params=params, depends_on=list(needs))


def pairs(graph):
    return {(edge["source"], edge["target"]) for edge in graph["edges"]}


def test_the_order_is_the_order_the_worker_runs():
    steps = with_real_dependencies([PlanStep.model_validate(item) for item in DORM_STEPS])
    graph = first_to_last(steps)
    assert graph["order"] == [item.id for item in topo_sort(steps)]
    assert {("s1", "s8"), ("s2", "s3"), ("s5", "s6")} <= pairs(graph)


def test_an_arrow_that_says_nothing_new_is_left_out():
    graph = first_to_last([step("a"), step("b", needs=["a", "a"]), step("c", needs=["a", "b"])])
    assert graph["edges"] == [{"source": "a", "target": "b"}, {"source": "b", "target": "c"}]


def test_a_plan_that_cannot_run_has_no_graph():
    assert first_to_last([step("a", needs=["b"]), step("b", needs=["a"])]) == {"order": [], "edges": []}
    assert first_to_last([]) == {"order": [], "edges": []}


ALERTS = {"kind": "plan", "steps": [
    {"id": "s1", "action": "monitoring.create_dashboard", "params": {"display_name": "demo-status", "bucket": "demo-photos", "topic": "demo-found"}, "depends_on": []},
    {"id": "s2", "action": "storage.create_bucket", "params": {"bucket": "demo-photos"}, "depends_on": []},
    {"id": "s3", "action": "pubsub.create_topic", "params": {"topic": "demo-found"}, "depends_on": []},
]}


def test_the_page_gets_the_real_order_even_when_the_model_left_it_out(monkeypatch):
    with fake_runner() as cloud, TestClient(scripted_server(monkeypatch, [ALERTS])) as client:
        _happy_cloud(cloud)
        assert client.get("/api/snapshot").json()["plan_graph"] == {"order": [], "edges": []}
        shown = client.post("/api/chat", json={"message": "photos, an alert and a status page"}).json()
        graph = shown["plan_graph"]
        assert {("s2", "s1"), ("s3", "s1")} <= pairs(graph)
        assert sorted(graph["order"]) == sorted(piece["id"] for piece in shown["plan_steps"])
        client.post("/api/chat", json=yes_to(shown))
        ran = [e["step_id"] for e in client.get("/api/snapshot").json()["progress"] if e["kind"] == "step_end"]
    assert ran == graph["order"]


def test_a_piece_that_was_never_tried_is_blocked_and_not_failed(monkeypatch):
    with fake_runner() as cloud, TestClient(scripted_server(monkeypatch, [ALERTS])) as client:
        _happy_cloud(cloud)
        cloud.on("gcloud", "pubsub", "topics", "create", returncode=1, stderr="ERROR: PERMISSION_DENIED: no")
        shown = client.post("/api/chat", json={"message": "photos, an alert and a status page"}).json()
        done = client.post("/api/chat", json=yes_to(shown)).json()
    ends = {e["step_id"]: e["outcome"] for e in done["progress"] if e["kind"] == "step_end"}
    assert (ends["s1"], ends["s2"], ends["s3"]) == ("blocked", "", "")
    cards = {card["action"]: card for card in done["results"]}
    assert cards["monitoring.create_dashboard"]["outcome"] == "blocked"
    assert "blocked by" not in json.dumps([card["note"] for card in done["results"]]).lower()


def test_blocked_is_only_said_of_a_step_that_failed():
    event = {"kind": "step_end", "status": "created", "data": {"why": "blocked by x"}}
    assert progress_items([event])[0]["outcome"] == ""
    [card] = resource_cards({"worker_results": [{"action": "storage.create_bucket", "resource": "a", "status": "created", "message": "blocked by x"}]}, [])
    assert card["outcome"] == ""


def test_the_text_tree_names_each_piece_once():
    steps = [step("a"), step("b"), step("c", needs=["a", "b"]), step("d", needs=["c"]), step("e")]
    assert text_tree(steps, lambda item: item.id.upper()) == [
        "A", "B", "|- C (also needs A)", "|  |- D", "E",
    ]


def test_the_terminal_shows_the_tree_before_the_yes(monkeypatch, screen):  # noqa: F811
    with fake_runner() as cloud, TestClient(scripted_server(monkeypatch, [ALERTS])) as client:
        _happy_cloud(cloud)
        client.post("/api/chat", json={"message": "photos, an alert and a status page"})
    said = screen.getvalue()
    assert "What gets built first:" in said
    assert "Message topic: demo-found\n|- " in said
    assert "|- Status page: demo-status (also needs Storage bucket: demo-photos)" in said


def test_one_piece_needs_no_tree(monkeypatch, screen):  # noqa: F811
    alone = {"kind": "plan", "steps": [ALERTS["steps"][1]]}
    with fake_runner() as cloud, TestClient(scripted_server(monkeypatch, [alone])) as client:
        _happy_cloud(cloud)
        client.post("/api/chat", json={"message": "photos"})
    assert "What gets built first" not in screen.getvalue()


def test_the_diagram_and_the_dag_route_show_the_same_arrows(monkeypatch):
    with fake_runner() as cloud, TestClient(scripted_server(monkeypatch, [ALERTS])) as client:
        _happy_cloud(cloud)
        shown = client.post("/api/chat", json={"message": "photos, an alert and a status page"}).json()
        dag = client.get("/dag").json()
    for picture in (shown["diagram"], dag, dag["graph"]):
        assert pairs(picture) == pairs(shown["plan_graph"])


def test_the_about_page_quotes_the_sample():
    import re

    from orchestrator_core.server import WEB_DIR

    about = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    sample = (WEB_DIR / "assets" / "sample.js").read_text(encoding="utf-8")
    quote = re.search(r'<p class="quote">"([^"]+)"</p>', about)[1]
    assert quote == re.search(r'text: "([^"]+)"', sample)[1]
