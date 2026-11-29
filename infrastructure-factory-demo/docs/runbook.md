# Stage runbook

Three acts, one command each, every one replayable from a recording. Rule on
stage: **one retry, then the recording.**

## The day before (online)

1. `.env`: `ANTHROPIC_API_KEY`, `HOSTED_MODEL`, `LLM_BACKEND=auto`.
2. `make prepull`: charts, images, goose for the in-cluster agents, the Python
   environment and the local model (`qwen3:8b`, 5.2 GB) into the offline
   cache. goose itself on the Mac: `brew install block-goose-cli` (tested
   with the version in `versions.env`).
3. `make up` (about 4 minutes, works offline after `make prepull`).
4. `make rehearse-all RUNS=3`, then `OFFLINE=1 make rehearse-all RUNS=1`
   (cluster without internet, developer agent sandboxed to this Mac). Once,
   really switch Wi-Fi off and run `make reset` and the three acts.
5. `make record`: terminal recordings of all three acts into `demo/fallback/`.
   Screen recordings: arrange Grafana and Gitea, press Cmd+Shift+5, record the
   screen while `make rehearse-all RUNS=1` runs, save as
   `demo/fallback/acts.mov`.

## 30 minutes before

- OrbStack and Ollama running. Quit memory-heavy apps: the cluster takes about
  5 GB, the local model 7.4 GB while loaded.
- `make status`: every Argo CD app Synced/Healthy. Then `make reset` (10 s).
- Terminal A in the repo (acts), terminal B in the repo (developer agent).
  Browser: the Grafana URL that `make act1` opens, Gitea logged in as
  `presenter` (password in `.state/credentials.env`), Jaeger.
- Bad Wi-Fi: set `LLM_BACKEND=ollama` in `.env` and run `make llm` (20 s).
  With `LLM_BACKEND=auto` the gateway falls back to Ollama by itself: the first
  model call after the network is gone fails (503; the agents in the cluster
  retry, in Act I send the message again), then everything goes to the local
  model for 2 minutes before the hosted model is tried again. On the local
  model Act II works as usual; in Act I answer "go on" when the agent stops
  after announcing a step; for Act III play the recording (`make play ACT=3`),
  the 8B model does not finish it reliably.
- Optional: `make gateway-ui` in a third terminal, agentgateway's admin UI on
  http://localhost:15000/ui (identities, tool rules, rate limits, guardrails).

## On stage

| Act | Run | What happens | Your move |
| --- | --- | --- | --- |
| I | `make act1` (A), then `make agent` (B, goose), paste with Cmd+V | goose loads the request-infrastructure skill, asks for size M, budget-ceiling denies it, it retries with S, the merge bot merges both PRs without a human, it reports the preview URL. Team, region and data class come from the project's AGENTS.md | Open the URL; Grafana: Policy corrections 1, Fulfilled without a human 100% |
| II | `make act2` (A) | CI ships the faulty build (PR merged without a human), alert after about 25 s, platform agent's rollback PR about 1 min later (local model 1.5 min); the PR opens | Approve in Gitea (Files changed, Review, Approve); preview serves again about 10 s later |
| III | `make act3` (A) | Optimizer reads 7 days, PR against the catalog defaults with projected cost per unit (2.56 to 0.71 EUR, -72%), waits for platform-team | Approve as presenter (platform-team) to change the line |

After the talk: `make reset`.

## What to show

