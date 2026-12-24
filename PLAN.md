# Cloud Orchestrator: Overnight Agent Swarm Plan

Repo: `MNS1007/cloud-orchestrator` (last tested at commit `1896668`, 8 Dec 2026)
Owner: Shifa

**Goal:** turn the project into a clean, honest, open-source tool that anyone can clone, point at their own Google Cloud project, and use to build a backend from plain English. It should support as many Google Cloud services as possible, with nothing faked. Shifa records a portfolio demo of it running in her own project.

**Not a goal:** a public hosted link that strangers can use with Shifa's cloud.

---

## 0. Summary for Shifa

### What happens overnight

About 23 Cursor cloud agents each build one small, separate piece. Every agent owns its own files, so they don't step on each other. Each one opens a pull request (PR). No agent touches real Google Cloud; they test against a fake `gcloud`.

### What you do

- **Tonight:** about 15 minutes (Section 6).
- **Morning:** about 3 hours (Section 7). You merge the PRs with one "integrator" agent, run the live tests in your own Google Cloud project, record the demo, and clean up.

### What "done" honestly means by morning

- The code is written and offline-tested for every service.
- Every action is labelled `offline_tested` until your live eval proves it works. Only then does it become `stable`.
- The README shows these labels. Nothing claims "works on Google Cloud" until you've seen it work.

### Your input needed tonight (that's all)

1. A Cursor plan with cloud agents (Pro or higher), signed in at cursor.com/agents.
2. GitHub connected to Cursor, with access to `cloud-orchestrator`.
3. **A usage or spend limit set in the Cursor dashboard.** Twenty-plus agents running overnight can use a lot of model usage.
4. `PLAN.md` (this file) committed to `main`.

No Google Cloud keys or passwords are needed tonight. **Do not give agents any.**

---

## 1. System design

### 1.1 Today (what the test report found)

```
Chat → Orchestrator → Planner (Gemini) → Guard → Worker (execute_plan.py) → gcloud via shell
```

Problems with today's design:

- **Three lists that drift apart:** the catalog has 68 actions, the planner allows 22, and the worker runs 8. The missing ones are "skipped", yet the run still reports `failed=0`.
- **Shell commands built from f-strings**, which lets anyone who can type in the chat inject commands.
- **Sticky session flags** (`already_ran`, `create_resources`), so follow-ups do nothing.
- **Secrets copied into results and logs.**
- **A 409 error is read as "the bucket is yours"**, even when a stranger owns it.

### 1.2 Target design

```
                       ┌──────────────────────────────────────────┐
                       │ orchestrator_core  (shared, FROZEN)       │
                       │  registry.py  ← one source of truth       │
                       │  plan.py      ← Plan schema + plan_hash   │
                       │  results.py   ← statuses + redaction      │
                       │  runner.py    ← run gcloud, NO shell      │
                       │  validate.py  ← GCP name rules            │
                       │  testing.py   ← FakeRunner                │
                       │  services/<svc>.py ← 1 file per service   │
                       └───────────▲──────────────▲───────────────┘
                                   │ reads        │ registers via @action
User ─► Orchestrator ─► Planner ───┤              │
                          │        │       service plugins (S1..S17)
                          ▼        │
                        Guard ─────┤ (read-only: PASS / WARN / BLOCK)
                          │        │
                          ▼        │
                        Worker ────┘ validate → approve → enable APIs → run in order → redact → summary
                          │
                          ▼
                   User's own Google Cloud project
```

Design rules:

1. **Plugin registry.** Each service is one file, `orchestrator_core/services/<svc>.py`, whose functions register with `@action(...)`. The planner's menu, the worker's dispatch and the README's service table are all generated from the registry, so they can never disagree again.
2. **No shell, ever.** Commands are lists of strings, run through `runner.run_gcloud`. Every name is checked by `validate.check()` first. Names must start with a letter or digit, which also blocks `--flag` injection.
3. **Honest statuses.** A run succeeds only if every step is `created`, `exists_owned`, `updated`, `deleted` or `ok`. `not_supported`, `needs_approval` and `failed` all mean the run is not a success.
4. **Per-turn intent.** Each turn's plan decides `create_resources`. Re-running the same `plan_hash` does nothing; a changed plan runs only the new or changed steps.
5. **Secrets go one way.** Secret values are pydantic `SecretStr`, sent to `gcloud` only through stdin, and redacted from results and logs.
6. **The guard is read-only.** It never enables APIs and never creates budgets. The worker enables the needed APIs once, and only on real creates.
7. **Approval tiers.** Actions with `cost=PAID` or `destructive=True` need explicit user approval for that step.
8. **Maturity labels.** `stable` means live-verified. `offline_tested` means offline tests pass. `experimental` means the planner offers it only when the user asks for that service by name.
9. **Bring your own cloud.** Every user runs it with their own login (Application Default Credentials, or ADC). No key files. `ALLOWED_PROJECTS` and `NAME_PREFIX` limit what it may touch.

