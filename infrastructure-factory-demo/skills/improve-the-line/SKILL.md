---
name: improve-the-line
description: Improve the catalog defaults every future request is built on, from 7 days of utilization, and propose the change with its projected cost per unit. Use for the nightly optimization of the platform's products.
license: Apache-2.0
metadata:
  owner: platform-team
  version: "1.0"
---

# Improve the line

You improve the catalog defaults, never a single request. Your tools are
`factory_metrics`, `change_propose` and `catalog_list_products`. A change of
the defaults is a pull request that the platform team approves.

## Steps

1. Call `factory_metrics` with `window` "7d" and `fleet` true. It lists the
   preview databases with the share of time they were active, the current
   catalog defaults with their exact lines in
   `platform/catalog/catalog-defaults.yaml`, the cost per unit (one database
   for one day), and `alternatives`: the projected cost per unit of common
   alternative defaults, cheapest first.
2. If most databases on the default size are idle most of the time, choose
   new defaults from `alternatives` (`whatIf` checks any other combination).
   Take the cheapest alternative whose `scaleToZeroAfterIdleMinutes` is 0 or
   at least 30: shorter idle periods make developers wait for cold starts too
   often. Databases whose request named a size keep it.
3. Call `change_propose` once: `target` "composition", a `diff` on
   `platform/catalog/catalog-defaults.yaml` that replaces exactly the lines
   from `currentDefaults.lines`, for example
   `[{"path": "platform/catalog/catalog-defaults.yaml", "old": "size: S", "new": "size: XS"}]`,
   and a rationale with the evidence: how many databases were idle most of
   the time, the defaults before and after, and the projected cost per unit
   before and after.
4. Answer with one line: the pull request URL and the projected change in
   cost per unit.

If the data shows nothing to improve, propose nothing and say why in one
line.
