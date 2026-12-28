# Live test checklist

Do this in a project you own, after the overnight PRs are integrated. Offline tests are not a substitute.

## Before you start

- [ ] `git pull` and follow [SETUP.md](../SETUP.md)
- [ ] `gcloud auth login` and `gcloud auth application-default login`
- [ ] `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`
- [ ] Billing is on
- [ ] Fresh demo project if you can; budget alert set
- [ ] `.env` has no `GOOGLE_APPLICATION_CREDENTIALS` key file line
- [ ] `ALLOWED_PROJECTS` is the demo project
- [ ] `NAME_PREFIX=demo`
- [ ] `python -m pytest -q` passes
- [ ] On Windows, if a `.sh` file will not run, use `python scripts/setup_cloud.py` and `python scripts/cleanup.py`
- [ ] `adk web cloud_orchestrator/agents` starts and lists only the `orchestrator` app
- [ ] Use the `orchestrator` agent for the chat test

## Plan-only

- [ ] A plain-English request returns a plan and a diagram
- [ ] Missing region, prefix, or password produces a question, not a guess
- [ ] Pub/Sub topics do not force a region question
- [ ] Plan-only does not create resources
- [ ] A follow-up such as "also add a subscription" updates the plan

## Guard

- [ ] Guard is read-only: it does not enable APIs or create a budget
- [ ] A project outside `ALLOWED_PROJECTS` is blocked
- [ ] Paid steps are listed before create

## Create, free services

- [ ] Create only after you approve
- [ ] Storage, Pub/Sub, Firestore, IAM, Secret Manager, Monitoring, BigQuery, Logging, VPC, Cloud Run, Artifact Registry as needed for the demo
- [ ] Claimed resources exist in `gcloud` or the console
- [ ] Secret values do not appear in the chat, logs, or results
- [ ] Re-running the same plan does not duplicate resources

## Safety

- [ ] A name with shell characters is rejected
- [ ] A bucket name owned by another project fails honestly and suggests a new name
- [ ] A VM or other paid step asks for approval and does not start until you approve

## Paid services (optional)

- [ ] Only with an explicit paid flag, and delete right after
- [ ] VM default size stays the smallest documented size
- [ ] Cloud SQL password is not on the process command line

## Eval harness

- [ ] `python evals/run_live.py --project YOUR_PROJECT --prefix eval-1224 --runs 1` for free services
- [ ] Results land in `evals/results/`
- [ ] Promote an action to `stable` only if that results file shows it passed live
- [ ] README live figures stay `<!-- fill after live eval -->` until those files exist

## Cleanup

- [ ] `./scripts/cleanup.sh --prefix demo`
- [ ] `./scripts/cleanup.sh --prefix eval-1224`
- [ ] Console shows no leftover demo VMs, SQL instances, buckets, or clusters
