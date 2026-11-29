# checkout

The checkout service of team checkout: a small Go HTTP service with one
business endpoint (`/api/checkout`), Postgres for orders, Prometheus metrics
and OpenTelemetry traces.

## Facts for agents

- Team: `checkout`. Service name in the platform catalog: `checkout`.
- Region: `eu` (the team is EU-only). Data class: `internal`.
- The service's database is named `checkout-db`.
- Every branch has its own image, tagged with the branch name; a preview
  environment of a branch deploys that image.

## Infrastructure

Databases and preview environments come only from the internal developer
platform, through its tools. Load the `request-infrastructure` skill before
the first request. There is no kubectl and no Git access for infrastructure.

## Code

- Build and test: `go test ./...` and `docker build .` (the Dockerfile runs the
  tests). `FAULT=pool` builds the faulty image used in Act II.
- Keep `/healthz` and `/readyz` cheap: Kubernetes probes them every few seconds.
