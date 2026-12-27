"""Keep the action registry populated across the full pytest run."""

from orchestrator_core.registry import discover


def pytest_configure(config):  # noqa: ARG001
    discover()