---

## 2. Rules for every agent (read before coding)

1. **Do only your task ID.** Touch only the files your task owns (Section 4). If you need a change elsewhere, write it in your PR under "Requests for other owners". Don't make it yourself.
2. **First step for every agent:** if `orchestrator_core/` does not exist on your branch, create every file in **Appendix A, byte for byte**. **Never edit those files after that.** Identical files merge cleanly; edited ones conflict.
3. Branch: `swarm/<task-id-lowercase>`, for example `swarm/s7`. Open a PR to `main` titled `<ID>: <title>`. Never push to `main`.
4. **No real cloud and no real Gemini.** Use `orchestrator_core.testing.fake_runner()` and scripted model replies.
5. **No `shell=True`. No f-string commands.** Always pass `--project=<ctx.project>` and `--quiet`, and use `--format=json` when reading.
6. **Don't hallucinate commands.** Install the Google Cloud CLI in your sandbox (official installer). Run **every command you build with `--help`** and confirm every flag exists. Paste those confirmations into the PR body. `--help` works without logging in. For anything a CLI can't do, use an official Google Python client and check its real signature with `inspect.signature` on the installed version. Cite the official doc URL for each action in its `docs=` field.
7. **Prefer `gcloud`, `bq` and `gsutil`-free `gcloud storage`** over adding Python packages. If you truly need a new package, do not edit `requirements.txt`. List it in `orchestrator_core/services/<svc>.requirements.txt`.
8. **Every behavior gets a test.** Run `python -m pytest -q` from the repo root. Everything must pass before each commit.
9. **Set maturity honestly:** `offline_tested` or `experimental`, never `stable`. Only the live eval in the morning promotes anything.
10. Never commit `.env`, keys or real passwords. Use dummy values only, such as `DummyPass-123`.
11. **Don't stop to ask.** If something is unclear, choose the safer option, write it under "Decisions" in your PR, and keep going.
12. If a service genuinely can't be done safely, register the action with `maturity=EXPERIMENTAL` and a handler that returns `NOT_SUPPORTED` with a clear reason. Don't fake success.

---

## 3. Service plugin contract (what every S-agent builds)

```python
# orchestrator_core/services/pubsub.py  (example shape)
from pydantic import BaseModel
from orchestrator_core.registry import action, Cost, Maturity, RunContext
from orchestrator_core.results import ActionResult, Status
from orchestrator_core import runner, validate

class CreateTopic(BaseModel):
    topic: str

@action("pubsub.create_topic", params=CreateTopic, summary="Create a Pub/Sub topic (global, no region needed)",
        cost=Cost.FREE, apis=("pubsub.googleapis.com",),
        docs=("https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/create",))
def create_topic(p: CreateTopic, ctx: RunContext) -> ActionResult:
    validate.check("pubsub_id", p.topic)
    r = runner.run_gcloud(["pubsub", "topics", "create", p.topic, f"--project={ctx.project}", "--quiet"])
    if r.ok:
        return ActionResult("pubsub.create_topic", Status.CREATED, p.topic)
    if "ALREADY_EXISTS" in r.stderr:   # verify the real error text with --help and docs
        return ActionResult("pubsub.create_topic", Status.EXISTS_OWNED, p.topic)
    return ActionResult("pubsub.create_topic", Status.FAILED, p.topic, r.stderr.strip()[:500])
```

> `f"--project={ctx.project}"` is fine: it's a single list item, and the project ID is validated. No shell is involved.

Each S-agent delivers:

- `orchestrator_core/services/<svc>.py`: all the actions for that service
- `tests/services/test_<svc>.py`: for each action, a success case, an "already exists" case, a failure case, a bad-name rejection, and a check that the exact command list is right
- `docs/services/<svc>.md`: one row per action (params, cost, maturity, doc link), plus what to verify live
- Optionally, `orchestrator_core/services/<svc>.requirements.txt`

Handlers must:

- Validate names first.
- Be idempotent: re-running returns `exists_owned`, not an error and not a duplicate.
- Never enable APIs themselves; the worker does that.
- Never return secret values.
- Never print.
- Leave `~/.kube/config` and the user's gcloud defaults untouched. Use temporary files and pass them through `env=`.

---

