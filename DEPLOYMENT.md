# Hosting

Cloud Orchestrator is a bring-your-own-cloud tool. The supported path is to run it on your machine, signed in as yourself.

1. Follow [SETUP.md](SETUP.md).
2. Start the local UI with `adk web cloud_orchestrator/agents`.
3. Create resources only in a project you control.

Optional hosting in **your** Google Cloud project, behind Identity-Aware Proxy, is described in [docs/deploy_own_cloud_run.md](docs/deploy_own_cloud_run.md).

This project is not a public website that strangers can use with someone else's cloud login. Do not deploy it with `--allow-unauthenticated`, and do not put a service-account key file in the repo.

Older notes about Vercel, App Engine, or a public Cloud Run URL are not the current setup.
