#!/usr/bin/env bash
# Fill the offline cache: Helm charts into .cache/charts, every image from
# bootstrap/images.txt into the local Docker engine, and one image archive that
# `make up` loads into kind. After this, `make up` needs no network.
. "$(dirname "$0")/lib.sh"
. "$ROOT/bootstrap/charts.sh"

"$ROOT/bootstrap/tools.sh"

log "vendoring Helm charts"
for entry in "${CHARTS[@]}"; do
  read -r chart repo version _ <<<"$entry"
  tgz="$CHART_DIR/$chart-$version.tgz"
  if [ -f "$tgz" ]; then ok "$chart $version (cached)"; continue; fi
  helm pull "$chart" --repo "$repo" --version "$version" --destination "$CHART_DIR" >/dev/null
  ok "$chart $version"
done

log "pulling images for $PLATFORM"
cluster_images=()
while read -r line; do
  case "$line" in ''|'#'*) continue ;; esac
  case "$line" in
    built:*) continue ;;  # built below, with content-hash tags
    host:*) line="${line#host: }"; host_only=true ;;
    *) host_only=false ;;
  esac
  if docker image inspect "$line" >/dev/null 2>&1; then ok "$line (cached)"
  else docker pull -q --platform "$PLATFORM" "$line" >/dev/null && ok "$line"; fi
  $host_only || cluster_images+=("$line")
done <"$ROOT/bootstrap/images.txt"

log "local fallback model in Ollama"
"$ROOT/bootstrap/ollama-model.sh"

log "installing the host-side Python environment (mcp-platform/.venv)"
uv sync -q --project "$ROOT/mcp-platform"
ok "mcp-platform/.venv"

"$ROOT/bootstrap/build-images.sh"
while read -r ref; do cluster_images+=("$ref"); done <"$CACHE_DIR/built-images.txt"

log "filling Crossplane's package cache"
"$ROOT/bootstrap/xpkg-cache.sh"

log "writing image archive for kind ($((${#cluster_images[@]})) images)"
docker save --platform "$PLATFORM" -o "$IMAGE_ARCHIVE.tmp" "${cluster_images[@]}"
mv "$IMAGE_ARCHIVE.tmp" "$IMAGE_ARCHIVE"
ok "$(du -h "$IMAGE_ARCHIVE" | cut -f1) in .cache/images.tar"

if cluster_exists; then "$ROOT/bootstrap/load-images.sh"; fi
