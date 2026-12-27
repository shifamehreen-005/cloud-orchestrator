# Demo script (about 2 minutes)

Record this only after the live eval in your own project. Use numbers from your `evals/results` file, not from memory. Live figures in the README stay `<!-- fill after live eval -->` until that file exists.

Use a split screen: the web app on one side, the developer terminal on the other.

## Setup before recording

1. Follow [SETUP.md](../SETUP.md). Set `ALLOWED_PROJECTS` to the demo project and `NAME_PREFIX=demo`.
2. Start the web app from the repo root:

```bash
python -m orchestrator_core.server
```

3. Open [http://127.0.0.1:8080](http://127.0.0.1:8080). Leave the server terminal visible so the emoji-tagged logs show beside the page.
4. Optional: `LOG_STYLE=plain` if the recording setup drops emojis.

Until U2 and U4 are merged, `adk web cloud_orchestrator/agents` is the fallback chat, and the terminal will not yet print the Swarm 2 log lines.

<!-- screenshot: split screen ready to record — empty web app on the left or top, idle terminal on the other side. Capture a real frame. Do not invent an image. -->

> Screenshot placeholder: split-screen start. Add a real capture after the live demo.

## Script

1. **Hook (10 s):** "Describe your app in plain English, and this builds the Google Cloud backend in your own project, safely." Show the empty state: chat on the left, Progress / Diagram / Results / Cleanup on the right.

2. **Dorm lost-and-found (45 s):** Type or click: "Dorm lost-and-found: photos, item records, notifications, and a status page."
   - The assistant asks for region, prefix, and password (at most three questions). Answer in one reply. Use a dummy password on camera, never a real one.
   - Show the Plan card, then the **Progress** tab as Planning and Checking complete.
   - Switch to **Diagram**. Point at pending (grey) nodes, then running (blue), then created (green). Amber means a step still needs approval.
   - After you say yes, show Building (n/total) on Progress, then **Results**: one card per resource, console link, cost badge, status.
   - Glance at the terminal: planner, guard, worker, and gcloud lines for the same steps. Secrets stay redacted.
   - Open one console link or a `gcloud` list so the resources are visible in the project.

3. **Follow-up (15 s):** "Also add a subscription", and it gets created. Results and the diagram pick up the new step. The terminal prints the new worker line.

4. **Safety (30 s):** a name containing shell characters is rejected; a stranger's bucket name gets an honest error and a new-name suggestion; a VM request asks for approval.

5. **Bring your own cloud (10 s):** "Clone it, run setup.sh, point it at your project." Mention `python -m orchestrator_core.server` as the local web app.

6. **How I tested it (10 s):** only numbers from your own `evals/results` file. Do not invent a pass rate.

## After recording

Run `./scripts/cleanup.sh --prefix demo` (or `python scripts/cleanup.py --prefix demo`) and confirm the console is clean. Delete any paid leftover immediately.

Do not show GKE, Vertex AI, Dataflow, Dataproc, or Cloud Deploy in the default two-minute demo. Those Swarm 2 services are experimental and paid.
