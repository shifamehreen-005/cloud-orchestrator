"""ADK must be able to declare every tool the orchestrator exposes."""

from cloud_orchestrator.agents.orchestrator.agent import build_sub_agents


def test_orchestrator_tools_have_adk_declarations():
    agents = build_sub_agents()
    assert agents, "orchestrator loaded no agents"
    seen = []
    for agent in agents:
        for tool in getattr(agent, "tools", []) or []:
            declaration = tool._get_declaration()
            assert declaration is not None, tool.name
            assert declaration.name == tool.name
            seen.append(tool.name)
    assert "build_tool_plan" in seen
    assert "visualize_tool_plan" in seen
    assert "check_session_plan" in seen
    assert "execute_session_plan" in seen
