# infrastructure-factory-demo

Live demo for the talk "The Future of Platform Engineering: Can AI reshape
Developer Productivity?". This is an Intelligent Developer Platform on an
Infrastructure Factory, running on one laptop. Agents act only through catalog
contracts, policy corrects them without a human, and every action is a Git
commit plus a trace.

The agent side is built from projects of the Agentic AI Foundation (AAIF):
**goose** runs all three agents, the **Model Context Protocol** is the
platform's only API, **AGENTS.md** tells agents about a repository, and
**Agent Skills** carry the platform's know-how (see [AAIF building
blocks](#aaif-building-blocks)) and agentgateway as AI GW for models, policies and guardrails.

## Quick start

```bash
cp .env.example .env      # set DOCKER_CONTEXT if your engine is not the current context
make prepull              # once, online: charts and images into .cache/
make up                   # cluster + platform, works offline after prepull
make status               # URLs, credentials, sync state, memory
make smoke                # GitOps round trip check
make example              # commit example catalog requests, get Postgres + a preview URL
make example-delete       # remove them again
make guardrails           # dry-run requests through the policies, compare verdicts
make mcp-check            # every agent identity through agentgateway: tools, merge rules, LLM
make skills-check         # check the Agent Skills in skills/ against the specification
make act1                 # Act I: clean team checkout, open Grafana + Gitea, print the prompt
make agent                # the developer agent (goose; AGENT=claude for Claude Code), in a second terminal
make rehearse-act1 RUNS=3 # Act I unattended with the stage prompt, every step checked
make act2                 # Act II: CI ships a faulty build; wait for the alert and the agent's rollback PR
make rehearse-act2 RUNS=3 # Act II unattended, approving as the presenter, until recovery
make act3                 # Act III: run the optimizer, print and open its PR against the catalog defaults
make rehearse-act3 RUNS=3 # Act III unattended, approving as platform-team
make reset                # back to the demo start state in about 10 seconds
make rehearse-all RUNS=3  # reset + Act I + II + III, three times, with a summary (OFFLINE=1: no internet)
make record               # terminal recordings of the acts into demo/fallback/; make play ACT=2 replays one
make llm                  # apply LLM_BACKEND and the model settings from .env (e.g. switch to Ollama)
make build                # after code changes: rebuild images, load into kind, redeploy services
make down                 # delete the cluster, keep cache and passwords
```

`make help` lists every target.

## Tested with

| | |
| --- | --- |
| Host | macOS on Apple Silicon (arm64) |
| Container runtime | OrbStack 2.2.3 (Docker Engine 29.4.0) via `DOCKER_CONTEXT=orbstack` |
| kind | v0.33.0, node image `kindest/node:v1.37.0` (pinned by digest) |
| kubectl | v1.37.3 |
| Helm | v4.3.1 |
| Platform | Gitea 28.4.0, Argo CD 3.6.3, Crossplane 2.5.0, CloudNativePG 1.30.2, Traefik 3.8.0, Kyverno 1.20.0 |
| Agents and observability | agentgateway 1.7.0, MCP Python SDK 2.3.0, Prometheus 3.16.0, Alertmanager 0.35.1, Grafana 13.3.2, OpenTelemetry Collector 0.165.0, Jaeger 2.23.0 |
| Agents | goose 1.57.0 (AAIF): from Homebrew on the host for Act I (`GOOSE_TESTED_VERSION`), the static Linux build of the same release (checksum pinned) in the cluster for Acts II and III |
| Developer agent, alternative | Claude Code 2.1.326 from the host (`CLAUDE_CODE_TESTED_VERSION`), `AGENT=claude` |
| Local model | Ollama 0.40.18, `qwen3:8b` served with a 16k context as `factory-qwen3-8b-16k` |
| Agent wrappers | Python 3.14 (`agents/kit`: goose runner, fail-closed isolation check) |

`bootstrap/tools.sh` installs the pinned kind and kubectl into `.bin/` when the
host has other versions, checksum-verified. The cluster gets its own kubeconfig
in `.state/kubeconfig`, so `~/.kube/config` is never touched and no agent finds
the cluster by accident.

All versions live in `versions.env`. After changing one, run `make images` to
regenerate `bootstrap/images.txt`, then `make prepull`.

## Endpoints

Everything is a NodePort bound to `127.0.0.1`, nothing listens on the venue network.

| Port | Component |
| --- | --- |
| 30030 | Gitea, `factory/platform-gitops` |
| 30081 | Argo CD (read-only without login) |
| 30090, 30093 | Prometheus, Alertmanager |
| 30300 | Grafana, dashboard "Factory floor" (anonymous viewer; admin password in `.state/credentials.env`) |
| 30400 | agentgateway: MCP at `/mcp`, LLM at `/v1/messages` and `/v1/chat/completions` |
| 15000 | agentgateway admin UI at `/ui`, only while `make gateway-ui` runs (port-forward) |
| 30686 | Jaeger trace UI |
| 30800 | preview environments, `http://<name>.preview.localhost:30800` (Traefik) |

## Gitea identities

| User | Kind | Purpose |
| --- | --- | --- |
| `presenter` | human, team `platform-team` | Approves medium and high risk PRs on stage |
| `factory-bot` | bot, team `bots` | The platform MCP server opens PRs as this user |
| `merge-bot` | bot, team `bots` | The only user allowed to merge into `main` |
| `argocd` | bot, team `readers` | Read-only token for Argo CD |
| `gitea-admin` | site admin | Seeding and reset only |

Passwords are generated into `.state/credentials.env` on the first `make up`
(or taken from `.env`). Bot tokens are in `.state/tokens.env` and survive
re-runs of `make up` while they stay valid.

## Milestones

- [x] 1. Cluster and GitOps
- [x] 2. Catalog
- [x] 3. Guardrails
- [x] 4. Platform MCP server and gateway
- [x] 5. Act I end to end
- [x] 6. Act II end to end
- [x] 7. Act III end to end
- [x] 8. Stage hardening (see [docs/runbook.md](docs/runbook.md))
- [x] Afterwards: guardrails in agentgateway (team binding, rate limits, token
  budget, secret masking) and the move to AAIF projects (goose for all agents,
  Agent Skills, AGENTS.md)

Rehearsal results are with each act below and in [Stage hardening](#stage-hardening).

## The catalog

Two products, both Crossplane v2 composite resources in the API group
`catalog.factory.demo`, composed with `function-go-templating`:

| Product | Scope | Composes |
| --- | --- | --- |
| `PostgresDatabase` | namespaced, in `team-<team>` | a CloudNativePG `Cluster` in the same namespace |
| `PreviewEnvironment` | cluster | namespace `preview-<name>`, Deployment, Service, Ingress, and a copy of the team database's credentials |

`PreviewEnvironment` is cluster-scoped because it owns its namespace. Crossplane
v2 lets a namespaced resource compose only inside its own namespace.

Sizes, prices, SLOs and defaults live in one ConfigMap,
`factory-system/catalog-defaults` (`catalog/catalog-defaults.yaml`). The
compositions read it at render time; the policies and the MCP server will too.
Act III changes the defaults there, never a team's request.

Status of every request carries `phase`, `costPerDay`, `sloTarget`,
`requestedAt`, `readyAt` and `timeToUsableCapacitySeconds`; the database also
reports `connectionSecret` and the preview environment its `url`.

`catalog/` is the source. `bootstrap/gitea/seed.sh` renders it with the pinned
versions into `platform/catalog/` of `platform-gitops`, where Argo CD syncs it.

### Offline Crossplane packages

Crossplane downloads function packages itself, not through the kubelet, so
preloading images is not enough. The function is pinned by digest in
`versions.env`. Crossplane then skips the registry lookup and serves it from its
package cache. That cache is `.cache/xpkg/` on the host, mounted into the kind
node, and `make prepull` fills it (`bootstrap/xpkg-cache.sh`).

## Guardrails

Kyverno 1.20 runs as an admission controller only. Since 1.20 Kyverno no longer
enforces the legacy `ClusterPolicy` type, so the guardrails are CEL policies
(`policies.kyverno.io/v1`) in `policies/`. They read the same
`catalog-defaults` ConfigMap as the compositions, so prices live in one place.

| Policy | Type | Rule |
| --- | --- | --- |
| `budget-ceiling` | ValidatingPolicy | A team's summed daily cost stays within its budget (`platform/teams/<team>.yaml`). The message names the sizes that would fit. |
| `region-eu-only` | ValidatingPolicy | Teams labelled `factory.demo/eu-only` request `region: eu` only; `dataClass: confidential` always needs `eu`. |
| `risk-class` | MutatingPolicy | Annotates every request with `factory.demo/risk-class` and a reason. |

Risk classes, which the merge bot will act on:

| Class | When | Merge |
| --- | --- | --- |
| high | PostgresDatabase with `dataClass: confidential` or size L | platform-team approves |
| medium | PostgresDatabase size M | a human approves |
| low | everything else: XS, S, preview environments | merged without a human |

Every message is written for an agent to act on, for example:

```text
Denied by policy budget-ceiling: size M costs 6.40 EUR/day, team checkout has 5.00 EUR/day left. Allowed sizes: XS, S.
```

The policies run twice. Server-side dry-run gives the verdict and the risk class
before a PR exists (that is how the platform MCP server will use them, see
`make guardrails`). Admission enforces them again when Argo CD applies a merged
request, so a request committed past the MCP server fails to sync with the same
message and never reaches the cluster.

When a request breaks two policies, Kyverno reports the first failing one, so an
agent may need two corrections.

Teams: `checkout` (EU-only, 5.00 EUR/day, the stage team) and `payments` (any
region, 20.00 EUR/day, shows the medium and high classes).

## Platform MCP server, gateway and merge bot

Agents get one door: agentgateway on `localhost:30400`. Each agent has its own
API key (`.state/agent-keys.env`; the gateway only stores SHA-256 hashes), and
the gateway lets each identity list and call only its tools:

| Identity | Tools |
| --- | --- |
| `developer-agent` | `catalog.list_products`, `catalog.request`, `env.status`, `factory.metrics` |
| `platform-agent` | `signals.query`, `change.propose`, `env.status`, `catalog.list_products`, `factory.metrics` |
| `optimizer-agent` | `factory.metrics`, `change.propose`, `catalog.list_products` |
| `ci-pipeline` | `catalog.request`, `env.status` (not an agent: the checkout team's CI, no LLM access) |

The gateway forwards the identity to the platform MCP server (`mcp-platform/`,
Python, MCP SDK 2.3, stateless streamable HTTP). Every tool call is a span with
`factory.agent` in Jaeger, joined with the gateway's span, and is counted in
`factory_tool_calls_total`. The server exports `factory_requests_total`,
`factory_policy_denials_total`, `factory_time_to_usable_capacity_seconds`,
`factory_cost_per_day_eur`, `factory_capacity_units` and `factory_team_budget_eur`; the merge bot exports
`factory_fulfilled_without_human_total` and `factory_merges_total`.

No agent path bypasses the server: a NetworkPolicy admits only agentgateway to
the MCP port, and a ValidatingAdmissionPolicy lets the server's service account
dry-run catalog requests but never persist one. Real changes are pull requests.

`catalog.request` renders the request, dry-runs it so Kyverno decides, returns a
denial verbatim, and otherwise opens a PR with team, risk and agent labels and a
`factory/dry-run` commit status. The merge bot (`merge-bot/`) then applies:

| Risk | Merged when |
| --- | --- |
| low | the dry-run passed: no human, labelled `fulfilled/no-human` |
| medium | a human approved the PR (rollbacks from `change.propose` are medium) |
| high, or any change under `platform/catalog/` | a member of `platform-team` approved |

The gateway also fronts the models, so agents never hold a provider key:
`factory-hosted` (Anthropic, `HOSTED_MODEL`), `factory-local` (Ollama on the Mac,
`OLLAMA_MODEL`) and `factory-agent`, which fails over from hosted to local.
`LLM_BACKEND` in `.env` (`auto`, `hosted`, `ollama`) picks the model for every
agent; `make llm` applies a change. Without `ANTHROPIC_API_KEY`,
`factory-agent` goes straight to Ollama. The gateway reads the provider key
from its environment (`apiKey: "${ANTHROPIC_API_KEY}"`, filled from the
`agentgateway-llm` Secret), so the key never appears in the ConfigMap.
The local default is `qwen3:8b` (served with a 16k context, 7.4 GB while
loaded); `qwen2.5:3b` could not drive Act I. On the OpenAI-compatible route,
which goose uses, the gateway switches qwen3's thinking off
(`overrides: {reasoning_effort: none}` on `factory-local`): a short answer
takes about a second instead of 15 to 45. The Anthropic route (Claude Code)
drops that field in translation, so there qwen3 still thinks.

**Failover.** `factory-agent` tries the hosted model first. When it is
unreachable, that request fails (503) and the hosted model leaves the failover
for 2 minutes (`health.eviction`), so the next request goes to Ollama: the
gateway does not retry within one request. After the 2 minutes the hosted
model is tried again (`restoreHealth` 1.0 above `healthThreshold` 0.5;
without them it never came back, which first made the goose recordings run on
the local model). The goose runner in the cluster retries a failed run once,
`make act1`'s model check tries three times, and Claude Code retries 503s
itself; in an interactive goose session (Act I) send the message again. A request that hangs ends after 150 s
(`backendRequestTimeout`, the local model's long first answers fit).

**Guardrails in agentgateway.** The platform (Kyverno) decides what may be
built; the gateway governs how agents behave:

| Guardrail | Where | What it does |
| --- | --- | --- |
| Team binding | key metadata `team`, header `x-factory-team` | Each key acts for one team (`*` for the platform-wide agents). The MCP server denies `catalog.request` and instance changes for any other team: `Denied by policy team-binding: developer-agent acts for team checkout and may not request for team payments.` It counts as a policy correction on the dashboard. Without the header it fails closed. |
| Rate limit | `mcp.policies.localRateLimit`, key `apiKey.identity` | 120 MCP requests per identity, refilled with 60 per minute (a tool call is about three). Beyond it the call gets a JSON-RPC error `rate limit exceeded`; other identities are unaffected. |
| Token budget | `llm.policies.localRateLimit`, type `tokens` | 200k tokens per agent, refilled with 20k per minute (Act I takes about 40k). Beyond it: HTTP 429. |
| Secret masking | `guardrails` on both models, request and response | Agent keys, Anthropic and AWS keys, connection strings with a password and private keys are replaced by `<masked>` before they reach a model and in what it answers. Commit SHAs stay readable for the platform agent. |

`make mcp-check` checks the team binding, the rate limit (160 concurrent
requests by the CI pipeline: 40 limited, the developer agent unaffected) and
the masking (asked to repeat a planted agent key, the model answers
`<masked>`). The token budget was checked once with a 30-token bucket: two
calls passed, the third got 429. `make gateway-ui` shows all of it in
agentgateway's admin UI.

**Traces: Jaeger instead of Langfuse.** The Langfuse chart brings ClickHouse
(2 GiB memory request, 4 GiB limit by default), Postgres, Valkey and SeaweedFS
next to its web and worker pods. Jaeger v2 all-in-one used 46 MiB here. The
OpenTelemetry Collector sits in between, so adding Langfuse later is one exporter.

**Memory.** With everything above plus one database and one preview environment,
the kind node used 4.1 GiB. The largest single consumer is kube-apiserver
(1.6 GiB, driven by the many CRDs).

## Act I: the developer agent

The developer agent is goose, started by `make agent` (`agents/developer/run.sh`)
in the developer's project: the checkout service's `AGENTS.md` (team, region,
data class) and the platform's `request-infrastructure` skill in
`.agents/skills/`. Its only extension is the platform MCP server, reached
through agentgateway with the `developer-agent` key; its model calls go through
the gateway's OpenAI-compatible route with the same key, as model
`factory-agent` (or what `LLM_BACKEND` picks):

- Every bundled goose extension is off (shell and file editing, extension
  manager, subagents, scheduler and the rest): `load_skill` and the platform
  tools are all the model gets. `GOOSE_MODE=auto` runs them without a prompt;
  the guardrails are policy, not a click.
- An empty environment (`env -i`), its own home and goose root in
  `.state/developer-agent/`, no keyring, telemetry off: none of this machine's
  goose config, extensions, skills (`~/.agents/skills`) or logins reach it.
  goose's two built-in skills (its docs and web search) are still listed;
  without a shell or a web tool there is nothing they could do.
- `AGENT=claude make agent` starts Claude Code instead, as before: `--bare`,
  no built-in tools, only the platform server; it gets AGENTS.md and the
  skill through its system prompt.

On stage:

1. `make act1` cleans team checkout through GitOps (closes its open PRs,
   removes its requests, restores its budget of 5.00 EUR/day, waits until the
   cluster is empty), checks the gateway, MCP server, merge bot and model,
   opens Grafana and the Gitea pull requests, and puts the prompt
   (`demo/prompts/act1.txt`) on the clipboard.
2. In a second terminal, `make agent`, then paste the prompt.
3. The agent loads the `request-infrastructure` skill (visible as its first
   step) and asks for a database of size M. `catalog.request` answers
   `Denied by policy budget-ceiling: size M costs 6.40 EUR/day, team checkout
   has 5.00 EUR/day left. Allowed sizes: XS, S.` The agent retries with S,
   requests the preview environment for branch `express-checkout`, and the
   merge bot merges both PRs without a human. `env.status` waits on the server
   side (up to 60s per call) until the preview is Ready, and the agent reports
   `http://checkout-express-checkout.preview.localhost:30800`.

The size-M denial has to happen every time, so the platform's tool
descriptions and the `request-infrastructure` skill say who decides: the agent sends the developer's requirements as
stated, and policy answers. `catalog.list_products` still shows the remaining
budget, marked as orientation only. A denial costs nothing (dry-run) and counts
as demand the platform team can see in `factory_policy_denials_total`.

Rehearsing with a small local model showed where the contract had to say more,
and every fix helps any agent:

- A denial carries `suggestedParams`, the request with the corrections the
  policy messages spell out (largest size that fits, the required region),
  and a `next` that says to resubmit now and continue.
- A preview that names a database the team neither has nor has requested is
  `invalid` with a message to request the database first. Without this, an
  agent that fired both requests at once left a preview waiting forever.
- Parameters nested under product names are `invalid` with the agent's own
  parameters shown flat, never an example size that would skip the denial.
- An allowed preview returns its URL right away, so the agent has no reason
  to make one up.
- A value the product schema rejects is `invalid`, not a policy denial, so
  "Policy corrections" on the dashboard counts only guardrail decisions.
  Region and data class are accepted in any letter case.
- `env.status` follows request PRs after the merge bot deleted their branch
  (Gitea then reports `refs/pull/<n>/head`): Syncing while the merged file is
  on `main` and not yet in the cluster, NotFound once a later change removed it.

Preview environments deploy their branch's image tag. `make build` tags the
good checkout build as `factory.local/checkout:express-checkout`, standing in
for what CI would have pushed for that branch.

`make rehearse-act1 RUNS=n` runs the same agent headless with the stage prompt
and checks each run: the first database request is size M and denied by
budget-ceiling, a smaller size is allowed, the preview is allowed and Ready,
its URL answers (the check waits up to two minutes for Ready, as a developer
opening the link would), two PRs were merged without a human, and the agent's
last message has the URL. Transcripts go to `.state/rehearsals/`.

**Rehearsal status (2026-11-29).** With goose on the hosted model every run
passed: the agent loads `request-infrastructure`, asks for M, is denied,
retries with S and reports the URL in 42 to 65 s (see [Stage
hardening](#stage-hardening)). Before goose, Claude Code passed 10 of 10 hosted
cycles of this act. On the local `qwen3:8b` the act is not reliable (Claude
Code: 2 of 3 in the final local round; goose: it stops after announcing the
next step). Once, early on the local model, a preview never got a pod within
two minutes and the cause stayed open; the rehearsal saves the claim and its
events when that happens.

The agent's own system prompt (`agents/developer/system-prompt.md`) says
nothing about sizes or budgets. It says the agent has only the platform tools,
should carry the request through without stopping, and should apply a
correction the platform suggests without asking the developer.

**Factory floor** (`http://localhost:30300/d/factory-floor`, dark, 5s refresh,
kiosk mode from `make act1`): catalog requests, share fulfilled without a
human, policy corrections, median time to usable capacity, running cost per
day; requests over time by outcome with denial and merge markers; denials by
policy; cost and budget used by team; preview environment utilization (share
of time with business traffic, recording rule `factory_utilization_ratio`);
and, for Act II, error ratio, readiness and active alerts. Counts are exact
over the selected range (`now - offset`, not `increase()`), the same
expressions `factory.metrics` uses.

## Act II: the platform agent

A bad deploy, an alert, and a rollback proposal that waits for a human.

1. `make act2` checks the start state (Act I's preview serving the good build;
   if it is missing, the script requests the database and the preview through
   the platform), then plays the checkout team's CI pipeline: as identity
   `ci-pipeline` it calls `catalog.request` for the same preview with image tag
   `faulty`. The dry-run passes, the PR is low risk, the merge bot merges it,
   Argo CD syncs. The script only deploys, waits and reports.
2. The faulty build leaks its only database connection at start, so the
   service never becomes ready. Prometheus alert `PreviewNotReady`
   (`observability/prometheus-values.yaml`) fires about 20s after the merge.
3. Alertmanager posts it to the platform agent (`agents/platform-agent/`), a
   small service in the cluster. For each new alert it runs goose headless
   with its recipe (`agents/platform-agent/recipe.yaml`) in a workspace that
   holds the GitOps repo's `AGENTS.md` and the `roll-back-a-bad-deploy` skill.
   goose loads the skill, calls `signals.query` (the environment, the alert,
   the recent Argo CD syncs and `suspectedChange`, the latest sync that
   changed this environment before the alert started), then `change.propose`
   with `revertCommit` and a rationale naming what broke, which commit and
   which signal. The PR is medium risk and labelled `kind/rollback`;
   `make act2` prints it and opens it in the browser.
4. The presenter approves it in Gitea, the merge bot merges, Argo CD syncs, the
   preview serves the good build again and the alert resolves.

The platform agent can only talk to agentgateway: it runs without a
service-account token, and its NetworkPolicy allows egress to agentgateway,
the trace collector and DNS, nothing else (checked from inside the pod: Gitea,
the Kubernetes API, the MCP server directly, Prometheus and Ollama time out).
It handles each alert once until it resolves, so Alertmanager's repeats never
open a second PR, and it refuses a second `change.propose` within one alert.

**Fail closed.** A new pod's NetworkPolicy takes effect a few seconds after the
pod starts: a probe pod with the agents' labels reached Gitea and the
Kubernetes API at 0s and was blocked at 5s. So both in-cluster agents
(`agents/kit/src/agent_kit/isolation.py`) first check that the Kubernetes API
is unreachable, wait while it still is (about 1s here), and refuse to run if
it stays reachable for 30s. The platform agent only becomes ready after that.

In Jaeger, the agent's run, goose's own spans (`platform-agent-goose`), the
gateway's model and MCP routes and the MCP server's tools carry the alert;
the PR links to the MCP server's trace of the proposal.
Metrics: `factory_agent_runs_total{agent, outcome}` and
`factory_time_to_rollback_proposal_seconds`. The dashboard marks firing alerts
(red) and rollback proposals (purple).

**Rehearsal status (2026-11-29).** With goose on the hosted model the alert
fires 20 to 30 s after the faulty merge, the rollback PR follows about 6 s
after the alert, and after the approval the preview serves the good build
again within 10 s; a run takes about 60 to 110 s. Offline on `qwen3:8b` it
passes too (98 to 133 s). Before goose, on `qwen3:8b` with the earlier
Python agent loop, 5 of 5 runs passed with the PR 60 to 94 s after the alert.

`make rehearse-act2 RUNS=n` runs the act with `ACT2_APPROVE=1`: it also checks
that the PR waits for a human, approves it as the presenter through the API,
and waits for recovery. Output goes to `.state/rehearsals/`, with the agent's
log for failed runs.

## Act III: the optimizer changes the line

The optimizer improves the catalog defaults every future request is built on,
never a single request.

1. `make act3` restores the catalog defaults (closing open proposals), makes
   sure the seeded history is in Prometheus, prints the fleet's numbers, and
   starts a Job from the `optimizer` CronJob (suspended: nightly in real life,
   on demand here).
2. The optimizer (`agents/optimizer/`: goose with its recipe and the
   `improve-the-line` skill, its own key, the same NetworkPolicy and no token)
   loads the skill and calls `factory.metrics` with `fleet: true`: 12 preview databases over 7
   days, 9 on the default size S, 10 idle more than 90% of the time, cost per
   unit 2.56 EUR (one database for one day), and the projected cost per unit
   of the common alternatives (every size not above the default, scale to
   zero never or after 15, 30, 60 minutes; `whatIf` checks any other). The
   skill carries one product rule: the cheapest alternative, but scale to
   zero never or after at least 30 minutes, since shorter periods make
   developers wait for cold starts. Then it calls `change.propose` with target
   `composition` and a diff of the two default lines in
   `platform/catalog/catalog-defaults.yaml`.
3. The platform computes the projected effect from the same data and adds it
   to the PR, so the number does not depend on the model's arithmetic: for
   example size XS and scale to zero after 30 minutes take the cost per unit
   from 2.56 to 0.72 EUR (-72%). Requests that name a size keep it.
4. The PR is a change of the line: risk high, `kind/composition`, and the
   merge bot waits for platform-team. Approved, Argo CD syncs the
   `catalog-defaults` ConfigMap and every new request uses the new defaults.

**Seeded data.** `agents/optimizer/seed/fleet.yaml` describes the 12
databases (team, size, whether the size was the default, a usage profile).
`generate.py` turns it into `factory_utilization_ratio` samples every 5
minutes for 7 days, each value a hash of the database and the absolute time,
so a later load adds identical samples. `load.sh` builds TSDB blocks with
`promtool` inside the Prometheus pod and waits until Prometheus serves them;
it skips the work when 7 recent days are already there. `make act3` runs it.

**Scale to zero** is a default the line carries (an annotation on the CNPG
cluster, `factory.demo/scale-to-zero-after-idle-minutes`); the projection
simulates it from the 5-minute activity, slot by slot. Hibernating idle
clusters is a controller's job and not part of this demo.

**Rehearsal status (2026-11-29).** With goose on the hosted model every run
chose size XS and scale to zero after 30 minutes (-72%) in 32 to 37 s. Offline
on `qwen3:8b` goose answers in prose instead of proposing; use the recording.
Before goose, on `qwen3:8b` with the earlier Python agent loop, 8 of 8 runs passed after a
first run found the merge bot bug below. Before the alternatives were part of
`factory.metrics` the model's choice varied (-32% to -78%); in the 5 runs
since, it chose size XS and scale to zero after 30 minutes every time: cost per
unit 2.56 to 0.71 EUR (-72%). A run takes about 90 to 180s, most of it the
optimizer's model turns.

**Merge bot fix.** Gitea lets a user list only teams it belongs to, so the
merge bot could never see platform-team and high-risk PRs waited forever
(milestone 4 only checked that they wait). Now the branch protection of
`main` whitelists platform-team as approvers, Gitea marks their reviews
`official`, and the merge bot requires an official approval for high risk.
`bootstrap/gitea/seed.sh` sets the protection on every run.

## Stage hardening

The stage runbook is [docs/runbook.md](docs/runbook.md): setup, the sequence,
what to do when an act fails, and switching to the recordings.

**`make reset`** (`demo/reset.sh`) recreates `platform-gitops` from the
template (no pull requests, fresh history, budgets and catalog defaults as
shipped; PR numbers start at #1 again) and asks Argo CD for a hard refresh, so
every catalog request is pruned. In parallel it restarts the platform MCP
server, merge bot and platform agent, so their counters start at zero, deletes
the demo's metric history through Prometheus' admin API (the seeded 7 days of
utilization stay) and restarts Jaeger with an empty trace store. It waits until
no request, database, preview namespace or alert is left: 7 to 10 seconds.

**Offline.** `make prepull` fills every cache, now including the local model
and the Python environment for the host-side scripts; `make up` then needs no
network (fresh `make down && make up`: 233 s). The local model is `qwen3:8b`
with a 16k context (`bootstrap/ollama-model.sh`): 7.4 GB while loaded instead
of 9.5 GB at its default 32k. `make offline` simulates the venue: a firewall
chain in the kind node lets the cluster reach only private addresses and this
Mac (Ollama) and resets every other TCP connection, as a dropped network does
(an ICMP error alone left established connections hanging for minutes, which
first made the failover look broken). `OFFLINE=1` runs the developer agent in
a macOS sandbox that allows only localhost. `OFFLINE=1 make rehearse-all` does both and switches
the cluster back online at the end. The real Wi-Fi-off run stays a manual step
in the runbook.

**With goose (2026-11-29), hosted `claude-opus-5-5`:** `make rehearse-all
RUNS=3` passed 3 of 3 cycles, about 2.5 minutes each: reset 9 s, Act I 42 to
65 s, Act II 61 s (the rollback PR 6 s after the alert), Act III 33 to 37 s.
Each agent loads its skill as its first step.

**With goose offline (`OFFLINE=1`, hosted unreachable, failover to
`qwen3:8b`):** the failover works and Act II passes every time (98 to 133 s).
Acts I and III do not pass headless on the 8B model: it stops after saying
what it will do next ("Let me proceed with requesting the database first"),
or answers the optimizer's question in prose instead of calling
`change.propose`, with thinking on or off. In the interactive Act I the
presenter can answer "go on"; for Act III use the recording. A stronger local
model would need more memory than a 16 GB laptop has next to the cluster.

**Before the refactor, hosted rehearsal (2026-11-29), `make rehearse-all
RUNS=10` on `claude-opus-5-5`:** 8 of 10 cycles passed. All 30 acts passed except one:
Act III of cycle 9 failed before the optimizer started, because the seed
loader reloaded the history inside the Prometheus container and was killed at
its memory limit, which also restarted Prometheus. Cycle 10's reset then found
Prometheus still starting. Fixed: the loader runs promtool in its own Job, only
reloads when the seed no longer covers the 7-day window, Prometheus has a 1 GiB
limit, and `make reset` waits for Prometheus. A cycle takes 2.5 minutes on the
hosted model: reset 10 s, Act I 40 to 55 s, Act II about 65 s, Act III about
35 s.

**Offline rehearsal (2026-11-29), `OFFLINE=1 make rehearse-all RUNS=3` on
`qwen3:8b`:** 2 of 3 full cycles passed. Reset (7 to 10 s), Act II and Act III
passed in every cycle; Act I passed twice and failed once, the same local-model
weakness as before (after the size-M denial and the S retry it reported success
without requesting the preview). A cycle takes 6 to 9 minutes. The ten clean
cycles of the Definition of done ran on the hosted model, see above.

**Recordings.** `make record` resets, then records each act's terminal as it
runs (asciinema v2 casts in `demo/fallback/`, written by
`demo/fallback/record.py`, no asciinema needed). `make play ACT=n` replays one
and shortens pauses over 2 s. Screen recordings of the browser need macOS
screen-recording permission and the presenter's window layout, so the runbook
lists them as a manual step.

## AAIF building blocks

| Project | Where | What it does here |
| --- | --- | --- |
| [Model Context Protocol](https://modelcontextprotocol.io) | `mcp-platform/`, through agentgateway | The platform's only API for agents: six tools, one identity per agent |
| [goose](https://github.com/aaif-goose/goose) | all three agents | Act I interactive on the host (`make agent`); Acts II and III headless from recipes in the cluster (`agents/*/recipe.yaml`, `agents/kit/src/agent_kit/goose.py`) |
| [AGENTS.md](https://agents.md) | `apps/checkout/AGENTS.md`, `gitops/platform-gitops/AGENTS.md` | What an agent needs to know about a repository: the checkout team's facts (team, region, data class), the GitOps repo's rules (PRs only, risk classes, layout) |
| [Agent Skills](https://agentskills.io) | `skills/` | The platform team ships skills, not prompts: `request-infrastructure` (developer agent), `roll-back-a-bad-deploy` (platform agent), `improve-the-line` (optimizer). goose finds them in `.agents/skills/` of its workspace and loads one per job; `make skills-check` checks them against the specification |

The recipes and the developer agent's system prompt only say who the agent
is and which skill to load; everything about the platform's contracts lives
in the skills and AGENTS.md files, versioned with the platform. Each agent's
workspace gets only its own skill.

## Developing the GitOps template

`gitops/platform-gitops/` plus `catalog/` and `policies/` seed the Gitea repo once. After that Gitea is the
source of truth, and `main` only changes through merged PRs. To push a changed
template, recreate the repo (this is also what `make reset` will do):

```bash
bootstrap/gitea/seed.sh --reset-repo
```
