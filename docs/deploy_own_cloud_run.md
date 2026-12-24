# Host Cloud Orchestrator in your own project (optional)

This is optional. The normal path is local: [SETUP.md](../SETUP.md). Do not publish a URL that lets strangers use your cloud.

If you host it, host it in **your** project and put Identity-Aware Proxy (IAP) in front so only people you allow can open it.

Official IAP on Cloud Run:

https://cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run

## Before you begin

- Finish local setup first
- Billing on
- You can deploy Cloud Run services and change IAP policy
- The Cloud Run revision should use the runtime service account, not a downloaded key file

Enable APIs only after you decide to deploy:

```bash
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com iap.googleapis.com --project=YOUR_PROJECT_ID
```

## Build and deploy with IAP

Use a region you choose, for example `us-central1`. Keep the service private and turn IAP on:

```bash
gcloud builds submit --tag LOCATION-docker.pkg.dev/YOUR_PROJECT_ID/REPO/cloud-orchestrator --project=YOUR_PROJECT_ID

gcloud run deploy cloud-orchestrator \
  --image=LOCATION-docker.pkg.dev/YOUR_PROJECT_ID/REPO/cloud-orchestrator \
  --region=REGION \
  --project=YOUR_PROJECT_ID \
  --no-allow-unauthenticated \
  --iap \
  --quiet
```

`--image` can also be another container path you built. Confirm the Artifact Registry repository exists before you push.

Grant the IAP service agent permission to invoke the service. Replace `PROJECT_NUMBER` with the numeric project number:

```bash
gcloud run services add-iam-policy-binding cloud-orchestrator \
  --region=REGION \
  --project=YOUR_PROJECT_ID \
  --member=serviceAccount:service-PROJECT_NUMBER@gcp-sa-iap.iam.gserviceaccount.com \
  --role=roles/run.invoker \
  --quiet
```

Allow your user:

```bash
gcloud iap web add-iam-policy-binding \
  --member=user:YOU@example.com \
  --role=roles/iap.httpsResourceAccessor \
  --region=REGION \
  --resource-type=cloud-run \
  --service=cloud-orchestrator \
  --project=YOUR_PROJECT_ID \
  --quiet
```

Check:

```bash
gcloud run services describe cloud-orchestrator --region=REGION --project=YOUR_PROJECT_ID --format=json --quiet
```

The describe output should show IAP enabled.

If this is the first IAP service in a project with no organization, the console may need to finish OAuth client setup. Follow the official page above.

## Runtime identity

On Cloud Run, Application Default Credentials come from the revision's service account. Grant that account only the roles the orchestrator needs on this project. Do not copy a JSON key into the image.

Set the same env vars as `.env.example`, without key-file variables:

- `GOOGLE_CLOUD_PROJECT`
- `GOOGLE_CLOUD_LOCATION`
- `GOOGLE_GENAI_USE_VERTEXAI`
- `MODEL`
- `ALLOWED_PROJECTS`
- `NAME_PREFIX`
- `DRY_RUN`

## What this guide does not do

- It does not deploy `--allow-unauthenticated`
- It does not put IAP on a load balancer and on Cloud Run at the same time
- It does not make a public demo for other people's projects
