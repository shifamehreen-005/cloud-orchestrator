"""ADK must be able to declare every tool the orchestrator exposes.

These run under both API variants. The Vertex variant is the one a live run
uses, and it is the only one that reads a tool's return annotation, so a
GEMINI_API-only test misses real breakage.
"""

import pytest

from cloud_orchestrator.agents.orchestrator.agent import build_sub_agents

VARIANTS = [("vertex", "1"), ("gemini_api", "0")]


def _assert_vertex_schema(schema, path: str) -> None:
    if schema is None:
        return
    schema_type = getattr(schema, "type", None)
    type_name = getattr(schema_type, "name", None) or str(schema_type or "")
    if type_name in {"ARRAY", "Type.ARRAY"}:
        items = getattr(schema, "items", None)
        assert items is not None, f"{path}: ARRAY is missing items"
        _assert_vertex_schema(items, f"{path}.items")
    properties = getattr(schema, "properties", None) or {}
    for name, child in properties.items():
        _assert_vertex_schema(child, f"{path}.{name}")
    for index, child in enumerate(getattr(schema, "any_of", None) or []):
        _assert_vertex_schema(child, f"{path}.any_of[{index}]")


@pytest.mark.parametrize("label,use_vertexai", VARIANTS, ids=[v[0] for v in VARIANTS])
def test_orchestrator_tools_have_adk_declarations(monkeypatch, label, use_vertexai):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", use_vertexai)
    agents = build_sub_agents()
    assert agents, "orchestrator loaded no agents"
    seen = []
    for agent in agents:
        for tool in getattr(agent, "tools", []) or []:
            declaration = tool._get_declaration()
            assert declaration is not None, f"{label}: {tool.name}"
            assert declaration.name == tool.name
            _assert_vertex_schema(declaration.parameters, f"{label}:{tool.name}")
            _assert_vertex_schema(
                getattr(declaration, "response", None), f"{label}:{tool.name}.response"
            )
            seen.append(tool.name)
    assert "build_tool_plan" in seen
    assert "visualize_tool_plan" in seen
    assert "check_session_plan" in seen
    assert "execute_session_plan" in seen
