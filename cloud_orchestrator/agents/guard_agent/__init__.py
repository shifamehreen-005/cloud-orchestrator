import sys
from pathlib import Path

_DIR = str(Path(__file__).resolve().parent)
if _DIR not in sys.path:
    sys.path.insert(0, _DIR)

try:
    from .guard import guard_agent
except ImportError:  # pragma: no cover
    from guard import guard_agent

from cloud_orchestrator.adk_runtime import web_app

root_agent = guard_agent
app = web_app(root_agent, "guard_agent")
