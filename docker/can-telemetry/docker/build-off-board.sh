#!/usr/bin/env bash
set -euo pipefail

# Cross-build linux/arm64 image on dev machine (x86 / Apple Silicon) for RK3568 deployment.
# Local test (amd64): PLATFORM=linux/amd64 ./build-off-board.sh
#
# Prerequisites (one-time, for arm64):
#   docker buildx create --name can-telemetry-builder --use 2>/dev/null || docker buildx use can-telemetry-builder
#   docker run --privileged --rm tonistiigi/binfmt --install all
#
# IMAGE_NAME / IMAGE_VERSION / PROJECT_NAME: image.conf рядом со скриптом (можно переопределить env).
#
# Результат в docker/:
#   <PROJECT_NAME>-<IMAGE_VERSION>-<date>.tar.gz          — образ (docker save | gzip)
#   CanTelemetryDockerApp-v<IMAGE_VERSION>-<date>.tar.gz  — deploy bundle для install-docker-from-tar.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
DOCKER_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
IMAGE_CONF="${SCRIPT_DIR}/image.conf"
SYSTEMD_UNIT="${SYSTEMD_UNIT:-can0-setup.service}"
SYSTEMD_BUNDLE_DIR="${SYSTEMD_BUNDLE_DIR:-systemd}"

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
PLATFORM="${PLATFORM:-linux/arm64}"
EXPORT_TAR_DEFAULT="${DOCKER_DIR}/${PROJECT_NAME}-${IMAGE_VERSION}-$(date +%Y%m%d).tar.gz"
BUNDLE_DIR_NAME="${BUNDLE_DIR_NAME:-CanTelemetryDockerApp}"
BUNDLE_TAR_DEFAULT="${DOCKER_DIR}/${BUNDLE_DIR_NAME}-v${IMAGE_VERSION}-$(date +%Y%m%d).tar.gz"
BUILDER_NAME="${BUILDER_NAME:-can-telemetry-builder}"

if [[ -n "${EXPORT_TAR:-}" ]]; then
  if [[ "${EXPORT_TAR}" = /* ]]; then
    EXPORT_TAR_PATH="${EXPORT_TAR}"
  else
    EXPORT_TAR_PATH="${DOCKER_DIR}/${EXPORT_TAR}"
  fi
else
  EXPORT_TAR_PATH="${EXPORT_TAR_DEFAULT}"
fi

if [[ -n "${BUNDLE_TAR:-}" ]]; then
  if [[ "${BUNDLE_TAR}" = /* ]]; then
    BUNDLE_TAR_PATH="${BUNDLE_TAR}"
  else
    BUNDLE_TAR_PATH="${DOCKER_DIR}/${BUNDLE_TAR}"
  fi
else
  BUNDLE_TAR_PATH="${BUNDLE_TAR_DEFAULT}"
fi

log() { printf '%s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "команда не найдена: $1"
}

# Для arm64 на не-arm хосте нужна эмуляция qemu через binfmt_misc.
ensure_binfmt() {
  [[ "${PLATFORM}" == "linux/arm64" ]] || return 0
  case "$(uname -m)" in
    aarch64 | arm64) return 0 ;;
  esac
  if [[ ! -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ]]; then
    die "эмуляция arm64 не зарегистрирована; выполните: docker run --privileged --rm tonistiigi/binfmt --install arm64"
  fi
}

ensure_buildx() {
  need_cmd docker
  if ! docker buildx version >/dev/null 2>&1; then
    die "docker buildx не найден; обновите Docker Engine"
  fi
  if ! docker buildx inspect "${BUILDER_NAME}" >/dev/null 2>&1; then
    log "Создаю buildx builder «${BUILDER_NAME}»…"
    docker buildx create --name "${BUILDER_NAME}" --use
  else
    docker buildx use "${BUILDER_NAME}"
  fi
  if ! docker buildx inspect --bootstrap >/dev/null 2>&1; then
    die "не удалось инициализировать buildx builder"
  fi
}

verify_image_arch() {
  local expected="${PLATFORM#*/}"
  local actual
  actual="$(docker image inspect -f '{{.Architecture}}' "${IMAGE_TAG}")"
  [[ "${actual}" == "${expected}" ]] || die "архитектура образа ${IMAGE_TAG}: ${actual}, ожидалась ${expected}"
  log "Архитектура образа: ${actual}"
}