Each act has one point; show the screen that proves it, not everything.
Grafana is the dashboard `make act1` opens (http://localhost:30300), Gitea's
pull requests are http://localhost:30030/factory/platform-gitops/pulls?state=all,
traces are on http://localhost:30686, Argo CD on http://localhost:30081.

**Before Act I (1 min): what the agent knows and what it is allowed to do.**
- `apps/checkout/AGENTS.md`: team, region, data class. The developer never
  types them.
- `skills/request-infrastructure/SKILL.md`: the platform's procedure, written
  once, loaded by any agent (Agent Skills format).
- agentgateway UI (`make gateway-ui`, http://localhost:15000/ui): one key per
  agent, bound to its team; which tools each role may call; the rate limits;
  the masking of secrets in model traffic. The agents have no other way out.

**Act I: the developer asks, the platform delivers, policy corrects.**
- Terminal B: goose's first step is `load_skill`. When budget-ceiling denies
  size M, read the denial aloud: the agent gets the reason and a size that
  fits, and retries by itself.
- Gitea: two PRs labeled `risk/low`, `kind/claim`, `fulfilled/no-human`. Open
  one: the body has the cost, the risk, who must approve (nobody) and a trace
  link. The merge bot merged it after the dry-run.
- Grafana: Catalog requests, Policy corrections 1 (and the bar in Policy
  denials by policy), Fulfilled without a human 100%, Median time to usable
  capacity, Running cost per day. The orange markers on the time series are
  the policy corrections, the green ones merges without a human.
- The preview URL the agent reports
  (http://checkout-express-checkout.preview.localhost:30800).
- Optional, the trace of the request in Jaeger (service `platform-mcp`): every
  tool call with its verdict.
- Optional, if there is time: ask the agent for a database for team
  `payments`. team-binding denies it: the key says checkout.

**Act II: something breaks, an agent proposes, a human decides.**
- Grafana: Preview environments: ready turns red, Active alerts shows
  PreviewNotReady, a red Alerts marker, then a purple Rollback proposed marker.
- Gitea: CI's deploy PR (`agent/ci`, merged without a human), then the
  platform agent's PR "Revert <sha>…" with `risk/medium`, `kind/rollback`.
  The body names the change it suspects and why; the merge bot's comment says
  it waits for a human. Approve live (Files changed, Review, Approve).
- Argo CD, app `team-checkout`: the sync of the revert about 10 s later; the
  preview URL serves again.
- The point to say: the agent can read signals and open a PR. It cannot touch
  the cluster: no service-account token, a NetworkPolicy that only allows the
  gateway.

**Act III: the line improves itself, the platform team stays in charge.**
- Grafana: Preview environment utilization, last 7 days. Previews idle most
  of the time.
- `skills/improve-the-line/SKILL.md`: the optimizer's rules. It changes the
  catalog defaults, never a single request; it takes the cheapest alternative,
  but never scale-to-zero after less than 30 idle minutes (cold starts).
- Gitea: the optimizer's PR "Catalog defaults: …" with `risk/high`,
  `kind/composition`, the Projected effect table (2.56 to 0.71 EUR per unit,
  -72%) and a two-line diff in `catalog-defaults.yaml`. The merge bot waits
  for platform-team. Approve as `presenter`.

**Closing (30 s).** Gitea's commit history of `platform-gitops`: every action
of the day is a commit, with a trace behind it. Policy corrected the agent,
the merge bot let through what was cheap, humans approved what mattered.

## When something fails

| Symptom | Do |
| --- | --- |
| `make act1` says the LLM failed | Hosted key or network: `LLM_BACKEND=ollama`, `make llm`; Ollama: start the app |
| Agent stops or asks instead of acting | Interactive: answer "yes, go on". Else Ctrl-C, `make act1`, `make agent` |
| goose misbehaves | `AGENT=claude make agent`: Claude Code with the same tools, AGENTS.md and skill |
| Act II: no alert after 60 s | http://localhost:30090/alerts; then `make act2` again |
| Act II: no rollback PR | `kubectl -n factory-platform logs deploy/platform-agent`; `make act2` again (closes leftovers) |
| Act III: optimizer failed | `kubectl -n factory-platform logs -l app=optimizer`; `make act3` again |
| Act III: "backfilling" hangs or fails | `FORCE=1 agents/optimizer/seed/load.sh`, then `make act3` |
| A tool call says "rate limit exceeded" | An agent looped or a script burst; wait a minute (the bucket refills) |
| PR approved but not merged | Only `presenter` (platform-team) counts for high risk; the merge bot comments its reason on the PR |
| Argo CD lags behind Git | `make reset` (10 s) and the act again |
| Cluster broken | `make down && make up` (4 min, offline) |

Every `kubectl` above needs `export KUBECONFIG=$PWD/.state/kubeconfig`.

## Switching to the recordings

`make play ACT=1` (or 2, 3) replays the act in terminal A; pauses longer than
2 s are shortened. Then the screen recording `demo/fallback/acts.mov` for the
browser side. Say it plainly: this is the same demo, recorded this morning.
