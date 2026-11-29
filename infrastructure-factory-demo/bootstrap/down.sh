#!/usr/bin/env bash
# Delete the cluster. Keeps the offline cache (.cache/) and the user passwords
# (.state/credentials.env), so the next `make up` is offline and the presenter's
# saved browser login still works. Bot tokens die with Gitea and are removed.
. "$(dirname "$0")/lib.sh"

if cluster_exists; then
  log "deleting kind cluster $CLUSTER_NAME"
  kind delete cluster --name "$CLUSTER_NAME" --kubeconfig "$KUBECONFIG"
else
  ok "cluster $CLUSTER_NAME does not exist"
fi
rm -f "$TOKENS_FILE" "$KUBECONFIG"
ok "down"
