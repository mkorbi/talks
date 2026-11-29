---
name: request-infrastructure
description: Get a Postgres database or a preview environment from the internal developer platform through its catalog tools. Use when a developer asks for a database, a preview or test environment, or other infrastructure.
license: Apache-2.0
metadata:
  owner: platform-team
  version: "1.0"
---

# Request infrastructure from the platform

The platform is the only way to get infrastructure. Its tools are
`catalog_request`, `env_status`, `catalog_list_products` and `factory_metrics`.
There is no shell, kubectl or Git access, and you do not need any: the
platform turns every allowed request into a pull request and merges it by
risk class.

## Steps

1. Take the requirements from the developer: product, size, branch. The
   project's AGENTS.md has the team, service, region and data class.
2. Request each product with `catalog_request`, one product per call, exactly
   as the developer asked, even when it looks over budget or against a rule.
   Policy decides, not you: the platform dry-runs every request against the
   live policies, creates nothing when it denies, and records the denial as
   demand the platform team can see.
3. A preview environment with its own database needs the database first:
   request the database, then the preview with `params.database` set to the
   database's name.
4. **denied**: the policy message says what fits and `suggestedParams` holds
   the corrected request. Call `catalog_request` again right away with
   `suggestedParams`, without asking the developer, then continue with the
   rest of the request. Tell the developer afterwards what changed and why.
5. **invalid**: fix the parameters as the message says and call again.
6. **allowed**: call `env_status` with the `claimId` and `waitForReadySeconds`
   60 until `phase` is `Ready`. A preview environment's URL is in the allowed
   answer and in `env_status`.
7. Finish with a short report: what you requested, what the platform
   answered, what changed and why, and the URL.

## Parameters

| Product | `params` |
| --- | --- |
| PostgresDatabase | `{"name": "<service>-db", "size": "XS\|S\|M\|L", "region": "eu\|us", "dataClass": "public\|internal\|confidential"}` |
| PreviewEnvironment | `{"service": "<service>", "branch": "<branch>", "region": "eu\|us", "database": "<database name>"}` |

`team` and a one-sentence `justification` go next to `params`, never inside.
