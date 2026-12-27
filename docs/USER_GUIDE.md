# User guide

This guide is for someone running Cloud Orchestrator on their own machine, against their own Google Cloud project. It describes the Swarm 2 experience after the parallel branches are merged: one chat voice, a local web app, a live diagram, and developer terminal logs.

On a checkout of `swarm2/base` alone, some of those pieces are still on sibling branches. The web app command is `python -m orchestrator_core.server` (U2). Conversation cards come from U1. The diagram comes from U3. Terminal logs come from U4. GKE, Vertex AI, Dataflow, Dataproc, and Cloud Deploy come from X1 and X2.

No live eval numbers are claimed here. Live figures stay `<!-- fill after live eval -->` until you have your own `evals/results/` file.

## Where to go

1. Follow [SETUP.md](../SETUP.md): install Python 3.11+, the Google Cloud CLI, sign in, and run `./scripts/setup.sh --project YOUR_PROJECT_ID`.
2. From the repo root, start the web app:

```bash
python -m orchestrator_core.server
```

3. Open [http://127.0.0.1:8080](http://127.0.0.1:8080). The server binds to localhost by default. `UI_HOST` and `UI_PORT` change that.

Optional developer surfaces:

- `adk web cloud_orchestrator/agents` — raw ADK session view at [http://127.0.0.1:8000](http://127.0.0.1:8000). Chat through the `orchestrator` agent.
- The terminal that started the web app — developer logs from the event bus, once U4 is merged. Set `LOG_STYLE=plain` if your terminal has no emojis, or `LOG_STYLE=json` for machine-readable lines.

This is not a public hosted app. Each person uses their own login (Application Default Credentials). Do not paste real passwords into screenshots.

## What you will see

The first screen is an empty state titled **What to type**. It asks for the backend you want, the project, and a short name prefix. It offers three example prompts:

- Dorm lost-and-found: photos, item records, notifications, and a status page.
- Create a Cloud Storage bucket for app photos in us-central1.
- Plan a Pub/Sub topic and subscription for order events. Wait for my yes.

The page is split:

| Side | What it is |
| --- | --- |
| Left | Chat. You talk only to the main assistant. Helper agents do not speak in the chat. |
| Right | Tabs: **Progress**, **Diagram**, **Results**, **Cleanup**. |

A typical turn looks like this:

1. You describe the app.
2. If something required is missing, you get a short question card: at most three questions, and never a question about a fact you already gave. A missing database password is asked, never invented.
3. You get a **Plan** card: project, region, one row per step (what it is for, and the cost tier), a Mermaid diagram, and a cost note. Plan-only ends with “Reply **yes** to build it.” Nothing is created yet.
4. After you approve, **Progress** moves Planning → Checking → Building (n/total) → Done.
5. **Results** lists what was made. **Cleanup** shows the command for this session’s prefix.

The assistant replies in your language when it can (English and Spanish templates exist). Errors are explained in plain language, with one suggested fix. Secret values are redacted from chat, events, logs, and the UI.

<!-- screenshot: web app after a plan-only dorm request, Plan card visible in chat, Diagram tab open. Capture after Swarm 2 merge. -->

> Screenshot placeholder: plan card and Diagram tab. Add a real capture. No image is committed here.

## How to read the results

After a create turn, open the **Results** tab. Each card is one resource:

| Field | How to read it |
| --- | --- |
| Name | The resource id in your project. |
| Purpose | What it is for, in the words of your request. |
| Status | `created`, `exists_owned`, `updated`, `deleted`, or `ok` means that step succeeded. `needs_approval`, `not_supported`, and `failed` mean the run is not a success. |
| Cost badge | `free`, `low`, or `paid` from the action registry. |
| Console link | Opens that resource in the Google Cloud console for your project. |
| Copy buttons | Copy the name or the console URL. |

The chat also shows a **Results** table with the same rows, then two or three next steps, for example uploading a test photo or publishing a test Pub/Sub message.

A run succeeds only when every step is one of the success statuses above. If a paid step is waiting, the card says it needs approval. Reply with a clear yes for that step. If a name is owned by another project, you get an honest error and a suggestion to pick a new name.

Confirm claimed resources in the console or with `gcloud`. Offline tests do not prove a live create.

## How to read the diagram

Open the **Diagram** tab after a plan exists.

- Nodes are plan steps, grouped by service, with a short label, a service icon, and a cost badge.
- Edges follow `depends_on`. The layout runs left to right.
- Colors follow live `step_end` events:

| Color | Meaning |
| --- | --- |
| Grey | Pending. Not started. |
| Blue | Running. |
| Green | Created, already owned, updated, deleted, or ok. |
| Amber | Needs approval. Paid or destructive steps start here until you approve. |
| Red | Failed or not supported. |

Tap a node to see details. Export PNG or SVG from the diagram toolbar if you need a still image. The chat Plan card also includes Mermaid text, so you can read the graph without the interactive view.

The diagram does not upload images to a bucket and does not need a signed URL.

<!-- screenshot: Diagram tab during a build, mixed pending / running / created colors. Capture after Swarm 2 merge. -->

> Screenshot placeholder: live diagram. Add a real capture. No image is committed here.

## How to clean up

Use the same prefix you used for the demo (`NAME_PREFIX`, often `demo`).

From the web app, open **Cleanup**. After a plan sets a name prefix, the tab shows:

```bash
python scripts/cleanup.py --prefix demo
```

Copy the command, run it in the repo root, and answer the prompt. The script lists matching resources, asks once, then deletes. It refuses unsafe prefixes such as `default`.

macOS or Linux wrapper:

```bash
./scripts/cleanup.sh --prefix demo
```

Windows:

```bash
python scripts/cleanup.py --prefix demo
```

Then open the Google Cloud console and confirm nothing you still need was named with that prefix. Paid leftovers (VMs, Cloud SQL, GKE clusters, Dataflow jobs, Dataproc batches, Vertex endpoints) keep billing until they are gone.

The cleanup script looks for prefix matches across the services it knows, including Storage, Pub/Sub, Compute, Cloud SQL, Cloud Run, GKE, Dataflow, and Dataproc. Cloud Deploy pipelines are not created by this tool; do not expect cleanup to invent or delete a pipeline you made by hand.

## What costs money

Writing and offline-testing this repo costs $0. Live use bills **your** Google Cloud project.

| What | Cost |
| --- | --- |
| Gemini planning calls | Billed through Vertex AI or the Gemini API, depending on your `.env`. |
| Registry cost `free` | The action is not gated as paid. Google Cloud can still bill stored data, operations, or network use. |
| Registry cost `low` | Small ongoing or per-use charges. Examples on this tree: BigQuery, Cloud Run, Firestore, Secret Manager, Artifact Registry repos. |
| Registry cost `paid` | Needs explicit approval. On this tree: Cloud SQL, Compute Engine VMs, Cloud Build image builds, Serverless VPC Access connectors. |
| Swarm 2 Tier 3 | GKE, Vertex AI, Dataflow, Dataproc, and Cloud Deploy are **experimental** and **PAID**. They land with Swarm 2. Do not run them on the default live eval. If you try them, use `--include-paid` only in a project you own, then clean up immediately. |

Before the first live create:

- Turn billing on.
- Set a small budget alert (the morning checklist suggests $5).
- Set `ALLOWED_PROJECTS` to the demo project and `NAME_PREFIX=demo`.
- Prefer plan-only until you mean to create.
- Keep `DRY_RUN=true` if you only want validation.

Paid or destructive steps stay blocked until you approve that step. A VM request should ask for approval and should not start until you say yes.

Live pass rates: <!-- fill after live eval -->

## Terminal logs (split screen)

For a demo or a debug session, put the web app in one pane and the server terminal in the other. After U4 is merged, the terminal prints lines like:

```text
14:02:11 🧠 planner   │ asking for region and password (2 questions)
14:02:40 🔧 worker    │ ▶ s3 storage.create_bucket demo-photos
14:02:42 ☁️ gcloud    │ ✅ created demo-photos (1.8 s)
```

Those lines come from the same event bus as the Progress tab. Secrets are redacted. The chat still uses one plain-language voice; the terminal is for the developer watching the run.

<!-- screenshot: split screen, web app Progress tab beside terminal logs. Capture after Swarm 2 merge. -->

> Screenshot placeholder: split-screen demo. Add a real capture. No image is committed here.
