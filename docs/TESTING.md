# How testing works

Cloud Orchestrator has two kinds of tests. They answer different questions.

## Offline tests

```bash
python -m pytest -q
```

These tests do not log in to Google Cloud and do not call Gemini.

- `orchestrator_core.testing.fake_runner()` records each `gcloud` or `bq` command as a list of strings.
- A test can tell the fake to succeed, fail, or say "already exists".
- Planner tests feed scripted JSON replies instead of calling Gemini.
- A passing run means the code behaved as the test described. It does not mean a real project was changed.

The dorm story is in `tests/test_end_to_end_offline.py`. It checks that the first message asks for region, prefix, and password, then that a create turn plans eight resources and never prints the dummy password.

On Windows, `python -m pytest -q` is the same command. The setup scripts are still valid if Git does not mark `.sh` files executable.

## Live tests

Live tests use your login and your project.

1. Follow [SETUP.md](../SETUP.md).
2. Chat in `adk web cloud_orchestrator/agents`, or run:

```bash
python evals/run_live.py --dry
python evals/run_live.py --project YOUR_PROJECT_ID --prefix eval-1224 --runs 1
```

`--dry` only checks that `evals/scenarios.yaml` loads. The live run sends the scenario prompts, then uses `gcloud` to see whether the claimed resources exist. Results go in `evals/results/`. Paid VM and Cloud SQL cases need `--include-paid` and should be deleted right after.

Until a live results file says an action passed, leave its label as `offline_tested`.

## What broke during integration, and what changed

| What broke | Why | Fix |
| --- | --- | --- |
| Planner tests could not register actions | The planner tests invented stub actions, then the real service plugins registered the same names. | Planner tests now use the real registry names and parameter names, such as `bucket`, `topic`, and `secret_manager.create_secret`. |
| Service tests lost actions mid-run | Guard tests unregistered real plugin actions after each test. Python would not import those plugins again. | Guard tests no longer unregister actions they did not create. |
| Hygiene test expected zero services | That test was written before any plugin existed. | It now expects the registry to contain services, and none marked `stable`. |
| Docs table test failed after the README table was filled | The assertion looked for the word `old`, which also appears inside `offline_tested`. | The test now looks for the old placeholder line only. |
| Windows pytest failed on `setup.sh` | The docs test required a Unix execute bit. Windows checkouts do not keep that bit. | The execute-bit check runs only off Windows. The scripts must still exist and must not use `shell=True`. |
| `adk web` could not load some agents | Old files imported helpers that no longer exist, such as `open_dag_page` and `worker_hub`. | The ADK root now points at the orchestrator. Broken imports were removed. |

The frozen files in `orchestrator_core/` were not edited.
