# Cloud Orchestrator

Describe a backend in plain English. Cloud Orchestrator plans it, checks the plan, and can create it in **your** Google Cloud project after you say yes. It is a bring-your-own-cloud tool: on your computer it uses your own login, and on a website each visitor brings their own Gemini key and Google Cloud.

<img src="docs/images/sample-plan.png" width="600" alt="The Build page showing a sample plan of four pieces drawn as a graph, with the cost under it">

The picture shows the built-in sample. Its data is made up.

## Run it locally (5-minute quickstart)

You need Python 3.11 or newer.

Download this repo. Then, in its folder:

```bash
python start.py
```

The first start installs what is needed, which can take a few minutes. Then the page opens. You can try the sample with no login and no key.

To plan and build for real you also need:

- the [Google Cloud CLI](https://cloud.google.com/sdk/docs/install)
- a Google Cloud project with billing on
- access to Gemini, through Vertex AI or an API key

[Run it yourself](docs/run-it-yourself.md) shows how to connect them.

## What it can cost

- Small pieces such as a bucket or a topic are usually $0 for a small test, within Google's monthly free limits.
- Some pieces are paid. A Cloud SQL server starts at about $8 a month and a GKE cluster at $0.10 an hour (Google's prices, copied on 2026-12-30).
- Gemini use is billed to your project or your key.
- Remove what you built when you are done.

## Docs

- [How it works](docs/how-it-works.md): the path from your words to your cloud
- [Run it yourself](docs/run-it-yourself.md): setup, settings, clean-up, putting it online
- [Test results](docs/test-results.md): what was tested and what that proves
- [Problems we fixed](docs/problems-we-fixed.md): ten bugs and how we found them
- [Known limits](docs/known-limits.md): what does not work or was not tried
- [Build on it](docs/build-on-it.md): add a Google Cloud service
- [Services](docs/services.md): what can be built
- [From hackathon to now](docs/from-hackathon-to-now.md): what changed
- [Rules for coding agents](AGENTS.md)
- [Skill: build like this](.claude/skills/build-like-this/SKILL.md): how we worked with coding agents
- [Changelog](CHANGELOG.md)

## Limits

- English only.
- One project at a time.
- Five small, usually $0 pieces were built and removed in a real project, once. No action is marked `stable` yet.
- Live pass rates: none saved yet. <!-- fill after live eval -->

More in [Known limits](docs/known-limits.md).

## Team

Shifa Mehreen, Swapnita Sahu, Sneha Vellelath and Nithin Skantha M. The first repo is MNS1007/cloud-orchestrator.

The project began at the Google Agent Development Kit (ADK) Hackathon. These links show that version, not this code: [demo video](https://www.youtube.com/watch?v=DC2GKJoG0vY), [Medium write-up](https://medium.com/@swapnita1205/from-cloud-confusion-to-just-ask-how-we-built-ai-agents-that-actually-understand-your-google-a8d0f2c88597), [Devpost page](https://devpost.com/software/cloud-orchestrator).
