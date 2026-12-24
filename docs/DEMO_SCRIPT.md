# Demo script (about 2 minutes)

Record this only after the live eval in your own project. Use numbers from your `evals/results` file, not from memory.

1. **Hook (10 s):** "Describe your app in plain English, and this builds the Google Cloud backend in your own project, safely."
2. **Dorm lost-and-found (45 s):** it asks for region, prefix and password; shows the plan and diagram; the guard passes; it builds; a gcloud list or the console shows the resources.
3. **Follow-up (15 s):** "Also add a subscription", and it gets created.
4. **Safety (30 s):** a name containing shell characters is rejected; a stranger's bucket name gets an honest error and a new-name suggestion; a VM request asks for approval.
5. **Bring your own cloud (10 s):** "Clone it, run setup.sh, point it at your project."
6. **How I tested it (10 s):** only numbers from your own `evals/results` file.

Before recording, set `ALLOWED_PROJECTS` to the demo project and `NAME_PREFIX=demo`. After recording, run `./scripts/cleanup.sh --prefix demo` and confirm the console is clean.
