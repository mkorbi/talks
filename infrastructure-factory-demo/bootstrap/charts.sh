#!/usr/bin/env bash
# The Helm charts the demo installs: "<chart> <repo-url> <version> <values-file>".
# Sourced by prepull.sh, list-images.sh and up.sh. Grows with each milestone.
# shellcheck disable=SC2034
CHARTS=(
  "argo-cd https://argoproj.github.io/argo-helm $ARGOCD_CHART_VERSION bootstrap/argocd/values.yaml"
  "traefik https://traefik.github.io/charts $TRAEFIK_CHART_VERSION bootstrap/traefik/values.yaml"
  "cloudnative-pg https://cloudnative-pg.github.io/charts $CNPG_CHART_VERSION bootstrap/cnpg/values.yaml"
  "crossplane https://charts.crossplane.io/stable $CROSSPLANE_CHART_VERSION bootstrap/crossplane/values.yaml"
  "kyverno https://kyverno.github.io/kyverno/ $KYVERNO_CHART_VERSION bootstrap/kyverno/values.yaml"
  "prometheus https://prometheus-community.github.io/helm-charts $PROMETHEUS_CHART_VERSION observability/prometheus-values.yaml"
  "opentelemetry-collector https://open-telemetry.github.io/opentelemetry-helm-charts $OTEL_COLLECTOR_CHART_VERSION observability/otel-collector-values.yaml"
  "grafana https://grafana-community.github.io/helm-charts $GRAFANA_CHART_VERSION observability/grafana-values.yaml"
)