build_deploy_bundle() {
  local src_project="${DOCKER_DIR}/${PROJECT_NAME}"
  local bundle_root="${DOCKER_DIR}/${BUNDLE_DIR_NAME}"
  local bundle_project="${bundle_root}/${PROJECT_NAME}"
  local image_basename
  image_basename="$(basename "${EXPORT_TAR_PATH}")"

  [[ -d "${src_project}" ]] || die "нет каталога: ${src_project}"
  [[ -f "${EXPORT_TAR_PATH}" ]] || die "архив образа не найден: ${EXPORT_TAR_PATH}"
  [[ -f "${DOCKER_DIR}/install-docker-from-tar.sh" ]] || die "нет install-docker-from-tar.sh в ${DOCKER_DIR}"
  [[ -f "${src_project}/docker/docker-compose.yml" ]] || die "нет production compose: ${src_project}/docker/docker-compose.yml"
  [[ -f "${IMAGE_CONF}" ]] || die "нет image.conf: ${IMAGE_CONF}"

  need_cmd rsync
  rm -rf "${bundle_root}"
  mkdir -p "${bundle_project}"

  log "Сборка deploy bundle в ${BUNDLE_TAR_PATH}…"
  rsync -a \
    --exclude 'docker/' \
    --exclude 'logs/' \
    --exclude 'data/' \
    --exclude 'install-to-opt.sh' \
    "${src_project}/" "${bundle_project}/"
  mkdir -p "${bundle_project}/logs" "${bundle_project}/data"
  rsync -a --exclude '.gitkeep' "${src_project}/data/" "${bundle_project}/data/"
  local unit_src="${PROJECT_ROOT}/${SYSTEMD_UNIT}"
  [[ -f "${unit_src}" ]] || die "нет unit: ${unit_src}"
  mkdir -p "${bundle_project}/${SYSTEMD_BUNDLE_DIR}"
  cp "${unit_src}" "${bundle_project}/${SYSTEMD_BUNDLE_DIR}/${SYSTEMD_UNIT}"
  cp "${src_project}/docker/docker-compose.yml" "${bundle_project}/docker-compose.yml"
  cp "${IMAGE_CONF}" "${bundle_project}/image.conf"
  ln -sfn image.conf "${bundle_project}/.env"
  cp "${EXPORT_TAR_PATH}" "${bundle_root}/${image_basename}"
  cp "${DOCKER_DIR}/install-docker-from-tar.sh" "${bundle_root}/"
  chmod +x "${bundle_root}/install-docker-from-tar.sh"
  [[ -f "${PROJECT_ROOT}/scripts/onewire-setup.sh" ]] || die "нет scripts/onewire-setup.sh"
  cp "${PROJECT_ROOT}/scripts/onewire-setup.sh" "${bundle_root}/onewire-setup.sh"
  chmod +x "${bundle_root}/onewire-setup.sh"

  tar -czf "${BUNDLE_TAR_PATH}" -C "${DOCKER_DIR}" "${BUNDLE_DIR_NAME}"
  rm -rf "${bundle_root}"

  log "Deploy bundle: ${BUNDLE_TAR_PATH}"
}

verify_bundle() {
  need_cmd tar
  local tmp
  tmp="$(mktemp -d)"
  # shellcheck disable=SC2064
  trap "rm -rf '${tmp}'" RETURN

  local root="${tmp}/${BUNDLE_DIR_NAME}"
  log "Проверка bundle ${BUNDLE_TAR_PATH}…"
  tar -xzf "${BUNDLE_TAR_PATH}" -C "${tmp}"
  [[ -d "${root}/${PROJECT_NAME}" ]] || die "bundle: нет ${PROJECT_NAME}/"
  [[ -f "${root}/${PROJECT_NAME}/docker-compose.yml" ]] || die "bundle: нет docker-compose.yml"
  [[ -f "${root}/${PROJECT_NAME}/image.conf" ]] || die "bundle: нет image.conf"
  [[ -e "${root}/${PROJECT_NAME}/.env" ]] || die "bundle: нет .env"
  [[ -f "${root}/${PROJECT_NAME}/etc/telemetry-provider.toml" ]] || die "bundle: нет etc/telemetry-provider.toml"
  [[ -f "${root}/${PROJECT_NAME}/${SYSTEMD_BUNDLE_DIR}/${SYSTEMD_UNIT}" ]] || die "bundle: нет ${SYSTEMD_BUNDLE_DIR}/${SYSTEMD_UNIT}"
  [[ -d "${root}/${PROJECT_NAME}/etc/decoders" ]] || die "bundle: нет etc/decoders/"
  [[ -f "${root}/install-docker-from-tar.sh" ]] || die "bundle: нет install-docker-from-tar.sh"
  [[ -f "${root}/onewire-setup.sh" ]] || die "bundle: нет onewire-setup.sh"
  local image_count
  image_count=$(find "${root}" -maxdepth 1 -name "${PROJECT_NAME}*.tar.gz" | wc -l)
  (( image_count >= 1 )) || die "bundle: нет архива образа ${PROJECT_NAME}*.tar.gz"
  log "Bundle OK (${BUNDLE_DIR_NAME}, образ, etc, image.conf, install script, onewire-setup.sh)"
}

cd "${PROJECT_ROOT}"
ensure_binfmt
ensure_buildx

log "Сборка ${IMAGE_TAG} (${PLATFORM})…"
docker buildx build \
  --platform "${PLATFORM}" \
  --no-cache \
  -f "docker/${PROJECT_NAME}/docker/Dockerfile" \
  -t "${IMAGE_TAG}" \
  --load \
  .

verify_image_arch

log "Экспорт образа в ${EXPORT_TAR_PATH}…"
mkdir -p "${DOCKER_DIR}"
docker save "${IMAGE_TAG}" | gzip > "${EXPORT_TAR_PATH}"

log "Готово: ${EXPORT_TAR_PATH}"
build_deploy_bundle
verify_bundle
