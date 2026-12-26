# Production readiness review

A review against [Mercari's public checklist](https://github.com/mercari/production-readiness-checklist) (pre-production, read on 24 December 2026). It was a self-review. Items about Google Cloud, Spanner and Datadog products are judged by their purpose, because Synapse runs on one server without them.

**Met** = done, with evidence. **Gap** = should be done before a company depends on it. **N/A** = does not apply.

## Maintainability
| Item | State | Evidence or reason |
|---|---|---|
| Unit tests in CI | Met | `.github/workflows/ci.yml` |
| Test coverage over 80% | Gap | Not measured |
| Configuration by environment variables | Met | `config.py`, `.env.example` |
| `.dockerignore`, no `latest` tag | Met | Images are pinned to versions |
| Automatic dependency updates | Met | `.github/dependabot.yml`; every update runs through CI |
| Automated build and deploy | Met | `infra/deploy.sh` |
| Deploy from CI | Gap | Started by hand on the server |
| Gradual deploy, automated rollback | Gap | One server. Going back is a manual step in the deployment guide |

## Observability
| Item | State | Evidence or reason |
|---|---|---|
| Tracing | Met | OpenTelemetry from the API into the worker |
| Dashboard | Met | `infra/observability/grafana/` |
| Actionable alerts with playbooks | Met | `alerts.yml`; each alert names a section of the runbook |
| Alerts reach a person, on-call rotation | Gap | No receiver is configured, and there is no team |
| JSON logs to standard output | Met | `test_logging.py`, for the API and the worker |
| Request ID in logs | Gap | Traces have an ID, log lines do not |
| Error tracking, profiling | Gap | `request_failed` and `task_failed` events only |

## Reliability
| Item | State | Evidence or reason |
|---|---|---|
| Scaling out | Gap | API and worker keep no state and could run several times. This is not tested |
| CPU and memory limits | Partly | Memory limits for API, worker and web. None for CPU |
| Capacity planning | Partly | [Performance report](performance-report.md), on a development machine |
| Deploy without downtime | Gap | Some seconds of errors |
| Graceful shutdown | Met | An interrupted task is delivered again. An interrupted import continues without duplicates (`test_import.py`) |
| Graceful degradation | Met | Search works without a model provider |
| Liveness and readiness | Met | `/healthz`, `/readyz`, `test_health.py` |
| Timeouts and careful retries | Met | Bounded retries with growing pauses, a circuit breaker (`test_breaker.py`, `test_llm_policy.py`) |

## Security
| Item | State | Evidence or reason |
|---|---|---|
| Security review by a security team | Gap | Own [threat model](threat-model.md) and tests only. No outside review |
| Containers without root | Met | Dockerfiles; read-only file systems, no capabilities |
| Secrets | Partly | In `.env` on the server, given only to the containers that need them. No secret manager |
| No sensitive data in logs | Met | `test_marker_never_reaches_logs_traces_or_metrics`, `test_logging.py` |

## Data
| Item | State | Evidence or reason |
|---|---|---|
| Least privilege for the application | Met | [ADR-0003](adr/0003-row-level-security.md), `test_isolation.py` |
| Operator access is limited and audited | Gap | An operator with server access can read everything |
| Backups | Partly | The script and schedule are ready. Copying them elsewhere is up to the operator |
| Tested recovery | Met | `infra/restore-check.sh`; duration in the [performance report](performance-report.md) |
| Point-in-time recovery, failover, replicas | Gap | One database. Up to a day of work can be lost |

## Documentation
| Item | State | Evidence or reason |
|---|---|---|
| Design documents, description, source | Met | `docs/`, `README.md`, `README.ja.md` |
| Service level objectives on a dashboard | Gap | Targets are in the [requirements](product-requirements.md). The dashboard shows the measurements without the targets |

## Conclusion
Synapse is ready for a pilot with public or uncritical data. Before a company relies on it, close at least these gaps: an outside security review, alerts that reach a person, backups on another machine, and single sign-on.
