#\!/usr/bin/env bash
set -euo pipefail

IMAGE_NAME="${1:-computer_use}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOCKERFILE_DIR="$SCRIPT_DIR/computer-use-demo"

echo "Building Docker image: $IMAGE_NAME"
echo "Docker context: $DOCKERFILE_DIR"

docker build -t "$IMAGE_NAME" "$DOCKERFILE_DIR"
