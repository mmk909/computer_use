#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
IMAGE_NAME="${IMAGE_NAME:-session_manager}"
IMAGE_TAG="${IMAGE_TAG:-latest}"

echo "Building ${IMAGE_NAME}:${IMAGE_TAG} ..."
docker build --no-cache -t "${IMAGE_NAME}:${IMAGE_TAG}" "$SCRIPT_DIR/session_manager"
echo "Done: ${IMAGE_NAME}:${IMAGE_TAG}"
