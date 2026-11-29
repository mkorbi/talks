#!/usr/bin/env bash
# Create the kind cluster and install the platform. Idempotent: running it on an
# existing cluster converges to the pinned state.
. "$(dirname "$0")/lib.sh"
start=$SECONDS

"$ROOT/bootstrap/tools.sh"
load_creds

XPKG_CACHE="$CACHE_DIR/xpkg"
mkdir -p "$XPKG_CACHE" && chmod 777 "$XPKG_CACHE"

# --- cluster
node="$CLUSTER_NAME-control-plane"
if cluster_exists; then
  ok "cluster $CLUSTER_NAME exists"
  docker inspect "$node" --format '{{range .Mounts}}{{.Destination}} {{end}}' | grep -q /var/factory/xpkg-cache \
    || die "cluster $CLUSTER_NAME predates the package cache mount: run make down && make up"
  kind export kubeconfig --name "$CLUSTER_NAME" --kubeconfig "$KUBECONFIG" >/dev/null 2>&1
else
  log "creating kind cluster $CLUSTER_NAME ($KIND_NODE_IMAGE)"
  sed "s|__XPKG_CACHE__|$XPKG_CACHE|" "$ROOT/bootstrap/kind-config.yaml" >"$STATE_DIR/kind-config.yaml"
  kind create cluster --name "$CLUSTER_NAME" --image "$KIND_NODE_IMAGE" \
    --config "$STATE_DIR/kind-config.yaml" --kubeconfig "$KUBECONFIG" --wait 120s
  "$ROOT/bootstrap/load-images.sh"
fi

# --- Gitea
log "installing Gitea"
kubectl create namespace gitea --dry-run=client -o yaml | kubectl apply -f - >/dev/null
if ! kubectl -n gitea get secret gitea-secrets >/dev/null 2>&1; then
  kubectl -n gitea create secret generic gitea-secrets \
    --from-literal=secret-key="$(openssl rand -hex 32)" \
    --from-literal=internal-token="$(openssl rand -hex 48)" >/dev/null
fi
sed "s|GITEA_IMAGE|$GITEA_IMAGE|" "$ROOT/bootstrap/gitea/gitea.yaml" | kubectl apply -f - >/dev/null
kubectl -n gitea rollout status deploy/gitea --timeout=180s >/dev/null
ok "Gitea $GITEA_IMAGE"
"$ROOT/bootstrap/gitea/seed.sh"
load_tokens

# --- platform components the catalog builds on
log "installing Traefik, CloudNativePG, Crossplane and Kyverno"
helm_install traefik traefik https://traefik.github.io/charts traefik "$TRAEFIK_CHART_VERSION" \
  -f "$ROOT/bootstrap/traefik/values.yaml"
ok "Traefik (preview URLs on :$PREVIEW_PORT)"
helm_install cnpg cnpg-system https://cloudnative-pg.github.io/charts cloudnative-pg "$CNPG_CHART_VERSION" \
  -f "$ROOT/bootstrap/cnpg/values.yaml"
ok "CloudNativePG"
kubectl create namespace crossplane-system --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl apply -f "$ROOT/bootstrap/crossplane/package-cache.yaml" >/dev/null
helm_install crossplane crossplane-system https://charts.crossplane.io/stable crossplane "$CROSSPLANE_CHART_VERSION" \
  -f "$ROOT/bootstrap/crossplane/values.yaml"
ok "Crossplane $CROSSPLANE_CHART_VERSION"
helm_install kyverno kyverno https://kyverno.github.io/kyverno/ kyverno "$KYVERNO_CHART_VERSION" \
  -f "$ROOT/bootstrap/kyverno/values.yaml"
ok "Kyverno (admission controller only)"

# --- observability: metrics, alerts, traces
log "installing Prometheus, Alertmanager, OpenTelemetry Collector and Jaeger"
helm_install prometheus observability https://prometheus-community.github.io/helm-charts prometheus \
  "$PROMETHEUS_CHART_VERSION" -f "$ROOT/observability/prometheus-values.yaml"
