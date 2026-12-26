# Deployment guide

Synapse runs on one Linux server with Docker. This guide has been checked with the production settings on a development machine, **not yet on a public server**.

## You need
- A server with Docker, Compose v2.24 or newer, and `bash`. The memory limits add up to 5.5 GB plus the database, so choose 8 GB.
- A domain that points to the server, with ports 80 and 443 open. Nothing else needs to be reachable.
- For organisations in Japan: a region in Japan, for example Tokyo or Osaka, if the data has to stay there. Synapse does not depend on a cloud provider.
- An encrypted disk. Synapse does not encrypt the database itself.

## First start
1. Copy the repository to `/srv/synapse` and create the settings:
   ```sh
   cp .env.example .env && chmod 600 .env
   openssl rand -hex 24     # once for each password and secret
   ```
2. Fill in `.env`:

   | Setting | Value |
   |---|---|
   | `POSTGRES_PASSWORD`, `SYNAPSE_OWNER_PASSWORD`, `SYNAPSE_APP_PASSWORD`, `SYNAPSE_WORKER_PASSWORD` | A different random value for each |
   | `SYNAPSE_REDACTION_SECRET` | Random. **Keep a copy, and never change it after the first import** |
   | `SYNAPSE_DOMAIN`, `SYNAPSE_ACME_EMAIL` | The domain, and an address for notices about certificates |
   | `GITHUB_TOKEN` | Optional. Fine-grained, read-only, public repositories |
   | `SYNAPSE_LLM_PROVIDER` | `none`, `plamo`, `sakura` or `ollama`. Read [privacy and data flow](privacy-and-data-flow.md) first |
   | `SYNAPSE_DEMO_PASSWORD` | Must be empty |

3. Start:
   ```sh
   bash infra/deploy.sh
   ```
   The script stops if a value is missing, too short or still the development value. Otherwise it builds, migrates and waits until every service is healthy. Caddy obtains the certificate.
4. Create the first organisation and administrator:
   ```sh
   admin="docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile tools run --rm admin"
   $admin create-org --name "Example K.K."          # prints the organisation's id
   $admin create-user --email admin@example.jp      # asks for a password
   $admin add-member --org <id> --email admin@example.jp --role admin
   ```
5. Schedule the daily backup, and copy `backups/` to another machine ([runbook](runbook.md#back-up)).

## Update
```sh
bash infra/deploy.sh
```
Put the new version in place first. The script backs up the running database before it migrates. Requests fail for some seconds while the containers are replaced.

**To go back,** check out the previous version and run the script again. If the update contained a migration, restore the backup that the script made.

## Vector search (optional)
Set `SYNAPSE_BACKEND_EXTRAS=embeddings` and `SYNAPSE_EMBEDDING_MODEL`, deploy, then run `make embed`. The image becomes larger, and the model is downloaded once. The [evaluation report](evaluation-report.md) shows what it improves.

## Check
| Check | Expected |
|---|---|
| `curl -I https://<domain>/ja/login` | `200`, with `strict-transport-security` |
| `curl -I http://<domain>/` | Redirect to HTTPS |
| `curl https://<domain>/healthz` | Not the API: health and metrics are internal |
| `docker compose ps` | Every service healthy |
| Log in, search, open a source | The passage is highlighted |

## Not included
More than one server, automatic failover, point-in-time recovery, single sign-on. See the [readiness review](production-readiness.md).
