#!/usr/bin/env bash
set -euo pipefail

# RK3568 / Ubuntu 20.04 friendly build path (сборка на самой плате):
# disable BuildKit/buildx and use classic docker builder.
# Для cross-build на x86 и deploy bundle используйте build-off-board.sh.
#
# IMAGE_NAME / IMAGE_VERSION: image.conf рядом со скриптом (можно переопределить env).
export DOCKER_BUILDKIT=0
export COMPOSE_DOCKER_CLI_BUILD=0

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
IMAGE_CONF="${SCRIPT_DIR}/image.conf"

[[ -f "${IMAGE_CONF}" ]] || { printf 'ERROR: нет %s\n' "${IMAGE_CONF}" >&2; exit 1; }
# shellcheck source=image.conf
set -a
# shellcheck disable=SC1090
source "${IMAGE_CONF}"
set +a

: "${IMAGE_NAME:?IMAGE_NAME не задан в image.conf}"
: "${IMAGE_VERSION:?IMAGE_VERSION не задан в image.conf}"

PROJECT_NAME="${PROJECT_NAME:-${IMAGE_NAME}}"
IMAGE_TAG="${IMAGE_TAG:-${IMAGE_NAME}:${IMAGE_VERSION}}"

cd "${PROJECT_ROOT}"
docker build --no-cache -f "docker/${PROJECT_NAME}/docker/Dockerfile" -t "${IMAGE_TAG}" .

echo "Built ${IMAGE_TAG}"
echo "Export: docker save ${IMAGE_TAG} | gzip > ${PROJECT_NAME}-${IMAGE_VERSION}-\$(date +%Y%m%d).tar.gz"