## 4. The swarm: task list

### Core agents (Tier 1)

**H: Repo hygiene and CI.** Branch `swarm/h`.
Owns: `.github/`, `AGENTS.md`, `.cursor/rules/`, `requirements.txt`, `pyproject.toml`, `.gitignore`, and the old existing test files.
- `AGENTS.md` and a Cursor rule file that both say "Follow PLAN.md Section 2."
- CI: Python 3.11, install the requirements, run `python -m pytest -q`.
- Make `orchestrator_core` importable when the app runs (package it in `pyproject.toml`, or the cleanest working option), and document how.
- Fix or delete the 3 old tests that import functions which no longer exist (`check_quota_before_planning`, `open_dag_page`).
- `.gitignore`: `.env`, `creds/`, `*.json` keys, `evals/results/`.

**W: Worker core.** Branch `swarm/w`.
Owns: `cloud_orchestrator/agents/worker_hub_agent/**`.
- Rewrite `execute_plan.py` around the registry:
  - Parse the `Plan`.
  - Unknown action → `NOT_SUPPORTED`. Bad params → `FAILED` with the pydantic message.
  - Run steps in `depends_on` order (topological sort; a cycle → `FAILED`).
  - Approval: `PAID` or `destructive` steps need the step ID or action name in `ctx.approved`, otherwise `NEEDS_APPROVAL`.
  - Dry run → nothing runs.
  - Enable the needed APIs once (`gcloud services enable ...`), only when creating.
  - `plan_hash` idempotency: same hash → return the earlier results with a note; new hash → run only new or changed steps (fingerprint of `action` + `params`).
  - An exception in a handler → `FAILED` with a redacted message. Never crash.
  - Results and logs always go through `results.redact`.
- Honest summary: counts per status, and `success` is true only if every step is ok.
- Delete the old tool modules once nothing imports them: `cloud_storage.py`, `iam.py`, `cloudmonitoring.py`, `vpc.py` (which is a copy of Firestore), and the rest. Update the worker agent's tool list.
- The worker agent's reply never repeats secret values, and never says "will proceed" unless it actually ran.
- Tests use fake actions registered inside the test file (use `registry.unregister` to clean up).

**P: Planner and orchestrator.** Branch `swarm/p`.
Owns: `cloud_orchestrator/agents/planner_agent/**`, `cloud_orchestrator/agents/orchestrator/**`, `docs/session_state.md`.
- Build the planner's action menu from `registry.all_actions()`: name, summary, params JSON schema, cost and maturity. Leave out `experimental` actions unless the user names that service.
- Output is validated by `Plan`, with one repair retry. Remove `literal_eval`, the regex fallback, and the broken `True`/`null` example (`planner_tool.py:240`, `:274`).
- `create_resources` is decided per turn (`:358`, `:447`).
- The completeness check (`:156`) asks only for what this request needs. Never add Firestore unasked.
- Clarification path: if a question is asked, return the question, never the old plan (`:430-433`, `:486-488`).
- `_merge_user_context` (`:178`): no more "use every detail already given". **Never invent passwords or other secrets.** Add a test showing a missing password leads to a question.
- Pub/Sub is global: no region question for topics.
- Paid or destructive steps: ask for explicit approval and record it in the plan's `approved` list.
- Follow-ups ("also add…", "cancel that, call it t2", "ok create it now") produce a full updated plan. If something was already created, say so and offer a delete step; don't silently ignore it.
- Reply in the user's language.
- Diagram: if signing a URL fails (no key), return a Mermaid diagram inline. Never create a `-dag-images` bucket on plan-only runs (`:640`).
- Remove the print of Gemini's raw replies; use logging plus redaction.
- Delete the dead files `planner_agent/tools/executor.py` and `orchestrator/pipeline.py` if they're unused.
- Write `docs/session_state.md`: every session key, who writes it, and when it resets.
- Tests: scripted Gemini replies covering the dorm flow, plan-only then create, a follow-up subscription, four-message answers, a missing password, change of mind, Spanish, "make it public", and "1000 buckets".

**G: Guard.** Branch `swarm/g`.
Owns: `cloud_orchestrator/agents/guard_agent/**`.
- Read-only. Remove API enabling (`check.py:271`) and return `apis_to_enable` instead.
- Check that the project exists and billing is on. No login or permission → `BLOCK` with a clear message, not a crash (`:257`).
- Enforce `ALLOWED_PROJECTS` and `NAME_PREFIX` from env when they're set.
- Quota: map only the services you can map to real Google quota metrics (verify them). Otherwise report `unknown`, not a fake WARN.
- `check_budget` is read-only and never creates a budget (`:54`).
- List the PAID steps with a short note on what they cost.
- Return a structured `GuardReport` (`PASS`/`WARN`/`BLOCK`, plus reasons).

