# Run it yourself

## What you need

- Python 3.11 or newer
- [Google Cloud CLI](https://cloud.google.com/sdk/docs/install) (`gcloud` and `bq`)
- A project you control, with billing on. Set a budget alert.

## Start it

Run this from the repo root (`cloud-orchestrator`):

```bash
python start.py
```

The first time it makes a `.venv` folder and installs what is needed, which can take a few minutes. Then it opens http://127.0.0.1:8080, or the next free port. You can look around with the sample without a Google login.

| Option | Meaning |
| --- | --- |
| `--port 9000` | Try this port first |
| `--no-browser` | Don't open the page |
| `--verbose` | Show the logs. Secrets stay hidden. |

Ctrl+C stops it, and shows what is still in your Google Cloud.

## Connect your Google Cloud

```bash
gcloud auth login
gcloud auth application-default login
```

Then run the setup script inside the `.venv` that `start.py` made:

```bash
source .venv/bin/activate
./scripts/setup.sh --project YOUR_PROJECT_ID --name-prefix demo
```

On Windows, use `.venv\Scripts\activate`, and `python scripts/setup_cloud.py` instead of `./scripts/setup.sh`.

The script checks your tools, login and billing, runs `gcloud config set project` and `gcloud auth application-default set-quota-project`, asks before enabling APIs, and writes `.env`. It does not create a service-account key and does not use `creds/worker.json`.

## `.env` settings

You can also copy `.env.example` to `.env` and edit it. Never commit it.

| Setting | Meaning |
| --- | --- |
| `GOOGLE_CLOUD_PROJECT` | Your project id |
| `GOOGLE_CLOUD_LOCATION` | Model location, default `global` |
| `GOOGLE_GENAI_USE_VERTEXAI` | `true` for Vertex AI, `false` for an API key |
| `GOOGLE_API_KEY` | Only with an API key. `gcloud` login is still needed. |
| `MODEL` | Default `gemini-3.5-flash-lite` |
| `GEMINI_THINKING` | How long Gemini thinks: `minimal`, `low`, `medium`, `high` or `default`. Empty picks the least that suits the model |
| `ALLOWED_PROJECTS` | Comma-separated projects it may touch. Empty means no limit. |
| `NAME_PREFIX` | Prefix on resource names, such as `demo` |
| `DRY_RUN` | `true` creates nothing |

## The web page

The pages are About, Build, Tech, Tests and Sources.

Build has five steps:

1. **Connect:** on your own computer the page uses your own login. It checks Google Cloud and Gemini, the same as the terminal does. When one is missing, it shows the one command to run and a **Check again** button. Boxes for a Gemini key and a Google Cloud code are only there with `PUBLIC=1`.
2. **Describe:** say what you want.
3. **Check:** see the plan, its drawing and its cost. Paid, delete and access steps need their own tick. When something stops the plan, such as billing that is off, fix it and press **Check again**. The plan stays the same.
4. **Build:** watch each piece.
5. **Your cloud:** see what is there, and use **Remove everything**.

If you reload the page during a build, it opens Your cloud and says which pieces may exist. The list changes when the page hears how the build ended.

"Try a sample instead" walks through the same steps with made-up data.

The terminal shows one short line for each step. With `--verbose` it shows each agent's logs too, and `LOG_STYLE` is `pretty`, `plain` or `json`.

## Start `adk web`

Do this inside the `.venv` too.

```bash
adk web cloud_orchestrator/agents
```

It opens at http://127.0.0.1:8000. Chat with `orchestrator`. To try it without Gemini, set `FAKE_LLM=1` in your shell, not in `.env`.

## Try it

Ask in plain English:

1. "Dorm lost-and-found: photos, item records, notifications, and a status page."
2. Answer the questions. Type a password only in the box on the local page's plan, never in the chat. `adk web` has no box, so it skips that piece.
3. Read the plan, then reply `yes` to create.
4. "Also add a subscription."
5. Try a name with shell characters. It should be rejected.

Quote pass rates only from your own `evals/results` files.

## Clean up

```bash
python scripts/cleanup.py
```

This lists what the tool made, asks for a yes, removes each piece and checks that it is gone. The list is in `.ledger/pieces.json` on your computer. It holds names and marks, never passwords. A piece goes on it before Google is asked to make it, so a crash can't hide it. The page's **Remove everything** button does the same for one session. `--list-only` only lists.

The tool puts a random mark on what it makes (you will see a label called `cloud-orchestrator-id`), or remembers the id Google gave it. It removes a piece only when that still matches, so a new one with the same name is safe. Don't remove the label.

Some pieces say "Check this one yourself": a network connector, a database server whose creation was cut off, or a database on a server you already had. The tool can't prove or remove those, so delete them in Google Cloud. The ones in red can cost money until you do.

```bash
python scripts/cleanup.py --prefix demo
```

This goes by name only, so it may include things the tool did not make. It shows the full list and asks you to type the prefix again. It says when you are signed out or when it couldn't list something, and it looks again before it says "deleted". Then check the console: paid resources bill until deleted.

## Common errors

| Problem | Fix |
| --- | --- |
| `gcloud` not found | Install the CLI, open a new terminal |
| No active account | `gcloud auth login` |
| Default credentials missing | `gcloud auth application-default login` |
| "Gemini isn't connected on this computer" | Do the steps in [Connect your Google Cloud](#connect-your-google-cloud), then press **Check again** |
| Quota or API not enabled | `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`, then enable the API |
| "Billing is off for this project" | Turn it on in the console. If your free trial ended, upgrade to a paid account in the [console](https://console.cloud.google.com/billing) |
| Model not found (404) | Use the default `MODEL` with location `global` |
| Project is blocked | Check `ALLOWED_PROJECTS` in `.env`, restart |
| `.sh` will not run on Windows | Run the matching `.py` script |

## Put it online

`Dockerfile` makes an image without any login or key in it. `render.yaml` puts it on [Render](https://render.com/docs/blueprint-spec), on the free plan. Render asks for `PUBLIC_HOST`: the name of your site, such as `my-site.onrender.com`. With `PUBLIC=1` nothing about a visitor is saved. Never put your own key or Google login on the server.

Visitors bring their own, on the page's Connect step:

- A Gemini key.
- A Google Cloud code from Cloud Shell, which runs out after about an hour, and the project to build in. Only that project can be used.

After a reload you paste both again. The chat waits 5 minutes for that same tab, so **Remove everything** comes back. After that, or when the tab was closed, delete the pieces in Google Cloud.

Both go with each request, are used for that request only, and are never saved on the server. Without them nothing is planned or built. BigQuery, Vertex AI, Dataflow, Dataproc, Cloud Deploy, log exports and file uploads don't work online yet. The page says so before the yes.
