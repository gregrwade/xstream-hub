#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

IMAGE="${1:-${DOCKER_REPO:-gregrw/xstream-util}}"
VERSION_FILE="$SCRIPT_DIR/VERSION"

if [[ -f "$VERSION_FILE" ]]; then
  CURRENT_VERSION="$(tr -d '[:space:]' < "$VERSION_FILE")"
else
  CURRENT_VERSION="1.0.0"
fi

IFS='.' read -r MAJOR MINOR PATCH <<< "$CURRENT_VERSION"
if [[ -z "${MAJOR:-}" || -z "${MINOR:-}" || -z "${PATCH:-}" ]]; then
  echo "Error: Invalid VERSION format '$CURRENT_VERSION' (expected MAJOR.MINOR.PATCH)" >&2
  exit 1
fi

NEXT_VERSION="${MAJOR}.${MINOR}.$((PATCH + 1))"

cleanup() {
  if [[ "${DEPLOYED:-0}" != "1" ]]; then
    printf '%s\n' "$CURRENT_VERSION" > "$VERSION_FILE"
  fi
}
trap cleanup EXIT

printf '%s\n' "$NEXT_VERSION" > "$VERSION_FILE"

echo "Building ${IMAGE}:${NEXT_VERSION} and ${IMAGE}:latest ..."
docker build \
  -t "${IMAGE}:${NEXT_VERSION}" \
  -t "${IMAGE}:latest" \
  .

echo "Pushing ${IMAGE}:${NEXT_VERSION} ..."
docker push "${IMAGE}:${NEXT_VERSION}"

echo "Pushing ${IMAGE}:latest ..."
docker push "${IMAGE}:latest"

DEPLOYED=1
echo "Deployed ${IMAGE}:${NEXT_VERSION} and ${IMAGE}:latest (VERSION updated to ${NEXT_VERSION})."
