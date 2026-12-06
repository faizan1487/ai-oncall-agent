# ai-oncall-agent

A local demo of an AI on-call helper. When an alert fires, an agent collects the
evidence an engineer would look at first (error metrics, recent error logs, recent
deploys), asks an LLM to explain it, and posts a short incident summary to Slack
with an "Approve rollback" link.

**Why:** the first 10 minutes of most incidents go to the same steps: open the
dashboard, find the errors in the logs, check what was deployed. This project does
those steps automatically, so the person on call starts from a summary instead of
from nothing.

![Slack incident summary from the agent](docs/slack-alert.png)


The agent is **read-only**. It never restarts, rolls back or changes anything. A
human decides.

Everything runs locally in Docker Compose. The only cost is LLM calls, and with
`MOCK_LLM=true` (the default) there are none.

The demo runs in rule-based mode (`MOCK_LLM=true`); the real Claude path is built and covered by tests (`agent/tests/test_graph.py`).

## Architecture

```mermaid
flowchart LR
    LG[loadgen] -->|GET /items| API[demo-api<br/>FastAPI]
    API -->|/metrics| P[Prometheus]
    API -->|JSON logs| PT[Promtail] --> L[Loki]
    P -->|error rate > 5% for 1m| AM[Alertmanager]
    AM -->|webhook| N1[n8n workflow 1]
    N1 -->|POST /investigate| AG[agent<br/>FastAPI + LangGraph]
    AG -->|read| P
    AG -->|read| L
    AG -->|read| D[(data/deploys.jsonl)]
    AG -->|summary JSON| N1
    N1 -->|incoming webhook| S[Slack]
    S -->|Approve rollback link| N2[n8n workflow 2<br/>logs approval only]
```

The agent graph (LangGraph):

```mermaid
flowchart LR
    START --> FM[fetch_metrics] & FL[fetch_logs] & FD[fetch_deploys]
    FM & FL & FD --> AN[analyze] --> FS[format_summary] --> END
```

The three fetch nodes run in parallel. If one fails, the agent records the error,
carries on, and says in the summary which data was missing. If the LLM call fails,
it falls back to the rule-based summary.

<img width="1625" height="1230" alt="AI OnCall Helper Architecture" src="https://github.com/user-attachments/assets/33141b6c-511b-41e2-875c-12aec1437048" />

## Parts

| Folder | What it is |
|---|---|
| `demo-api/` | FastAPI app. `GET /items`, `POST /break` (30% of requests then fail with a database timeout), `POST /fix`, `GET /info`, `/metrics`. JSON logs with stack traces. |
| `loadgen/` | Calls `/items` 4 times a second. |
| `monitoring/` | Prometheus (scrape + alert rule), Alertmanager (sends to n8n), Loki + Promtail (container logs). |
| `scripts/deploy.sh` | Restarts demo-api with a new version and appends `{version, time}` to `data/deploys.jsonl`. |
| `agent/` | FastAPI + LangGraph. `POST /investigate` takes the Alertmanager payload and returns the summary as JSON. |
| `n8n/workflows/` | Exported n8n workflows. |

## Setup

