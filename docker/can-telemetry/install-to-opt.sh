#!/usr/bin/env bash
set -euo pipefail

# Установка из клона репозитория в /opt/<PROJECT_NAME> (та же раскладка, что у deploy bundle):
#   etc/, docker-compose.yml, image.conf, .env — обновляются из репозитория;
#   logs/ — не трогается; data/ — добавляются только отсутствующие файлы.

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run as root: sudo $0"
  exit 1
fi

BUNDLE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE_CONF="${BUNDLE_DIR}/docker/image.conf"
OWNER_UID=1000
OWNER_GID=1000

[[ -f "${IMAGE_CONF}" ]] || { echo "ERROR: нет ${IMAGE_CONF}" >&2; exit 1; }
set -a
# shellcheck disable=SC1090
source "${IMAGE_CONF}"
set +a
PROJECT_NAME="${PROJECT_NAME:-${IMAGE_NAME}}"
DEST="/opt/${PROJECT_NAME}"

command -v rsync >/dev/null 2>&1 || { echo "ERROR: rsync не найден" >&2; exit 1; }

install -d -m 0755 "${DEST}" "${DEST}/etc" "${DEST}/logs" "${DEST}/data"

rsync -a --delete "${BUNDLE_DIR}/etc/" "${DEST}/etc/"
rsync -a --ignore-existing --exclude '.gitkeep' "${BUNDLE_DIR}/data/" "${DEST}/data/"
cp "${BUNDLE_DIR}/docker/docker-compose.yml" "${DEST}/docker-compose.yml"
cp "${IMAGE_CONF}" "${DEST}/image.conf"
ln -sfn image.conf "${DEST}/.env"

chown -R "${OWNER_UID}:${OWNER_GID}" "${DEST}"

echo "Installed ${IMAGE_NAME}:${IMAGE_VERSION} bundle to ${DEST} (owner ${OWNER_UID}:${OWNER_GID})"
echo "  etc:  ${DEST}/etc (обновлён)"
echo "  logs: ${DEST}/logs (сохранён)"
echo "  data: ${DEST}/data (существующие файлы сохранены)"
