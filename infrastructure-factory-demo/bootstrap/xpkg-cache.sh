#!/usr/bin/env bash
# Pre-fill Crossplane's package cache in .cache/xpkg/, which kind mounts into the
# node and Crossplane uses as its cache volume. Crossplane resolves a package
# pinned by digest without asking the registry, and on a cache hit it never
# downloads, so installing functions works offline.
#
# A cache entry is the gzipped package.yaml of the package image, named
# FriendlyID(<source>, <digest>) as in crossplane-runtime pkg/xpkg/name.go.
. "$(dirname "$0")/lib.sh"

XPKG_CACHE="$CACHE_DIR/xpkg"
mkdir -p "$XPKG_CACHE"
chmod 777 "$XPKG_CACHE" # Crossplane runs as uid 65532 and writes here too.

# friendly_id <source> <digest>: truncate both, then reduce to a DNS label.
friendly_id() {
  local s="${1:0:50}-${2:0:12}" out="" i c
  for ((i = 0; i < ${#s}; i++)); do
    c="${s:i:1}"
    case "$c" in
      [a-z0-9]) out+="$c" ;;
      .|/|:|-) if (( i != 0 && i != 62 && i != ${#s} - 1 )); then out+="-"; fi ;;
    esac
    (( i == 62 )) && break
  done
  out="${out#"${out%%[!-]*}"}"; out="${out%"${out##*[!-]}"}"
  echo "$out"
}

# cache_package <package@sha256:digest> <runtime image with tag>
cache_package() {
  local pkg=$1 image=$2 source digest file cid
  source="${pkg%@*}"; digest="${pkg#*@}"
  file="$XPKG_CACHE/$(friendly_id "$source" "$digest").gz"
  if [ -f "$file" ]; then ok "$source (cached)"; return; fi
  docker image inspect "$image" >/dev/null 2>&1 || docker pull -q --platform "$PLATFORM" "$image" >/dev/null
  cid=$(docker create --platform "$PLATFORM" "$image")
  docker cp "$cid:/package.yaml" - | tar -xO | gzip -1 >"$file.tmp"
  docker rm "$cid" >/dev/null
  mv "$file.tmp" "$file"
  ok "$source -> .cache/xpkg/$(basename "$file")"
}

cache_package "$FUNCTION_GO_TEMPLATING_PACKAGE" \
  "xpkg.crossplane.io/crossplane-contrib/function-go-templating:$FUNCTION_GO_TEMPLATING_VERSION"
