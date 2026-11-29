#!/usr/bin/env bash
# Import the prepulled image archive into the kind node's containerd, so no pod
# ever pulls from the internet. Also imports locally built demo images.
. "$(dirname "$0")/lib.sh"

cluster_exists || die "cluster $CLUSTER_NAME does not exist, run make up"
node="$CLUSTER_NAME-control-plane"

import_archive() { # import_archive <tar>
  # Direct ctr import with an explicit platform: works with Docker's containerd
  # image store, where multi-arch archives only carry the host platform.
  docker exec -i "$node" ctr --namespace=k8s.io images import \
    --platform "$PLATFORM" --digests --snapshotter=overlayfs - <"$1" >/dev/null
}

if [ "${1:-}" = "--built" ]; then
  # Only the locally built images, after make build.
  log "loading locally built images into kind"
  tmp="$CACHE_DIR/built-images.tar"
  # shellcheck disable=SC2046
  docker save --platform "$PLATFORM" -o "$tmp" $(cat "$CACHE_DIR/built-images.txt")
  import_archive "$tmp"
  rm -f "$tmp"
  ok "loaded $(wc -l <"$CACHE_DIR/built-images.txt" | tr -d ' ') images"
  exit 0
fi

if [ -f "$IMAGE_ARCHIVE" ]; then
  log "loading prepulled images into kind"
  start=$SECONDS
  import_archive "$IMAGE_ARCHIVE"
  ok "loaded $(du -h "$IMAGE_ARCHIVE" | cut -f1) in $((SECONDS - start))s"
else
  warn "no image archive, pods will pull from the internet (run make prepull)"
fi
