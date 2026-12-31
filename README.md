# Cloud Orchestrator

Describe a backend in plain English. Cloud Orchestrator plans it, checks the plan, and can create it in **your** Google Cloud project.

It is a bring-your-own-cloud tool. On your own computer it uses your own login. On a website, each visitor brings their own Gemini key and Google Cloud.

## How it works

- You type a request, such as "I need a place for files and a mailbox for events."
- The **planner** turns it into ordered steps, or asks for missing details.
- The **guard** checks the plan. It only reads.
- The **worker** runs the steps only after you ask it to create.
- Paid or destructive steps need your approval.

## Run it locally (5-minute quickstart)

You need Python 3.11+. To build something you also need the [Google Cloud CLI](https://cloud.google.com/sdk/docs/install) and a project with billing on.

```bash
python start.py
```

It installs what is needed the first time, then opens the page. You can look around without a Google login. To connect your own project, see [Run it yourself](docs/run-it-yourself.md).

## Docs

- [How it works](docs/how-it-works.md)
- [Run it yourself](docs/run-it-yourself.md)
- [Build on it](docs/build-on-it.md)
- [Services](docs/services.md)
- [From hackathon to now](docs/from-hackathon-to-now.md)
- [Rules for coding agents](AGENTS.md)
- [Changelog](CHANGELOG.md)

## Limits

- One project at a time.
- On a website, some services are not available yet, such as BigQuery and Vertex AI. They work on your own computer.
- Tests are offline, with a fake Google Cloud CLI and a fake model.
- No action is marked `stable`. There is no saved live result.
- GKE, Vertex AI, Dataflow, Dataproc and Cloud Deploy are experimental and paid.
- Live pass rates: none saved yet. <!-- fill after live eval -->

## Hackathon version

Built for the Google Agent Development Kit (ADK) Hackathon. These links describe that version, not this code.

- [Demo video](https://www.youtube.com/watch?v=DC2GKJoG0vY)
- [Medium write-up](https://medium.com/@swapnita1205/from-cloud-confusion-to-just-ask-how-we-built-ai-agents-that-actually-understand-your-google-a8d0f2c88597)
- [Devpost page](https://devpost.com/software/cloud-orchestrator)

## Team

Shifa Mehreen, Swapnita Sahu, Sneha Vellelath and Nithin Skantha M. The first repo is MNS1007/cloud-orchestrator.
