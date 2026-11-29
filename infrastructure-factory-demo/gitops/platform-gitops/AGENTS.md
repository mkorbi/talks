# platform-gitops

The desired state of the Infrastructure Factory. Argo CD applies `main` to the
cluster; nothing reaches the cluster any other way.

## Rules for agents

- Never push or merge. Every change is a pull request that the platform MCP
  server opens for you (`catalog.request`, `change.propose`). The merge bot
  merges by risk class: low without a human, medium after a human approved,
  high and every change under `platform/` after the platform team approved.
- Each key acts for one team. Only change what belongs to your team, unless
  you are a platform-wide agent.

## Layout

| Path | What | Changed by |
| --- | --- | --- |
| `teams/<team>/<kind>-<name>.yaml` | A team's catalog requests, one per file | `catalog.request`; `change.propose` with target `instance` |
| `platform/catalog/` | The line: products, sizes, prices, defaults (`catalog-defaults.yaml`) | `change.propose` with target `composition` |
| `platform/policies/` | Guardrails (Kyverno) | People of the platform team only |
| `platform/teams/` | Team namespaces and budgets | People of the platform team only |
| `apps/` | Argo CD applications | People of the platform team only |

## Pull requests

- A rollback reverts the commit that caused the problem. Its rationale names
  the symptom, the commit (short SHA and title) and the signal that shows it.
- A change of the line carries its evidence: utilization, the defaults
  before and after, and the projected cost per unit.
