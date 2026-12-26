# Runbook

For the person operating Synapse. Commands run in the repository on the server. In production, add `-f docker-compose.yml -f docker-compose.prod.yml` to `docker compose`.

First look: `docker compose ps`, `docker compose logs --since 15m api worker`, and <http://127.0.0.1:8000/readyz> from inside the server. Logs are JSON, one event per line, and never contain document text or the text of an exception. `error` names the exception type and `where` gives the file and line.

## Service down
**Symptom:** the site shows "現在、サービスに接続できません" or does not load. **Metric:** `up{job=~"synapse-.*"} == 0`.

| Cause | How to tell | Recovery |
|---|---|---|
| PostgreSQL restarted | `/readyz` says `"db":"down"` | Nothing to do: connections are checked before use and reopen. Running imports continue within 5 minutes |
| Redis restarted | `/readyz` says `"redis":"down"`, API answers 503 | Everyone logs in again: sessions live in memory only. Import jobs whose message was lost are sent again after 5 minutes, extractions within the hour |
| Out of memory | `docker inspect` shows `OOMKilled` | Raise `SYNAPSE_API_MEMORY` or `SYNAPSE_WORKER_MEMORY`, or switch vector search off |
| Disk full | PostgreSQL logs `No space left on device` | Free space, then `docker compose up -d --wait`. Never delete files in the database volume |

## API errors
**Symptom:** alert `ApiErrors`, more than 2% of requests fail. **Metric:** `synapse_http_request_seconds_count{status=~"5.."}` by `route`.
1. Look for these events in the API log:

   | Event | Meaning |
   |---|---|
   | `dependency_unavailable` | PostgreSQL or Redis did not answer; see "Service down" |
   | `request_failed` | A bug. `route`, `error` and `where` say where |
   | `task_not_queued` | Redis refused a task. The request is stored, and the scheduled jobs send it again |
2. If it started with an update, go back to the previous image and restore the backup made by `infra/deploy.sh` if a migration ran.

## Model provider failing
**Symptom:** people get passages instead of written answers; extraction stops. **Metric:** `synapse_llm_request_seconds_count{outcome!="ok"}`.

| Code | Cause | Recovery |
|---|---|---|
| `timeout`, `connection_failed`, `http_503` and other `http_5xx`, `circuit_open` | The provider is slow or down | None needed. After 5 failures Synapse stops calling for a minute and then tries once. Extractions are repeated within the hour |
| `rate_limited` | The plan's limit is reached | Wait, or change the plan |
| `invalid_output`, `output_truncated`, `unexpected_response` | The model does not keep to the format | Retry on the dashboard. If it stays, use another model |
| `input_too_long` | The document is longer than the model accepts | Split the document, or use a model with a longer context |
| `training_not_allowed` | The organisation forbids providers that train | Correct as it is. Choose another provider or plan |
| `http_401`, `http_403` | The key is wrong or expired | Set the key in `.env`, then `docker compose up -d api worker` |

Search works without any provider.

## Import failed
**Symptom:** the dashboard lists it under 対応が必要な処理. **Metric:** `synapse_jobs_total{state="failed"}`. **Worker log:** `job_failed`, `document_import_failed`, `task_failed`.

| Code | Cause | Recovery |
|---|---|---|
| Another name ending in `Error` | The type of the exception that stopped the import | Find the same `job_id` in the worker log, then retry |
| `attempts_exhausted` | The worker died three times during this import | Look for the reason in the worker log (often memory), then retry on the dashboard. A retry never creates duplicates |
| `UnknownRepositoryError` | The repository is not in `data/corpus.yaml` | Check its licence, add it, rebuild |
| State `partial` | GitHub refused single files (`github_resource_unavailable` in the log) | Usually permissions of the token. The rest was imported |
| `github_rate_limited` in the log | More than 60 requests an hour without a token. The import waits and goes on | Set `GITHUB_TOKEN` |

## Back up
`make backup` writes a dump and `deletions.csv` to `backups/` and removes dumps older than 30 days. Run it daily and copy the folder to another machine:

```cron
0 17 * * *  cd /srv/synapse && bash infra/backup.sh >> /var/log/synapse-backup.log 2>&1   # 02:00 JST
```

`make restore-check` loads the newest dump into a scratch database and compares rows and access rules. Run it every month. A backup that was never restored is a hope, not a backup.

## Restore a backup
```sh
CONFIRM=replace bash infra/restore.sh backups/synapse-<time>.dump
```
The script stops the API and worker, saves the newest list of deletions, loads the dump, **deletes again everything that was deleted after the backup**, and starts the services. It keeps the previous database under another name. If it reports an organisation that was deleted after the backup, run the command it prints.

Decisions made in the interface since the backup are lost. Documents come back with the next import.

## Other tasks
| Task | Command |
|---|---|
| Lock a person out | `DELETE FROM memberships …` as owner; it works from their next request |
| Rebuild the search index | `make reindex`, then `make embed` |
| Change the embedding model | Set `SYNAPSE_EMBEDDING_MODEL`, `make up`, `make embed`. Search uses the new vectors as they appear |
| Rotate a database password | `ALTER ROLE … PASSWORD …`, change `.env`, `docker compose up -d` |
| `SYNAPSE_REDACTION_SECRET` | Never change it: handles would get new pseudonyms and every document would count as edited |
