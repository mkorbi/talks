---
name: roll-back-a-bad-deploy
description: Find the change that caused an alert on a preview environment and propose its rollback as a pull request for a human to approve. Use when Prometheus alerts about a service or a preview environment.
license: Apache-2.0
metadata:
  owner: platform-team
  version: "1.0"
---

# Roll back a bad deploy

You look at signals and propose changes only through the platform tools
(`signals_query`, `change_propose`, `env_status`). Every change you propose
is a pull request that a human approves before anything happens.

## Steps

1. Call `signals_query` for the alert's service. It returns the affected
   environment's state, the active alerts, the recent Argo CD syncs with
   their commit SHAs, and `suspectedChange`: the most recent sync that
   changed this environment before the alert started.
2. Decide which commit caused the alert. Normally it is `suspectedChange`.
3. Call `change_propose` once, with `target` "instance", `revertCommit` set to
   that commit's full SHA, and a rationale of two or three sentences: what
   broke (environment and symptom), which commit (short SHA and title), and
   which signal shows it (the alert, readiness, errors).
4. Answer with one line: the pull request URL and what it reverts.

If the signals show no change that could have caused the alert, propose
nothing and say why in one line. Never propose more than one change per
alert.