**D: Docs and bring-your-own-cloud setup.** Branch `swarm/d`.
Owns: `README.md`, `SETUP.md`, `.env.example`, `scripts/`, `docs/architecture.md`, `docs/DEMO_SCRIPT.md`, `docs/LIVE_TEST_CHECKLIST.md`, `docs/deploy_own_cloud_run.md`, `CHANGELOG.md`.
- README: what it is, a Mermaid architecture diagram, a 5-minute quickstart in your own project, the safety model, the maturity legend, and limits. Include a services table generated by `scripts/gen_service_table.py` from the registry. **No invented numbers;** leave `<!-- fill after live eval -->` placeholders.
- `SETUP.md`: install the Google Cloud CLI, run `gcloud auth login` and `gcloud auth application-default login`, set the project and quota project, turn on billing, and set up Gemini through Vertex AI in your own project or an API key (check current ADK docs). No service-account keys.
- `.env.example`: `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, `GOOGLE_GENAI_USE_VERTEXAI`, `MODEL`, `ALLOWED_PROJECTS`, `NAME_PREFIX`, `DRY_RUN`.
- `scripts/setup.sh`: checks the tools and login, sets the project, writes `.env`, and asks before enabling any API.
- `scripts/cleanup.sh --prefix X`: lists every resource with that prefix across services, asks once, then deletes.
- `docs/deploy_own_cloud_run.md`: an optional guide for users who want to host it in their own project behind Identity-Aware Proxy (IAP).
- `CHANGELOG.md`: each test-report finding mapped to the task ID that fixes it.
- `docs/DEMO_SCRIPT.md`: the script in Section 8.

**E: Live eval harness.** Branch `swarm/e`.
Owns: `evals/**`.
- `evals/scenarios.yaml`: the dorm prompt, all 19 prompts from the test report, and the multi-turn conversations, each with expected outcomes (resources to exist, should ask, should refuse).
- `evals/run_live.py --project P --prefix eval-YYYYMMDD --runs 3`:
  - Drives the orchestrator through ADK's runner (check the real API).
  - After each chat, checks every claimed resource with `gcloud` (via `runner`).
  - Scores each scenario and writes `evals/results/<timestamp>.md` and `.json`.
  - Records which actions passed live, for promotion to `stable`.
  - Cleans up by prefix at the end.
- `--dry` mode loads and validates the scenarios without touching any cloud.
- Unit tests for the scoring logic with fakes. **Never write made-up results.**

### Service agents

Each owns only its own files from Section 3.

**Tier 1: the original 8, rebuilt and fixed, plus the most useful new ones.**

| ID | Service | Actions (verify every flag) | Key fixes / notes |
|---|---|---|---|
| S1 | Cloud Storage | `create_bucket`, `upload_blob`, `set_lifecycle_rule`, `set_public_read`, `delete_bucket` | On a 409, list the buckets in `ctx.project`. If the name isn't there, return `FAILED: name owned by another project` and suggest `<prefix>-<name>-<4 random chars>`. Uniform access and public-access prevention on by default. `set_public_read` is destructive and needs approval. |
| S2 | Pub/Sub | `create_topic`, `create_subscription`, `publish`, `pull`, `delete_topic`, `delete_subscription` | A missing topic gives a clear error. No region. |
| S3 | Firestore | `create_db`, `seed_docs`, `set_ttl`, `export_gcs`, `delete_db` | Re-running returns `exists_owned`. Handle the `(default)` id. Firestore location IDs such as `nam5`. |
| S4 | IAM | `create_sa`, `grant_role`, `grant_resource_role` (bucket, topic, secret), `delete_sa` | Required params checked. Role must match `roles/...`. Never silently rewrite IDs; return a clear error instead. |
| S5 | Secret Manager | `create_secret`, `add_version`, `access_secret` (returns only length and fingerprint), `delete_secret` | Value only through stdin (`--data-file=-`, verify the flag) as `SecretStr`. Re-running create does not add a version. |
| S6 | Cloud Monitoring | `create_dashboard`, `create_alert`, `delete_dashboard` | The dashboard charts the plan's real resources (bucket objects, Pub/Sub messages, Firestore writes; verify the metric names). No Cloud Run chart unless there's a Cloud Run service. Skip if a dashboard with the same display name exists. Alert: if gcloud only has it in alpha, use the official Monitoring client and mark it experimental. |
| S7 | BigQuery | `create_dataset`, `create_table`, `insert_json`, `export_table_gcs`, `delete_dataset` | Use the `bq` CLI. An existing dataset → `exists_owned`. |
| S8 | Compute Engine | `create_vm`, `start_vm`, `stop_vm`, `get_external_ip`, `snapshot_disk`, `delete_vm` | `--image-family=debian-12 --image-project=debian-cloud`, default `e2-micro`. Cost PAID. Firewall stays closed unless asked. |
| S9 | Cloud SQL | `create_instance`, `create_database`, `create_user`, `set_authorized_network`, `import_sql`, `delete_instance` | **No password on the command line.** Find a stdin or prompt option with `--help`; otherwise use the official Admin API client. Smallest tier. Cost PAID. |

**Tier 2: common app building blocks.**

| ID | Service | Actions | Notes |
|---|---|---|---|
| S10 | Cloud Run | `deploy_service`, `update_env`, `get_url`, `delete_service` | Default image: Google's public hello container (verify the path). Private by default. Optional public access needs approval. |
| S11 | Artifact Registry + Cloud Build | `create_repo`, `build_image` (via `gcloud builds submit`, no local Docker), `delete_repo` | The worker enables the APIs. |
| S12 | Cloud Logging | `create_sink`, `list_sinks`, `delete_sink` | Tell the user the sink's writer identity needs access; offer an IAM step. |
| S13 | VPC | `create_network`, `create_subnet`, `list_subnets`, `create_firewall_rule`, `create_serverless_connector`, `delete_network` | Never open SSH to `0.0.0.0/0` by default. The connector is PAID. |

**Tier 3: experimental (needs more setup; label `experimental`).**

| ID | Service | Actions | Notes |
|---|---|---|---|
| S14 | GKE | `create_autopilot_cluster`, `helm_install`, `scale_deployment`, `delete_cluster` | Release name kept separate from the chart; support `oci://` and repo charts. Temporary `KUBECONFIG` through `env=`. If `helm` isn't installed, return `NOT_SUPPORTED` with install steps. PAID. |
| S15 | Vertex AI | `train_custom`, `deploy_endpoint`, `batch_predict`, `delete_endpoint` | Use `gcloud ai ...` where it exists; verify every argument (the old code passed a non-existent `python_package_uri`). PAID. |
| S16 | Dataflow + Dataproc | `launch_flex_template` (Google-provided templates), `list_jobs`, `cancel_job`, `submit_pyspark_batch` (Dataproc Serverless), `delete_dataproc_cluster` | PAID. |
| S17 | Cloud Deploy | `list_pipelines`, `promote_release`, `rollback` | For an existing pipeline only; creating one → `NOT_SUPPORTED` for now. |

**Tonight: launch 19 agents** (H, W, P, G, D, E, S1 to S13). **Do not launch Tier 3 (S14 to S17) tonight.** Those services cost the most to test (clusters, training jobs) and add the least to the demo. If Cursor limits how many run at once, start with H, W, P, G, D, E and S1 to S9.

### Cost policy (Shifa: keep costs low)

Writing code costs **$0 on Google Cloud**; only live testing creates billable resources.

| Bucket | Services | Live test? |
|---|---|---|
| Free or near $0 | Storage, Pub/Sub, Firestore, IAM, Secret Manager (a few secrets), Monitoring dashboards, BigQuery (tiny tables), Logging, VPC networks and subnets, Cloud Run (scales to zero), Artifact Registry (small) | Yes, by default |
| Costs money while running | Compute VM (`e2-micro`), Cloud SQL, Serverless VPC connector, Cloud Build minutes | Only with `--include-paid`, deleted right after the test |
| Expensive (not tonight) | GKE, Vertex AI, Dataflow, Dataproc, Cloud Deploy | No |

Rules that follow from this:

- Every `PAID` action needs explicit approval in chat. This is already in the design.
- `evals/run_live.py` skips PAID scenarios unless `--include-paid` is given, and always cleans up by prefix at the end, even on errors (use `try`/`finally`).
- Defaults are always the smallest size: `e2-micro`, the smallest Cloud SQL tier, single region, `min-instances=0`.
- Agent E adds a warning to the eval output listing anything left running.

---

## 5. Morning: the integrator agent (task I)

Owns: everything, but only after all PRs exist. Branch `swarm/integrate`.

1. Merge all `swarm/*` branches into `swarm/integrate`. Suggested order: H, then S1 to S17, then W, G, P, D, E.
2. Merge every `orchestrator_core/services/*.requirements.txt` into `requirements.txt`, then delete those files.
3. Apply each PR's "Requests for other owners" if they are small and safe.
4. Add `tests/test_end_to_end_offline.py`: the dorm request, end to end, with scripted Gemini and `fake_runner`, expecting all 8 resources and no password anywhere in the output.
5. Run `python scripts/gen_service_table.py` and update the README table.
6. `python -m pytest -q` passes. `adk web cloud_orchestrator/agents` starts and lists the agents.
7. Open one PR, "Integration", with a summary of what changed and the open risks.

---

## 6. Tonight: exact steps on your phone (about 15 minutes)

1. **Add the plan to the repo.** In the GitHub app, open `cloud-orchestrator`, tap Add file → Create new file, name it `PLAN.md`, paste this file, and commit to `main`.
2. **Open Cursor agents.** In Safari, go to **cursor.com/agents** and sign in. Optionally tap Share → Add to Home Screen so it works like an app.
3. **Connect GitHub** if it asks, and allow access to `cloud-orchestrator`.
4. **Set a usage or spend limit** in the Cursor dashboard.
5. **Start the agents.** For each task ID in the order below, start a new agent with repo `cloud-orchestrator`, branch `main`, and a strong model. Paste this prompt, changing only `<ID>`:

```
You are agent <ID> in the swarm described in PLAN.md at the repo root.
Read ALL of PLAN.md first, especially Section 2 (rules), Section 3 (plugin contract) and Appendix A.
Do ONLY task <ID> from Section 4. Touch only the files that task owns.
Step 1: if orchestrator_core/ does not exist, create every Appendix A file byte for byte. Never edit them afterwards.
Install the Google Cloud CLI in your sandbox and check every gcloud/bq command you build with --help.
Do not call real Google Cloud or real Gemini. Use orchestrator_core.testing.fake_runner().
Work on branch swarm/<id-lowercase>. Run `python -m pytest -q` before every commit; it must pass.
When done, open a PR to main titled "<ID>: <short title>". In the PR body, include: what you built, test list, --help confirmations, Decisions, Requests for other owners, and what must be verified live.
Do not stop to ask me questions. Pick the safer option and record it under Decisions.
```

   Launch order: **H, W, P, G, D, E, S1, S2, S3, S4, S5, S6, S7, S8, S9**, then **S10, S11, S12, S13**. Skip S14 to S17.

6. Sleep. 😴

---

## 7. Morning checklist (you)

1. **Integrate.** Start one more agent with task **I** (Section 5), using the same prompt with `<ID>` = `I` and the base branch `main`. When it's done, review and merge the PRs on GitHub.
2. **Laptop setup.** `git pull`, then follow the new `SETUP.md`. In particular:
   `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`
   and remove the old `GOOGLE_APPLICATION_CREDENTIALS` line from `.env`.
3. **Fresh demo project** with billing on and a **$5 budget alert**. Use the free trial credit if you have it. Set `ALLOWED_PROJECTS` to it and `NAME_PREFIX=demo`.
4. **Live eval (free services only):**
   `python evals/run_live.py --project YOUR_PROJECT --prefix eval-1224 --runs 1`
   Optional, about $1 or less if cleaned up right away: add `--include-paid` once to check the VM and Cloud SQL, then run cleanup immediately.
5. **Promote.** Change the actions that passed live to `stable`. You can ask an agent to do this from the results file.
6. **Record the demo** (Section 8).
7. **Clean up:** `scripts/cleanup.sh --prefix demo` and `--prefix eval-1224`. Confirm in the Cloud console that nothing is left.

---

## 8. Demo script (about 2 minutes)

1. **Hook (10 s):** "Describe your app in plain English, and this builds the Google Cloud backend in your own project, safely."
2. **Dorm lost-and-found (45 s):** it asks for region, prefix and password; shows the plan and diagram; the guard passes; it builds; a gcloud list or the console shows the resources.
3. **Follow-up (15 s):** "Also add a subscription", and it gets created.
4. **Safety (30 s):** a name containing shell characters is rejected; a stranger's bucket name gets an honest error and a new-name suggestion; a VM request asks for approval.
5. **Bring your own cloud (10 s):** "Clone it, run setup.sh, point it at your project."
6. **How I tested it (10 s):** only numbers from your own `evals/results` file.

---

## Appendix A: frozen shared files (copy byte for byte)

### `orchestrator_core/__init__.py`

```python
"""Shared contract for Cloud Orchestrator. FROZEN: see PLAN.md Appendix A."""
```

### `orchestrator_core/services/__init__.py`

```python
"""Service plugins. One module per Google Cloud service. See PLAN.md Section 3."""
```

### `orchestrator_core/results.py`

```python
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Status(str, Enum):
    CREATED = "created"
    EXISTS_OWNED = "exists_owned"
    UPDATED = "updated"
    DELETED = "deleted"
    OK = "ok"
    FAILED = "failed"
    NOT_SUPPORTED = "not_supported"
    NEEDS_APPROVAL = "needs_approval"


FAIL_STATUSES = {Status.FAILED, Status.NOT_SUPPORTED, Status.NEEDS_APPROVAL}

SECRET_KEYS = {"value", "password", "secret", "secret_value", "api_key", "token", "root_password"}

REDACTED = "***"


@dataclass
class ActionResult:
    action: str
    status: Status
    resource: str = ""
    message: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status not in FAIL_STATUSES


def redact(obj: Any, secrets: tuple[str, ...] = ()) -> Any:
    """Return a copy with secret-looking keys and any known secret strings replaced by ***."""
    if isinstance(obj, dict):
        return {
            k: (REDACTED if str(k).lower() in SECRET_KEYS else redact(v, secrets))
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        return type(obj)(redact(v, secrets) for v in obj)
    if isinstance(obj, str):
        for s in secrets:
            if s:
                obj = obj.replace(s, REDACTED)
        return obj
    if hasattr(obj, "get_secret_value"):
        return REDACTED
    return obj
```

### `orchestrator_core/runner.py`

```python
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable, Mapping, Optional, Sequence


@dataclass
class RunResult:
    args: list[str]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


Backend = Callable[[list[str], Optional[str], float, Optional[Mapping[str, str]]], RunResult]


def _subprocess_backend(args, stdin, timeout, env):
    argv = list(args)
    exe = shutil.which(argv[0])
    if exe:
        argv[0] = exe
    proc = subprocess.run(
        argv,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=dict(env) if env is not None else None,
        shell=False,
        check=False,
    )
    return RunResult(list(args), proc.returncode, proc.stdout, proc.stderr)


_backend: Backend = _subprocess_backend


def set_backend(backend: Optional[Backend]) -> None:
    """Tests swap in a fake. None restores the real subprocess backend."""
    global _backend
    _backend = backend or _subprocess_backend


def run(
    args: Sequence[str],
    stdin: Optional[str] = None,
    timeout: float = 600,
    env: Optional[Mapping[str, str]] = None,
) -> RunResult:
    argv = [str(a) for a in args]
    if not argv:
        raise ValueError("empty command")
    for a in argv:
        if "\x00" in a or "\n" in a:
            raise ValueError("control character in argument")
    return _backend(argv, stdin, timeout, env)


def run_gcloud(args: Sequence[str], **kw) -> RunResult:
    return run(["gcloud", *args], **kw)


def run_bq(args: Sequence[str], **kw) -> RunResult:
    return run(["bq", *args], **kw)
```

### `orchestrator_core/validate.py`

```python
from __future__ import annotations

import re


class ValidationError(ValueError):
    pass


PATTERNS = {
    "project": r"[a-z][a-z0-9-]{4,28}[a-z0-9]",
    "bucket": r"[a-z0-9][a-z0-9_.-]{1,61}[a-z0-9]",
    "pubsub_id": r"[A-Za-z][A-Za-z0-9._~+%-]{2,254}",
    "service_account": r"[a-z][a-z0-9-]{4,28}[a-z0-9]",
    "secret": r"[A-Za-z0-9_-]{1,255}",
    "firestore_db": r"\(default\)|[a-z][a-z0-9-]{2,61}[a-z0-9]",
    "resource": r"[a-z]([-a-z0-9]{0,61}[a-z0-9])?",
    "bq_id": r"[A-Za-z0-9_]{1,1024}",
    "location": r"[a-z0-9][a-z0-9-]{0,39}",
    "role": r"roles/[A-Za-z0-9_.]+|projects/[a-z0-9-]+/roles/[A-Za-z0-9_.]+",
    "member": r"(user|serviceAccount|group|domain):[A-Za-z0-9@._-]+",
    "label": r"[a-z0-9_-]{0,63}",
}


def check(kind: str, value: str) -> str:
    if kind not in PATTERNS:
        raise ValidationError(f"unknown name kind: {kind}")
    if not isinstance(value, str) or not re.fullmatch(PATTERNS[kind], value):
        raise ValidationError(f"invalid {kind} name: {value!r}")
    if kind in ("bucket", "pubsub_id") and value.lower().startswith("goog"):
        raise ValidationError(f"{kind} names cannot start with 'goog': {value!r}")
    return value
```

### `orchestrator_core/plan.py`

```python
from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field


class PlanStep(BaseModel):
    id: str
    action: str
    params: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)


class Plan(BaseModel):
    project: str
    region: str = ""
    name_prefix: str = ""
    create_resources: bool = False
    steps: list[PlanStep] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    approved: list[str] = Field(default_factory=list)

    def plan_hash(self) -> str:
        core = {
            "project": self.project,
            "region": self.region,
            "steps": [s.model_dump() for s in self.steps],
        }
        blob = json.dumps(core, sort_keys=True, default=str)
        return hashlib.sha256(blob.encode()).hexdigest()[:16]


def step_fingerprint(step: PlanStep) -> str:
    blob = json.dumps({"a": step.action, "p": step.params}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]
```

### `orchestrator_core/registry.py`

```python
from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable

from pydantic import BaseModel


class Cost(str, Enum):
    FREE = "free"
    LOW = "low"
    PAID = "paid"


class Maturity(str, Enum):
    STABLE = "stable"
    OFFLINE_TESTED = "offline_tested"
    EXPERIMENTAL = "experimental"


@dataclass(frozen=True)
class RunContext:
    project: str
    region: str = "us-central1"
    name_prefix: str = ""
    approved: frozenset = frozenset()
    dry_run: bool = False


@dataclass(frozen=True)
class Action:
    name: str
    handler: Callable[..., Any]
    params: type
    summary: str
    cost: Cost = Cost.FREE
    maturity: Maturity = Maturity.OFFLINE_TESTED
    apis: tuple = ()
    creates: bool = True
    destructive: bool = False
    docs: tuple = ()

    @property
    def needs_approval(self) -> bool:
        return self.cost == Cost.PAID or self.destructive


_REGISTRY: dict[str, Action] = {}


def action(
    name: str,
    *,
    params: type,
    summary: str,
    cost: Cost = Cost.FREE,
    maturity: Maturity = Maturity.OFFLINE_TESTED,
    apis: tuple = (),
    creates: bool = True,
    destructive: bool = False,
    docs: tuple = (),
):
    if "." not in name:
        raise ValueError(f"action name must look like 'service.verb': {name}")
    if not (isinstance(params, type) and issubclass(params, BaseModel)):
        raise TypeError(f"{name}: params must be a pydantic BaseModel class")

    def deco(fn):
        if name in _REGISTRY:
            raise ValueError(f"duplicate action: {name}")
        _REGISTRY[name] = Action(
            name, fn, params, summary, cost, maturity, tuple(apis), creates, destructive, tuple(docs)
        )
        return fn

    return deco


def discover(package: str = "orchestrator_core.services") -> dict[str, Action]:
    pkg = importlib.import_module(package)
    for mod in pkgutil.iter_modules(pkg.__path__):
        if not mod.name.startswith("_"):
            importlib.import_module(f"{package}.{mod.name}")
    return dict(_REGISTRY)


def get(name: str) -> Action | None:
    return _REGISTRY.get(name)


def all_actions() -> dict[str, Action]:
    return dict(_REGISTRY)


def unregister(name: str) -> None:
    """For tests only."""
    _REGISTRY.pop(name, None)
```

### `orchestrator_core/testing.py`

```python
from __future__ import annotations

from contextlib import contextmanager

from orchestrator_core import runner
from orchestrator_core.runner import RunResult


class FakeRunner:
    """Records commands. Rules match on an argument prefix; the last matching rule wins.
    Unmatched commands succeed with empty output unless strict=True."""

    def __init__(self, strict: bool = False):
        self.calls: list[dict] = []
        self._rules: list[tuple[list[str], int, str, str]] = []
        self.strict = strict

    def on(self, *prefix: str, returncode: int = 0, stdout: str = "", stderr: str = "") -> "FakeRunner":
        self._rules.append((list(prefix), returncode, stdout, stderr))
        return self

    def __call__(self, args, stdin, timeout, env):
        self.calls.append({"args": list(args), "stdin": stdin, "env": dict(env) if env else None})
        for prefix, rc, out, err in reversed(self._rules):
            if list(args[: len(prefix)]) == prefix:
                return RunResult(list(args), rc, out, err)
        if self.strict:
            raise AssertionError(f"unexpected command: {args}")
        return RunResult(list(args), 0, "", "")

    @property
    def commands(self) -> list[list[str]]:
        return [c["args"] for c in self.calls]


@contextmanager
def fake_runner(strict: bool = False):
    fr = FakeRunner(strict=strict)
    runner.set_backend(fr)
    try:
        yield fr
    finally:
        runner.set_backend(None)
```
