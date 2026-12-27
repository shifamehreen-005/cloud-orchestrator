# Set up Cloud Orchestrator on your machine

This guide signs **you** into **your** Google Cloud project. It does not create a service-account key, and it does not use `creds/worker.json`.

Architecture is in [docs/architecture.md](docs/architecture.md). The short start path is in [README.md](README.md). Optional hosting is in [docs/deploy_own_cloud_run.md](docs/deploy_own_cloud_run.md).

## What you need

- Python 3.11 or newer
- The [Google Cloud CLI](https://cloud.google.com/sdk/docs/install) (`gcloud` and `bq`)
- A Google Cloud project you own or administer
- Billing turned on for that project
- Permission to enable APIs

Work from the git repo root, the folder named `cloud-orchestrator`. The inner folder `cloud_orchestrator` is the Python package. Do not start the app from inside it.

## 1. Install the Google Cloud CLI

Follow the official installer for your OS:

https://cloud.google.com/sdk/docs/install

Then confirm:

```bash
gcloud --version
bq version
```

## 2. Sign in

`gcloud auth login` is for the terminal. `gcloud auth application-default login` writes Application Default Credentials, which the Python libraries use. Do both.

```bash
gcloud auth login
gcloud auth application-default login
```

## 3. Set the project and the quota project

Replace `YOUR_PROJECT_ID` with your project id.

```bash
gcloud config set project YOUR_PROJECT_ID
gcloud auth application-default set-quota-project YOUR_PROJECT_ID
```

The quota project is the project charged for API quota when the client libraries run.

## 4. Turn on billing

Many APIs, including Vertex AI, need billing on the project. Check:

```bash
gcloud billing projects describe YOUR_PROJECT_ID
```

You want `billingEnabled: true`. If billing is off, link a billing account in the console or with `gcloud billing projects link`. See [Enable billing](https://cloud.google.com/billing/docs/how-to/modify-project).

A small budget alert is a good idea before the first live create.

## 5. Gemini: Vertex AI or an API key

The Agent Development Kit can call Gemini through Vertex AI or through a Gemini API key. Current ADK notes:

- [Gemini models for ADK](https://adk.dev/agents/models/google-gemini/)
- [Connect ADK to Google Cloud](https://adk.dev/get-started/google-cloud/)

### Vertex AI with your user login (recommended)

Enable the Vertex AI API on your project, then keep these values in `.env`:

```text
GOOGLE_GENAI_USE_VERTEXAI=true
GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID
GOOGLE_CLOUD_LOCATION=global
MODEL=gemini-3.5-flash-lite
```

`GOOGLE_CLOUD_LOCATION=global` is what this repo last documented for the current model. Confirm that location for the `MODEL` you set before a live run. Newer ADK docs also accept `GOOGLE_GENAI_USE_ENTERPRISE` as the same switch; this repo's example still uses `GOOGLE_GENAI_USE_VERTEXAI`.

Your Google user needs permission to call Vertex AI on that project, for example the Vertex AI User role.

### API key

For the Gemini Developer API, ADK documents:

```text
GOOGLE_GENAI_USE_VERTEXAI=false
GOOGLE_API_KEY=your-key
```

Vertex AI Express Mode uses an API key with Vertex enabled. Follow the current ADK page for the exact variable names on your ADK version. Do not commit the key.

Creating backends still needs `gcloud` login. An API key only covers the model call.

## 6. Run setup.sh

From the repo root on macOS or Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
./scripts/setup.sh --project YOUR_PROJECT_ID
```

On Windows:

```bash
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
python scripts/setup_cloud.py --project YOUR_PROJECT_ID
```

The script:

1. Checks Python, `gcloud`, and `bq`
2. Checks `gcloud auth login` and Application Default Credentials
3. Sets the project and the ADC quota project
4. Checks that the project exists and billing is on
5. Writes `.env` with `ALLOWED_PROJECTS` set to that project
6. Asks before enabling the Vertex and project APIs

It never writes a key file. If `.env` already exists, it asks before replacing it.

You can also copy the example and edit it yourself:

```bash
cp .env.example .env
```

Required keys are listed in `.env.example`: `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, `GOOGLE_GENAI_USE_VERTEXAI`, `MODEL`, `ALLOWED_PROJECTS`, `NAME_PREFIX`, `DRY_RUN`.

## 7. Start the app

Stay in the repo root:

```bash
adk web cloud_orchestrator/agents
```

Plan first. Create resources only when you mean to. Paid or destructive steps need approval.

## 8. Clean up

```bash
./scripts/cleanup.sh --prefix demo
```

On Windows:

```bash
python scripts/cleanup.py --prefix demo
```

The script lists every matching resource it can see, asks once, then deletes. Confirm in the console that nothing you still need was named with that prefix.

## When something fails

| What you see | What to check |
| --- | --- |
| `gcloud` is not found | Install the Google Cloud CLI and open a new shell. |
| Windows says a `.sh` file is not executable | Run `python scripts/setup_cloud.py` or `python scripts/cleanup.py` instead. |
| `python -m pytest -q` fails on `setup.sh` execute bit | Pull the latest `swarm/integrate` commit. That check is skipped on Windows. |
| No active account | `gcloud auth login` |
| Application Default Credentials missing | `gcloud auth application-default login` |
| Quota or "API not enabled" | `gcloud auth application-default set-quota-project YOUR_PROJECT_ID` and enable the API after you agree. |
| Billing errors | `gcloud billing projects describe YOUR_PROJECT_ID` |
| Plans name another project | `GOOGLE_CLOUD_PROJECT` and `ALLOWED_PROJECTS` in the repo-root `.env`, then restart the app. |
