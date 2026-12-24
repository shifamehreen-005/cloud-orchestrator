# Cloud SQL (`cloud_sql`)

All actions are `cost=paid` and `maturity=offline_tested`. None are `stable` until a live eval passes. Passwords are `SecretStr` values and are never placed on the `gcloud` command line.

| Action | Params | Cost | Maturity | Docs |
|---|---|---|---|---|
| `cloud_sql.create_instance` | `instance`, `root_password` (`SecretStr`), `database_version` (default `POSTGRES_16`) | paid | offline_tested | [instances create](https://cloud.google.com/sdk/gcloud/reference/sql/instances/create), [users.update](https://cloud.google.com/sql/docs/postgres/admin-api/rest/v1/users/update) |
| `cloud_sql.create_database` | `instance`, `database` | paid | offline_tested | [databases create](https://cloud.google.com/sdk/gcloud/reference/sql/databases/create) |
| `cloud_sql.create_user` | `instance`, `username`, `password` (`SecretStr`), `host` (default `%`) | paid | offline_tested | [users list](https://cloud.google.com/sdk/gcloud/reference/sql/users/list), [users.insert](https://cloud.google.com/sql/docs/postgres/admin-api/rest/v1/users/insert) |
| `cloud_sql.set_authorized_network` | `instance`, `network` (IPv4 or CIDR) | paid | offline_tested | [instances patch](https://cloud.google.com/sdk/gcloud/reference/sql/instances/patch), [authorize networks](https://cloud.google.com/sql/docs/postgres/authorize-networks) |
| `cloud_sql.import_sql` | `instance`, `uri` (`gs://bucket/object`), optional `database` | paid | offline_tested | [import sql](https://cloud.google.com/sdk/gcloud/reference/sql/import/sql) |
| `cloud_sql.delete_instance` | `instance` | paid, destructive | offline_tested | [instances delete](https://cloud.google.com/sdk/gcloud/reference/sql/instances/delete) |

Defaults for create: Enterprise `db-f1-micro`, 10 GB HDD, zonal, no public IP, deletion protection on, region from `ctx.region`. Re-running create returns `exists_owned` and does not reset the password.

## What to verify live

Paid. Run only with `--include-paid`, then delete the instance immediately.

1. Create the smallest instance with a dummy password. Confirm `ps` / shell history / action results never show the password.
2. Confirm the default user (`postgres` / `root` / `sqlserver`) can authenticate with that password.
3. Re-run create and confirm `exists_owned` without a password change.
4. Create a database and a user; re-run both and confirm `exists_owned`.
5. Authorize one `/32` address. Confirm `0.0.0.0/0` is rejected. Confirm existing authorized networks are kept.
6. Import a tiny `.sql` dump from a bucket in the same project. The Cloud SQL service account needs object read access.
7. Delete the instance. Confirm deletion protection is cleared first and the instance is gone.
8. Confirm a bad name (`Bad_Name`, `--instance`) is rejected before any `gcloud` call.
