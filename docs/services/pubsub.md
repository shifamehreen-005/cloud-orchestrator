# Pub/Sub

Pub/Sub topics and subscriptions are global. These actions never ask for or pass a region.

API enabled by the worker (handlers never enable APIs): `pubsub.googleapis.com`.

All actions are `offline_tested` and `free`. Deletes are destructive and need approval from the worker.

| Action | Params | Cost | Maturity | Docs |
|---|---|---|---|---|
| `pubsub.create_topic` | `topic` | free | offline_tested | https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/create |
| `pubsub.create_subscription` | `subscription`, `topic` | free | offline_tested | https://cloud.google.com/sdk/gcloud/reference/pubsub/subscriptions/create |
| `pubsub.publish` | `topic`, `message` (optional if `attributes` is set), `attributes`, `ordering_key` | free | offline_tested | https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/publish |
| `pubsub.pull` | `subscription`, `limit` (1–1000, default 10), `auto_ack` (default true) | free | offline_tested | https://cloud.google.com/sdk/gcloud/reference/pubsub/subscriptions/pull |
| `pubsub.delete_topic` | `topic` | free | offline_tested | https://cloud.google.com/sdk/gcloud/reference/pubsub/topics/delete |
| `pubsub.delete_subscription` | `subscription` | free | offline_tested | https://cloud.google.com/sdk/gcloud/reference/pubsub/subscriptions/delete |

Names use `validate.check("pubsub_id", ...)`. Project IDs use `validate.check("project", ...)`. Every command includes `--project=<ctx.project>` and `--quiet`. Reads also pass `--format=json`.

Re-running create returns `exists_owned` after a describe in the same project. A missing topic on subscribe or publish returns a clear failure: create the topic first. Pulling a missing subscription fails the same way. Re-running delete after the resource is gone returns `deleted`.

`gcloud pubsub topics publish` only accepts `--message` as an argument (no stdin). Messages with CR, LF, or NUL are rejected. Pull decodes base64 `data` into `details.messages` and does not put bodies in `message`.

## Verify live

- Create a topic with no region, then create it again and confirm `exists_owned`.
- Create a subscription on a missing topic and confirm the error names the topic.
- Create a pull subscription, publish a short message, pull with `--format=json`, and confirm the decoded body.
- Confirm `gcloud pubsub topics describe` / `subscriptions describe` in the same project after a duplicate create.
- Delete the subscription, then the topic. Delete again and confirm the run still succeeds.
- Confirm no `--region` flag is sent.
- Confirm publish of a real newline is rejected before gcloud runs.
