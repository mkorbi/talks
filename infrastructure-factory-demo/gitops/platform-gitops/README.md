# platform-gitops

The single source of truth of the Infrastructure Factory. Argo CD syncs this
repository into the cluster. Nobody, human or agent, changes the cluster any
other way.

| Path | Owner | What lives here |
| --- | --- | --- |
| `apps/` | platform team | Argo CD applications (app of apps) |
| `platform/` | platform team | Shared namespaces |
| `platform/teams/` | platform team | One file per team: namespace, EU-only label, daily budget |
| `platform/policies/` | platform team | Kyverno guardrails: budget-ceiling, region-eu-only, risk-class |
| `platform/catalog/` | platform team | Product contracts (XRDs), compositions, `catalog-defaults` (the line) |
| `teams/<team>/` | the team, through the catalog | One file per catalog request |

Every change arrives as a pull request. The merge bot merges low-risk requests
on its own, waits for a human on medium risk, and for the `platform-team` on
high risk and on any change to the catalog defaults.
