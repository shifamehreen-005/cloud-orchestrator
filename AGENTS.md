# Agent instructions

Rules for any coding agent working in this repo.

## Rules

- No real Google Cloud and no real Gemini in tests. Use `orchestrator_core.testing.fake_runner()` and scripted model replies.
- No `shell=True`. No f-string command lines. A command is a list of strings.
- Always pass `--project=<ctx.project>` and `--quiet` to `gcloud`. Use `--format=json` when reading. `bq` uses `--project_id`.
- Do not invent commands. Check every `gcloud` and `bq` flag with `--help`. For a Python client, check the real signature. Put the doc URL in the action's `docs=`.
- Every behaviour gets a test. All tests pass before each commit.
- Set maturity honestly: `offline_tested` or `experimental`. Only a saved live eval result can make an action `stable`.
- If something cannot be done safely, return `not_supported` with a clear reason. Never fake success.
- Never commit `.env`, keys or real passwords. Use dummy values such as `DummyPass-123`.
- Never print or return secret values.

## Import `orchestrator_core`

`orchestrator_core` is packaged in `pyproject.toml`. From the repository root:

```bash
python -m pip install -r requirements.txt
python -m pip install -e .
```

`python -m pytest -q` also works before the editable install, because `pyproject.toml` adds the repo root to `pythonpath`.

## Tests

Run from the repository root:

```bash
python -m pytest -q -n 4
```

The app entry is `adk web cloud_orchestrator/agents`. Chat through the `orchestrator` agent. See [docs/build-on-it.md](docs/build-on-it.md).