ok "Prometheus on :$PROMETHEUS_PORT, Alertmanager on :$ALERTMANAGER_PORT"
helm_install otel observability https://open-telemetry.github.io/opentelemetry-helm-charts opentelemetry-collector \
  "$OTEL_COLLECTOR_CHART_VERSION" -f "$ROOT/observability/otel-collector-values.yaml" \
  --set fullnameOverride=opentelemetry-collector
sed "s|JAEGER_IMAGE|$JAEGER_IMAGE|" "$ROOT/observability/jaeger.yaml" | kubectl apply -f - >/dev/null
kubectl -n observability rollout status deploy/jaeger --timeout=120s >/dev/null
ok "OpenTelemetry Collector -> Jaeger (trace UI on :$TRACES_PORT)"
kubectl -n observability create secret generic grafana-admin --from-literal=admin-user=admin \
  --from-literal=admin-password="$GRAFANA_ADMIN_PASSWORD" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl -n observability create configmap grafana-dashboards --from-file="$ROOT/observability/dashboards" \
  --dry-run=client -o yaml | kubectl apply --server-side --force-conflicts -f - >/dev/null
helm_install grafana observability https://grafana-community.github.io/helm-charts grafana \
  "$GRAFANA_CHART_VERSION" -f "$ROOT/observability/grafana-values.yaml"
ok "Grafana on :$GRAFANA_PORT (dashboard Factory floor)"

# --- platform services: MCP server, merge bot, agentgateway
log "deploying the platform services"
"$ROOT/bootstrap/platform-services.sh"

# --- Argo CD
log "installing Argo CD $ARGOCD_VERSION"
helm_install argocd argocd https://argoproj.github.io/argo-helm argo-cd "$ARGOCD_CHART_VERSION" \
  -f "$ROOT/bootstrap/argocd/values.yaml"
ok "Argo CD"

kubectl apply -f "$ROOT/gitops/apps/root.yaml" >/dev/null

head="$(gitops_head)"
log "waiting for Argo CD to sync platform-gitops@${head:0:12}"
for app in platform-root platform-config team-checkout; do
  retry 300 "Argo CD app $app" kubectl -n argocd get application "$app"
  retry 300 "Argo CD app $app Synced/Healthy at ${head:0:12}" app_at_head "$app" "$head"
  ok "$app $(app_state "$app")"
done

log "waiting for the catalog"
retry 180 "function-go-templating healthy" kubectl wait function.pkg.crossplane.io/function-go-templating \
  --for=condition=Healthy --timeout=5s
ok "function-go-templating"
for xrd in postgresdatabases previewenvironments; do
  retry 120 "XRD $xrd established" kubectl wait "compositeresourcedefinition/$xrd.catalog.factory.demo" \
    --for=condition=Established --timeout=5s
  ok "product $xrd"
done

log "waiting for the guardrails"
for pol in validatingpolicy/budget-ceiling validatingpolicy/region-eu-only mutatingpolicy/risk-class; do
  # Kyverno reports readiness in status.conditionStatus.ready, not as a condition.
  retry 120 "$pol ready" kubectl wait "$pol" --for=jsonpath='{.status.conditionStatus.ready}'=true --timeout=5s
  ok "policy ${pol#*/}"
done

if curl -sf "$OLLAMA_URL/api/show" -d "{\"model\": \"$OLLAMA_SERVED_MODEL\"}" >/dev/null 2>&1; then
  ok "local fallback model $OLLAMA_SERVED_MODEL in Ollama"
else
  warn "local fallback model $OLLAMA_SERVED_MODEL missing or Ollama not running: run make prepull (needed offline)"
fi

log "loading the seeded utilization history (Act III)"
"$ROOT/agents/optimizer/seed/load.sh"

ok "platform up in $((SECONDS - start))s"
echo
"$ROOT/bootstrap/status.sh" --short