Needs Docker and `make`. `make test` also needs [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env     # optional: add SLACK_WEBHOOK_URL and, for the real LLM, ANTHROPIC_API_KEY + MOCK_LLM=false
make up
```

`make up` builds and starts everything, then imports and publishes the two n8n
workflows. URLs:

- demo-api: http://localhost:8000/info
- Prometheus: http://localhost:9090 (alerts tab)
- Alertmanager: http://localhost:9093
- agent: http://localhost:8080/docs
- n8n: http://localhost:5678 (first visit asks you to create a local owner account)

Without `SLACK_WEBHOOK_URL`, n8n prints the message it would have sent to its logs
(`docker compose logs n8n`).

### Importing the n8n workflows by hand

`make up` does this for you (`scripts/n8n-import.sh`). To do it in the UI instead:

1. Open http://localhost:5678 and create the owner account.
2. **Overview → Create → Import from file**, pick `n8n/workflows/alert-to-slack.json`, save.
3. Click **Publish** (top right) so the production webhook `/webhook/alertmanager` is live.
4. Repeat for `n8n/workflows/approve-rollback.json` (webhook `/webhook/approve-rollback`).

The Slack URL is read from the `SLACK_WEBHOOK_URL` environment variable of the n8n
container, so no Slack credential is stored in n8n.

## 3-minute demo

```bash
make up                 # start everything (first run builds images)
make deploy v=1.1       # "ship" a new version; recorded in data/deploys.jsonl
make break              # 30% of /items requests now fail
# wait ~1-2 minutes: the rate goes over 5%, holds for 1 minute, the alert fires
```

Then the Slack message arrives (or see `docker compose logs n8n`). Example from a
mock-mode run:

```
:rotating_light: *DemoApiHighErrorRate* on demo-api
*What:* demo-api GET /items is returning 5xx errors (32% of requests now, peak 32%)
*Since:* 2026-12-06T09:34:38Z
*Likely cause:* Started shortly after deploy of version 1.1 at 2026-12-06T09:33:51Z. Logs show: main.DatabaseTimeoutError: QueuePool limit of size 5 overflow 10 reached, connection timed out after 30.00s (db=items-db:5432)
*Next step:* Check the 1.1 change; if it is the cause, roll back to 1.0.
*Confidence:* medium
*Version now:* 1.1 (previous: 1.0)
_Read-only investigation by ai-oncall-agent. A human decides what to do._
<http://localhost:5678/webhook/approve-rollback?to=1.0|Approve rollback to 1.0>
```

Click **Approve rollback**: n8n logs `rollback approved by human`. Nothing is rolled
back in v1. Finish with `make fix` and `make down`.

Call the agent directly without waiting for an alert:

```bash
curl -s -X POST localhost:8080/investigate -H 'content-type: application/json' \
  -d '{"alerts":[{"labels":{"alertname":"DemoApiHighErrorRate","service":"demo-api"}}]}' | jq
```

## Commands

| Command | What it does |
|---|---|
| `make up` / `make down` | Start / stop the stack |
| `make break` / `make fix` | Turn the failure mode on / off |
| `make deploy v=1.1` | Deploy a version and record it |
| `make test` | Run the agent tests (mocked Prometheus, Loki and LLM) |
| `make logs` | Follow agent and n8n logs |

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `MOCK_LLM` | `true` | `true` = rule-based summary, no API calls |
| `ANTHROPIC_API_KEY` | | Needed when `MOCK_LLM=false` |
| `ANTHROPIC_MODEL` | `claude-opus-5-5` | Claude model for `analyze` |
| `SLACK_WEBHOOK_URL` | | Slack incoming webhook; empty = log only |

`.env` is git-ignored. Never commit real keys.

## Limits of v1

- One service and one alert rule. Queries are written for demo-api.
- The mock analysis is a few rules (deploy shortly before onset → blame the deploy; otherwise point at the top log error).
- Logs are capped (30 lines / 6000 chars, errors first), so a long incident is summarised from a sample.
- The approve link is a plain URL with no auth and only logs the click.
- Session state lives in containers: `make down` keeps n8n data in a volume, but Loki and Prometheus data is lost.

## v2 ideas

- **Terraform** to create the Slack app, n8n and the monitoring stack in a cloud account.
- **Kubernetes**: run demo-api as a Deployment; the agent reads rollout history instead of a JSONL file.
- **Real rollback with approval**: the approve link (signed, single-use, from an allowed Slack user) triggers `kubectl rollout undo` or an Argo CD rollback, then the agent checks the error rate recovered and posts the result.
- Post as a Slack thread with buttons (Slack app) instead of an incoming-webhook link.
