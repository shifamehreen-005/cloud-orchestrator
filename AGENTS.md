# Agent instructions

Follow PLAN.md Section 2.

## Import `orchestrator_core`

`orchestrator_core` is packaged in `pyproject.toml`. From the repository root:

```bash
python -m pip install -r requirements.txt
python -m pip install -e .
```

After the editable install, `import orchestrator_core` works from any working directory, including when the app starts outside the repo root.

`python -m pytest -q` from the repository root also adds the repo root to `pythonpath` (see `[tool.pytest.ini_options]` in `pyproject.toml`), so tests can import `orchestrator_core` even before the editable install.

## Tests

Run from the repository root:

```bash
python -m pytest -q
```

Do not call real Google Cloud or real Gemini in tests. Use `orchestrator_core.testing.fake_runner()`.

The public app entry is `adk web cloud_orchestrator/agents`. Chat through the `orchestrator` agent. How tests work is in [docs/TESTING.md](docs/TESTING.md).
