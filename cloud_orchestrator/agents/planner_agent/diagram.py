"""Plan diagrams. Mermaid only: planning never creates buckets or signs URLs."""

from __future__ import annotations

from typing import Any, Iterable


def _node_id(step_id: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "_" for ch in (step_id or "step"))
    if not cleaned or cleaned[0].isdigit():
        cleaned = "s_" + cleaned
    return cleaned


def mermaid_for_steps(steps: Iterable[Any]) -> str:
    """Return a Mermaid flowchart for plan steps. Empty input yields an empty string."""
    rows = list(steps or [])
    if not rows:
        return ""
    try:
        from orchestrator_core.dag import mermaid as dag_mermaid

        text = dag_mermaid({"steps": rows})
        if text:
            return text
    except Exception:
        pass
    lines = ["flowchart TD"]
    ids: list[str] = []
    for index, step in enumerate(rows, start=1):
        if isinstance(step, dict):
            step_id = str(step.get("id") or f"s{index}")
            action = str(step.get("action") or "step")
            depends = list(step.get("depends_on") or [])
        else:
            step_id = str(getattr(step, "id", None) or f"s{index}")
            action = str(getattr(step, "action", None) or "step")
            depends = list(getattr(step, "depends_on", None) or [])
        nid = _node_id(step_id)
        ids.append(nid)
        label = action.replace('"', "'")
        lines.append(f'    {nid}["{index}. {label}"]')
        for dep in depends:
            lines.append(f"    {_node_id(str(dep))} --> {nid}")
        if not depends and index > 1:
            lines.append(f"    {ids[index - 2]} --> {nid}")
    return "\n".join(lines)


def diagram_payload(steps: Iterable[Any]) -> dict[str, str]:
    """Always return an inline Mermaid diagram. Never upload or sign a URL."""
    mermaid = mermaid_for_steps(steps)
    if not mermaid:
        return {
            "message": "No steps to diagram.",
            "image_markdown": "",
            "mermaid": "",
        }
    fence = f"```mermaid\n{mermaid}\n```"
    return {
        "message": "Plan diagram (Mermaid). No image bucket is created for plan-only runs.",
        "image_markdown": fence,
        "mermaid": mermaid,
    }
