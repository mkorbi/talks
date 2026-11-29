#!/usr/bin/env bash
# Backfill the seeded utilization of agents/optimizer/seed/fleet.yaml into
# Prometheus: generate OpenMetrics on the host, build TSDB blocks with promtool
# in a short-lived Job next to Prometheus (its own memory, Prometheus' volume),
# and wait until Prometheus serves them. Skips the work while the seed still
# covers the 7-day window, so it reloads about once a day. Used by make up and
# make act3. FORCE=1 loads again anyway.
. "$(dirname "$0")/../../../bootstrap/lib.sh"
seed_dir="$ROOT/agents/optimizer/seed"
databases=$(grep -c 'environment:' "$seed_dir/fleet.yaml")

scalar() { # scalar <promql>: the single value, or -1
  curl -sS --get "http://localhost:$PROMETHEUS_PORT/api/v1/query" --data-urlencode "query=$1" \
    | jq -r '.data.result[0].value[1] // "-1"'
}
# Every database has at least 1700 of the 2016 five-minute samples of the last
# 7 days (the seed is at most about a day old). The values are a function of
# the absolute time, so an older load still tells the same story.
complete() {
  [ "$(scalar 'count(count_over_time(factory_utilization_ratio{source="seed"}[7d]) >= 1700)')" = "$databases" ]
}

if [ -z "${FORCE:-}" ] && complete; then ok "seeded utilization already in Prometheus ($databases databases, 7 days)"; exit 0; fi

log "backfilling 7 days of utilization for $databases preview databases into Prometheus"
om="$CACHE_DIR/seed-utilization.om"
uv run -q --project "$ROOT/mcp-platform" python "$seed_dir/generate.py" "$seed_dir/fleet.yaml" 7 >"$om"
gzip -9 -c "$om" >"$om.gz"

# The Job uses Prometheus' own image (promtool), user and volume. Running
# promtool inside the Prometheus container once got it killed at the
# container's memory limit and restarted Prometheus.
pod=$(kubectl -n observability get pod -l app.kubernetes.io/name=prometheus,app.kubernetes.io/component=server -o json \
  | jq '.items[0]')
image=$(jq -r '.spec.containers[] | select(.name == "prometheus-server") | .image' <<<"$pod")
claim=$(jq -r '.spec.volumes[] | select(.name == "storage-volume") | .persistentVolumeClaim.claimName' <<<"$pod")
security=$(jq -c '.spec.securityContext // {}' <<<"$pod")
job="seed-backfill-$(date +%s)"
kubectl -n observability create configmap "$job" --from-file=seed.om.gz="$om.gz" >/dev/null
jq -n --arg job "$job" --arg image "$image" --arg claim "$claim" --argjson sec "$security" '{
  apiVersion: "batch/v1", kind: "Job",
  metadata: {name: $job, namespace: "observability", labels: {app: "seed-backfill"}},
  spec: {backoffLimit: 0, ttlSecondsAfterFinished: 300, template: {
    metadata: {labels: {app: "seed-backfill"}},
    spec: {restartPolicy: "Never", securityContext: $sec, automountServiceAccountToken: false,
      containers: [{name: "promtool", image: $image, imagePullPolicy: "IfNotPresent",
        command: ["/bin/sh", "-c", "set -e; rm -rf /data/seed-import; mkdir /data/seed-import; gunzip -c /seed/seed.om.gz >/data/seed-import/seed.om; TMPDIR=/data/seed-import promtool tsdb create-blocks-from openmetrics --max-block-duration=24h /data/seed-import/seed.om /data >/dev/null; rm -rf /data/seed-import"],
        resources: {requests: {cpu: "50m", memory: "64Mi"}, limits: {memory: "512Mi"}},
        volumeMounts: [{name: "data", mountPath: "/data"}, {name: "seed", mountPath: "/seed"}]}],
      volumes: [{name: "data", persistentVolumeClaim: {claimName: $claim}},
                {name: "seed", configMap: {name: $job}}]}}}}' | kubectl apply -f - >/dev/null
finished() { [ -n "$(kubectl -n observability get job "$job" -o jsonpath='{.status.succeeded}{.status.failed}')" ]; }
retry 180 "backfill job $job" finished
succeeded=$(kubectl -n observability get job "$job" -o jsonpath='{.status.succeeded}')
[ "$succeeded" = 1 ] || { kubectl -n observability logs "job/$job" 2>&1 | tail -5 >&2; die "the backfill job failed"; }
kubectl -n observability delete configmap "$job" >/dev/null
# Prometheus picks up new blocks in its next compaction cycle (every minute).
retry 180 "Prometheus serving the seeded blocks" complete
ok "seeded utilization loaded: $(wc -l <"$om" | tr -d ' ') samples, $databases databases, 7 days"
