#!/usr/bin/env bash
# Print where everything is and whether it is healthy. --short: URLs only.
. "$(dirname "$0")/lib.sh"
load_creds

cat <<EOF
${C_B}Infrastructure Factory${C_0}
  Gitea         $GITEA_URL/$GITEA_ORG/$GITOPS_REPO   (login: $PRESENTER_USER, password in .state/credentials.env)
  Argo CD       $ARGOCD_URL   (read-only without login)
  Prometheus    http://localhost:$PROMETHEUS_PORT   Alertmanager http://localhost:$ALERTMANAGER_PORT
  Grafana       http://localhost:$GRAFANA_PORT/d/factory-floor   (Factory floor; admin password in .state/credentials.env)
  Traces        http://localhost:$TRACES_PORT   (Jaeger)
  agentgateway  http://localhost:$GATEWAY_PORT/mcp (MCP) and /v1 (LLM, model $(agent_model)); keys in .state/agent-keys.env
  kubectl       export KUBECONFIG="$KUBECONFIG"
EOF
[ "${1:-}" = "--short" ] && exit 0

echo
cluster_exists || { warn "cluster $CLUSTER_NAME is not running (make up)"; exit 0; }

printf '%sArgo CD applications%s\n' "$C_B" "$C_0"
kubectl -n argocd get applications -o custom-columns='NAME:.metadata.name,SYNC:.status.sync.status,HEALTH:.status.health.status,REVISION:.status.sync.revision' 2>/dev/null \
  | awk '{printf "  %-18s %-10s %-10s %.12s\n", $1, $2, $3, $4}'

echo
printf '%sPods not running%s\n' "$C_B" "$C_0"
bad=$(kubectl get pods -A --no-headers 2>/dev/null | awk '$4!="Running" && $4!="Completed"')
if [ -z "$bad" ]; then echo "  none"; else echo "$bad" | sed 's/^/  /'; fi

echo
printf '%sMemory%s\n' "$C_B" "$C_0"
docker stats --no-stream --format '  kind node {{.Name}}: {{.MemUsage}}' "$CLUSTER_NAME-control-plane"
