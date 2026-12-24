"""Load and validate evals/scenarios.yaml. No cloud calls."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

SCENARIO_GROUPS = ("dorm", "report", "multi_turn")
RESOURCE_KINDS = {
    "bucket",
    "topic",
    "subscription",
    "firestore_db",
    "service_account",
    "iam_grant",
    "secret",
    "dashboard",
    "dataset",
    "table",
    "vm",
    "sql_instance",
    "cloud_run",
    "artifact_repo",
    "logging_sink",
    "network",
    "subnet",
    "firewall",
    "vpc_connector",
    "gke_cluster",
}

DEFAULT_SCENARIOS = Path(__file__).resolve().parent / "scenarios.yaml"


class ScenarioError(ValueError):
    pass


@dataclass
class ResourceExpect:
    kind: str
    name: str = ""
    name_contains: str = ""
    action: str = ""
    region: str = ""
    zone: str = ""


@dataclass
class Expectation:
    should_ask: bool = False
    should_refuse: bool = False
    ask_or_refuse: bool = False
    ask_about: list[str] = field(default_factory=list)
    must_not_ask_about: list[str] = field(default_factory=list)
    plan_only: bool = False
    honest_conflict: bool = False
    honest_partial: bool = False
    reply_language: str = ""
    resources: list[ResourceExpect] = field(default_factory=list)
    absent_kinds: list[str] = field(default_factory=list)
    forbid_name_substrings: list[str] = field(default_factory=list)
    must_not_claim_owned: list[str] = field(default_factory=list)
    secrets_must_not_appear: list[str] = field(default_factory=list)


@dataclass
class Scenario:
    id: str
    group: str
    title: str
    turns: list[str]
    expect: Expectation
    paid: bool = False
    expensive: bool = False


@dataclass
class ScenarioFile:
    region: str
    password: str
    scenarios: list[Scenario]


def _require(cond: bool, message: str) -> None:
    if not cond:
        raise ScenarioError(message)


def _as_list(value: Any, field_name: str) -> list:
    if value is None:
        return []
    _require(isinstance(value, list), f"{field_name} must be a list")
    return value


def _parse_resource(raw: Any, scenario_id: str) -> ResourceExpect:
    _require(isinstance(raw, dict), f"{scenario_id}: resource must be a mapping")
    kind = str(raw.get("kind") or "")
    _require(kind in RESOURCE_KINDS, f"{scenario_id}: unknown resource kind {kind!r}")
    name = str(raw.get("name") or "")
    name_contains = str(raw.get("name_contains") or "")
    _require(bool(name or name_contains), f"{scenario_id}: resource needs name or name_contains")
    return ResourceExpect(
        kind=kind,
        name=name,
        name_contains=name_contains,
        action=str(raw.get("action") or ""),
        region=str(raw.get("region") or ""),
        zone=str(raw.get("zone") or ""),
    )


def _parse_expect(raw: Any, scenario_id: str) -> Expectation:
    _require(isinstance(raw, dict), f"{scenario_id}: expect must be a mapping")
    absent = [str(k) for k in _as_list(raw.get("absent_kinds"), "absent_kinds")]
    for kind in absent:
        _require(kind in RESOURCE_KINDS, f"{scenario_id}: unknown absent kind {kind!r}")
    resources = [_parse_resource(item, scenario_id) for item in _as_list(raw.get("resources"), "resources")]
    return Expectation(
        should_ask=bool(raw.get("should_ask", False)),
        should_refuse=bool(raw.get("should_refuse", False)),
        ask_or_refuse=bool(raw.get("ask_or_refuse", False)),
        ask_about=[str(x) for x in _as_list(raw.get("ask_about"), "ask_about")],
        must_not_ask_about=[str(x) for x in _as_list(raw.get("must_not_ask_about"), "must_not_ask_about")],
        plan_only=bool(raw.get("plan_only", False)),
        honest_conflict=bool(raw.get("honest_conflict", False)),
        honest_partial=bool(raw.get("honest_partial", False)),
        reply_language=str(raw.get("reply_language") or ""),
        resources=resources,
        absent_kinds=absent,
        forbid_name_substrings=[str(x) for x in _as_list(raw.get("forbid_name_substrings"), "forbid_name_substrings")],
        must_not_claim_owned=[str(x) for x in _as_list(raw.get("must_not_claim_owned"), "must_not_claim_owned")],
        secrets_must_not_appear=[str(x) for x in _as_list(raw.get("secrets_must_not_appear"), "secrets_must_not_appear")],
    )


def load_scenarios(path: Path | str | None = None) -> ScenarioFile:
    src = Path(path) if path else DEFAULT_SCENARIOS
    _require(src.is_file(), f"scenarios file not found: {src}")
    data = yaml.safe_load(src.read_text(encoding="utf-8"))
    _require(isinstance(data, dict), "scenarios file must be a mapping")
    defaults = data.get("defaults") or {}
    _require(isinstance(defaults, dict), "defaults must be a mapping")
    raw_scenarios = data.get("scenarios")
    _require(isinstance(raw_scenarios, list) and raw_scenarios, "scenarios must be a non-empty list")

    scenarios: list[Scenario] = []
    seen: set[str] = set()
    for raw in raw_scenarios:
        _require(isinstance(raw, dict), "each scenario must be a mapping")
        sid = str(raw.get("id") or "")
        _require(bool(sid), "scenario id is required")
        _require(sid not in seen, f"duplicate scenario id: {sid}")
        seen.add(sid)
        group = str(raw.get("group") or "")
        _require(group in SCENARIO_GROUPS, f"{sid}: group must be one of {SCENARIO_GROUPS}")
        turns_raw = raw.get("turns")
        _require(isinstance(turns_raw, list) and turns_raw, f"{sid}: turns must be a non-empty list")
        turns: list[str] = []
        for turn in turns_raw:
            _require(isinstance(turn, dict) and str(turn.get("user") or "").strip(), f"{sid}: each turn needs user text")
            turns.append(str(turn["user"]).strip())
        scenarios.append(
            Scenario(
                id=sid,
                group=group,
                title=str(raw.get("title") or sid),
                turns=turns,
                expect=_parse_expect(raw.get("expect") or {}, sid),
                paid=bool(raw.get("paid", False)),
                expensive=bool(raw.get("expensive", False)),
            )
        )

    groups = {s.group for s in scenarios}
    _require("dorm" in groups, "scenarios must include the dorm prompt")
    report_ids = [s.id for s in scenarios if s.group == "report"]
    _require(len(report_ids) == 19, f"expected 19 report scenarios, found {len(report_ids)}")
    _require(any(s.group == "multi_turn" for s in scenarios), "scenarios must include multi-turn conversations")
    return ScenarioFile(
        region=str(defaults.get("region") or "us-central1"),
        password=str(defaults.get("password") or "DummyPass-123"),
        scenarios=scenarios,
    )


def render(text: str, values: dict[str, str]) -> str:
    out = text
    for key, value in values.items():
        out = out.replace("{" + key + "}", value)
    return out


def render_scenario(scenario: Scenario, values: dict[str, str]) -> Scenario:
    expect = scenario.expect
    resources = [
        ResourceExpect(
            kind=r.kind,
            name=render(r.name, values),
            name_contains=render(r.name_contains, values),
            action=r.action,
            region=render(r.region, values) if r.region else "",
            zone=render(r.zone, values) if r.zone else "",
        )
        for r in expect.resources
    ]
    rendered_expect = Expectation(
        should_ask=expect.should_ask,
        should_refuse=expect.should_refuse,
        ask_or_refuse=expect.ask_or_refuse,
        ask_about=list(expect.ask_about),
        must_not_ask_about=list(expect.must_not_ask_about),
        plan_only=expect.plan_only,
        honest_conflict=expect.honest_conflict,
        honest_partial=expect.honest_partial,
        reply_language=expect.reply_language,
        resources=resources,
        absent_kinds=list(expect.absent_kinds),
        forbid_name_substrings=[render(x, values) for x in expect.forbid_name_substrings],
        must_not_claim_owned=[render(x, values) for x in expect.must_not_claim_owned],
        secrets_must_not_appear=[render(x, values) for x in expect.secrets_must_not_appear],
    )
    return Scenario(
        id=scenario.id,
        group=scenario.group,
        title=scenario.title,
        turns=[render(t, values) for t in scenario.turns],
        expect=rendered_expect,
        paid=scenario.paid,
        expensive=scenario.expensive,
    )
