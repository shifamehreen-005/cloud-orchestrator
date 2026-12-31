# Build on it

Read [AGENTS.md](../AGENTS.md) first.

## Add a Google Cloud service

1. Create `orchestrator_core/services/<service>.py`. It is found automatically.
2. Add one function per action:

```python
from pydantic import BaseModel
from orchestrator_core import runner, validate
from orchestrator_core.registry import action, Cost, RunContext
from orchestrator_core.results import ActionResult, Status

class CreateTopic(BaseModel):
    topic: str

@action("myservice.create_topic", params=CreateTopic, summary="Create a topic",
        cost=Cost.FREE, apis=("pubsub.googleapis.com",),
        docs=("https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/create",))
def create_topic(p: CreateTopic, ctx: RunContext) -> ActionResult:
    validate.check("pubsub_id", p.topic)
    r = runner.run_gcloud(["pubsub", "topics", "create", p.topic,
                           f"--project={ctx.project}", "--quiet"])
    if r.ok:
        return ActionResult("myservice.create_topic", Status.CREATED, p.topic)
    return ActionResult("myservice.create_topic", Status.FAILED, p.topic,
                        r.stderr.strip()[:500])
```

3. Follow these rules in each handler:
   - Check names first.
   - Running twice returns `exists_owned`, not an error or a duplicate.
   - Do not enable APIs. List them in `apis=`.
   - Do not print. Do not return secrets. Use `SecretStr` and stdin. A `SecretStr` field gets a password box on the plan by itself, and the model never sees it.
   - Mark paid actions `cost=Cost.PAID` and deletes `destructive=True`.
   - Use temporary files; leave the user's `gcloud` and kube config alone.
4. If a parameter is a new kind of resource name, add its key to `orchestrator_core/naming.py` so the prefix applies.
5. Add planner words for the service in `cloud_orchestrator/agents/planner_agent/menu.py`.
6. Check whether the guard (`guard_agent/tools/check.py`) and `scripts/cleanup.py` should know about it.
7. Add any new package to `requirements.txt`.
8. Add a row to [services.md](services.md).
9. Add `tests/services/test_<service>.py`: success, already exists, failure, bad name, and the exact command list.

`python scripts/gen_service_table.py` prints every action from the registry.

## Run tests

```bash
python -m pytest -q -n 4
```

- No login, no Gemini, no real project.
- `fake_runner()` records each command and can fake success or failure.
- A pass means the code did what the test says. It does not mean a real project changed.
- The dorm story is in `tests/test_end_to_end_offline.py`.

## Run evals

Check that the scenarios load (no cloud):

```bash
python evals/run_live.py --dry
```

Live, in your own project. This creates real resources and can cost money:

```bash
python evals/run_live.py --project YOUR_PROJECT_ID --prefix eval-1 --runs 1
```

- Results go to `evals/results/`.
- Paid cases need `--include-paid`. Delete leftovers right after.
- Mark an action `stable` only if a results file shows it passed.

## What to check live

- Plan-only creates nothing.
- A password never goes through the chat. The plan has a box for it.
- A plain yes gives nobody access. The yes names them.
- A project outside `ALLOWED_PROJECTS` is blocked.
- Running the same plan twice makes no duplicates.
- A bucket name owned by someone else fails and suggests a new name.
- A paid step waits for approval.
- No secret shows in chat or logs.
- Cleanup removes everything with your prefix.
