#!/usr/bin/env bash
set -euo pipefail

# Remote paths (edit here if your board layout differs).
REMOTE_DEPLOY_DIR="/tmp/can-telemetry-deploy"
REMOTE_SSH_PORT_DEFAULT=22
BUNDLE_DIR_NAME="${BUNDLE_DIR_NAME:-CanTelemetryDockerApp}"
SYSTEMD_UNIT="${SYSTEMD_UNIT:-can0-setup.service}"
SYSTEMD_UNIT_DIR="${SYSTEMD_UNIT_DIR:-/etc/systemd/system}"
SYSTEMD_BUNDLE_DIR="${SYSTEMD_BUNDLE_DIR:-systemd}"
NATIVE_APP_UNIT="${NATIVE_APP_UNIT:-can-telemetry.service}"

usage() {
  cat <<EOF
Usage: install-remote.sh [--build] [--bundle FILE] <user> <host> [port]

Install CAN Telemetry Docker stack on a remote RK3568 host via SSH:
  - take the newest docker/${BUNDLE_DIR_NAME}-*.tar.gz (cross-built arm64 bundle)
  - copy it to the board and run install-docker-from-tar.sh --copy-to-opt --enable-service
    (docker load, /opt/<PROJECT_NAME>, docker compose up, enable ${SYSTEMD_UNIT})
  - disable native ${NATIVE_APP_UNIT}

Options:
  --build          Run build-off-board.sh before deploy.
  --bundle FILE    Explicit bundle path (default: newest in docker/).

Environment:
  SSH_OPTS   extra ssh/scp options (e.g. "-i ~/.ssh/id_rsa")

Example:
  ./docker/install-remote.sh teamhd 192.168.1.50
  ./docker/install-remote.sh --build teamhd 192.168.1.50 2222
EOF
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

do_build=0
bundle=""
positional=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    -h | --help)
      usage
      exit 0
      ;;
    --build)
      do_build=1
      shift
      ;;
    --bundle)
      [[ -n "${2:-}" ]] || { echo "ERROR: ожидается путь после --bundle" >&2; exit 1; }
      bundle="$2"
      shift 2
      ;;
    -*)
      echo "ERROR: неизвестный параметр: $1" >&2
      exit 1
      ;;
    *)
      positional+=("$1")
      shift
      ;;
  esac
done

if [[ ${#positional[@]} -lt 2 || ${#positional[@]} -gt 3 ]]; then
  usage
  exit 1
fi

REMOTE_USER="${positional[0]}"
REMOTE_HOST="${positional[1]}"
REMOTE_PORT="${positional[2]:-${REMOTE_SSH_PORT_DEFAULT}}"

ssh_opts=()
if [[ -n "${SSH_OPTS:-}" ]]; then
  read -r -a ssh_opts <<< "${SSH_OPTS}"
fi
SSH_BASE=(ssh -p "${REMOTE_PORT}" "${ssh_opts[@]}" "${REMOTE_USER}@${REMOTE_HOST}")
SCP_BASE=(scp -P "${REMOTE_PORT}" "${ssh_opts[@]}")

if (( do_build )); then
  echo "==> Cross-build arm64 image and bundle"
  "${SCRIPT_DIR}/can-telemetry/docker/build-off-board.sh"
fi

if [[ -z "${bundle}" ]]; then
  bundle="$(ls -t "${SCRIPT_DIR}/${BUNDLE_DIR_NAME}"-*.tar.gz 2>/dev/null | head -n 1 || true)"
  [[ -n "${bundle}" ]] || {
    echo "ERROR: нет ${BUNDLE_DIR_NAME}-*.tar.gz в ${SCRIPT_DIR}; запустите с --build" >&2
    exit 1
  }
fi
[[ -f "${bundle}" ]] || { echo "ERROR: bundle не найден: ${bundle}" >&2; exit 1; }
bundle_name="$(basename "${bundle}")"

echo "==> Remote: ${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_PORT}"
echo "    bundle:     ${bundle}"
echo "    deploy dir: ${REMOTE_DEPLOY_DIR}"

echo "==> Upload bundle"
"${SSH_BASE[@]}" "rm -rf '${REMOTE_DEPLOY_DIR}' && mkdir -p '${REMOTE_DEPLOY_DIR}'"
"${SCP_BASE[@]}" "${bundle}" "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_DEPLOY_DIR}/${bundle_name}"

echo "==> Disable native ${NATIVE_APP_UNIT} (keep ${SYSTEMD_UNIT})"
"${SSH_BASE[@]}" "sudo systemctl disable --now '${NATIVE_APP_UNIT}' 2>/dev/null || true"

echo "==> Install image and start stack"
"${SSH_BASE[@]}" "cd '${REMOTE_DEPLOY_DIR}' && tar -xzf '${bundle_name}' && cd '${BUNDLE_DIR_NAME}' && sudo SYSTEMD_UNIT='${SYSTEMD_UNIT}' SYSTEMD_UNIT_DIR='${SYSTEMD_UNIT_DIR}' SYSTEMD_BUNDLE_DIR='${SYSTEMD_BUNDLE_DIR}' ./install-docker-from-tar.sh --copy-to-opt --enable-service"

echo "==> Remote status"
"${SSH_BASE[@]}" "docker ps --filter name=can-telemetry || true"
"${SSH_BASE[@]}" "sleep 5; curl -sf 'http://127.0.0.1:7080/api/ping' || echo 'API ping not ready yet'"

echo "Done."
