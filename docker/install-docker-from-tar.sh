#!/usr/bin/env bash
# Развёртывание из каталога, где лежат подкаталог <PROJECT_NAME>/ и архив <PROJECT_NAME>*.tar.gz
# — загрузка образа (docker load), остановка/удаление контейнера при обновлении, запуск compose.
# Опционально: копирование проекта → /opt/<PROJECT_NAME>.
#
# Имя/версия: image.conf (IMAGE_NAME, IMAGE_VERSION, PROJECT_NAME, CONTAINER_NAME).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_REL_PATH="${COMPOSE_REL_PATH:-}"
SYSTEMD_UNIT="${SYSTEMD_UNIT:-can0-setup.service}"
SYSTEMD_UNIT_DIR="${SYSTEMD_UNIT_DIR:-/etc/systemd/system}"
SYSTEMD_BUNDLE_DIR="${SYSTEMD_BUNDLE_DIR:-systemd}"

log() { printf '%s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "команда не найдена: $1"
}

# Ищет image.conf: рядом с проектом в DEPLOY_DIR, иначе путь репозитория относительно скрипта.
find_image_conf() {
  local deploy_dir="$1"
  local candidate

  if [[ -n "${IMAGE_CONF:-}" ]]; then
    [[ -f "${IMAGE_CONF}" ]] || die "IMAGE_CONF не найден: ${IMAGE_CONF}"
    printf '%s' "${IMAGE_CONF}"
    return
  fi

  shopt -s nullglob
  local -a found=( "${deploy_dir}"/*/image.conf )
  shopt -u nullglob
  if ((${#found[@]} == 1)); then
    printf '%s' "${found[0]}"
    return
  fi
  if ((${#found[@]} > 1)); then
    die "несколько image.conf в ${deploy_dir}/*/ — задайте IMAGE_CONF="
  fi

  for candidate in \
    "${SCRIPT_DIR}/can-telemetry/docker/image.conf" \
    "${SCRIPT_DIR}/../docker/can-telemetry/docker/image.conf"
  do
    if [[ -f "${candidate}" ]]; then
      printf '%s' "${candidate}"
      return
    fi
  done

  die "не найден image.conf (положите его в <проект>/image.conf или задайте IMAGE_CONF=)"
}

load_image_conf() {
  local conf="$1"
  # shellcheck disable=SC1090
  set -a
  source "${conf}"
  set +a
  : "${IMAGE_NAME:?IMAGE_NAME не задан в ${conf}}"
  : "${IMAGE_VERSION:?IMAGE_VERSION не задан в ${conf}}"
  PROJECT_NAME="${PROJECT_NAME:-${IMAGE_NAME}}"
  OPT_TARGET="/opt/${PROJECT_NAME}"
  DEFAULT_CONTAINER_NAME="${CONTAINER_NAME:-${IMAGE_NAME}}"
  IMAGE_TAG="${IMAGE_TAG:-${IMAGE_NAME}:${IMAGE_VERSION}}"
  log "image.conf: ${conf} → ${IMAGE_NAME}:${IMAGE_VERSION}"
}

usage() {
  cat <<EOF
Usage: install-docker-from-tar.sh [options] [DEPLOY_DIR]

  DEPLOY_DIR — каталог с <PROJECT_NAME>/ и <PROJECT_NAME>*.tar.gz (по умолчанию: текущий).
  Имя/версия образа: image.conf (IMAGE_NAME, IMAGE_VERSION, PROJECT_NAME).

Options:
  --copy-to-opt       Скопировать проект в /opt/<PROJECT_NAME> (нужен root).
                      Обновляет etc/, compose, image.conf из пакета.
                      logs/ в целевом каталоге не трогается; в data/ добавляются
                      только отсутствующие файлы, существующие не перезаписываются.
  --no-up             Только docker load (и опционально --copy-to-opt), без запуска.
  --enable-service    После --copy-to-opt: установить ${SYSTEMD_UNIT} и включить на хосте.
  --tar FILE          Явный путь к .tar.gz; иначе ищется <PROJECT_NAME>*.tar.gz в DEPLOY_DIR.
  -h, --help          Справка.

Переменные окружения:
  TAR_FILE            То же, что --tar.
  IMAGE_CONF          Явный путь к image.conf.
  CONTAINER_NAME      Имя контейнера (по умолчанию: из image.conf, иначе IMAGE_NAME).
  COMPOSE_REL_PATH    Путь к compose от корня проекта (по умолчанию: авто).
  IMAGE_TAG           Переопределить тег образа после чтения image.conf.

Несколько файлов <PROJECT_NAME>*.tar.gz: берётся самый новый по дате модификации.
EOF
}

pick_newest_tar() {
  local -n __arr=$1
  local newest="" mt=-1 t
  [[ ${#__arr[@]} -gt 0 ]] || return 1
  for f in "${__arr[@]}"; do
    if [[ ! -f "$f" ]]; then
      continue
    fi
    t=$(stat -c %Y "$f" 2>/dev/null || stat -f %m "$f" 2>/dev/null || echo 0)
    if (( t > mt )); then
      mt=$t
      newest=$f
    fi
  done
  [[ -n "$newest" ]] || return 1
  printf '%s' "$newest"
}

resolve_tar_path() {
  local dir="$1"
  if [[ -n "${TAR_FILE:-}" ]]; then
    [[ -f "$TAR_FILE" ]] || die "файл не найден: $TAR_FILE"
    realpath -s "$TAR_FILE" 2>/dev/null || readlink -f "$TAR_FILE" 2>/dev/null || printf '%s' "$TAR_FILE"
    return
  fi
  local -a candidates=()
  shopt -s nullglob
  candidates=( "${dir}/${PROJECT_NAME}"*.tar.gz )
  shopt -u nullglob
  ((${#candidates[@]} == 0)) && die "в $dir нет файлов ${PROJECT_NAME}*.tar.gz (задайте --tar или TAR_FILE=)"
  if ((${#candidates[@]} > 1)); then
    log "Найдено несколько архивов, выбран самый новый по mtime:"
    printf '  %s\n' "${candidates[@]}"
  fi
  pick_newest_tar candidates || die "не удалось выбрать архив"
}

stop_existing_container() {
  local name="$1"
  if docker ps -a --format '{{.Names}}' 2>/dev/null | grep -Fxq "$name"; then
    log "Останавливаю и удаляю контейнер «$name» (обновление образа)…"
    docker rm -f "$name" >/dev/null
  fi
}

compose_down_project() {
  local root="$1"
  local cf="${root}/${COMPOSE_REL_PATH}"
  [[ -f "$cf" ]] || return 0
  log "docker compose down в ${root}…"
  ( cd "$root" && docker compose -f "$COMPOSE_REL_PATH" down --remove-orphans 2>/dev/null ) || true
}

copy_project_to_opt() {
  local src="$1"
  [[ -d "$src" ]] || die "нет каталога: $src"
  need_cmd rsync
  log "Копирование ${src} → ${OPT_TARGET} (logs/ и существующие файлы data/ сохраняются) …"
  mkdir -p "${OPT_TARGET}"
  # Исключённые каталоги не удаляются при --delete: логи и данные тома переживают обновление.
  rsync -a --delete \
    --exclude '/data/' \
    --exclude '/logs/' \
    "${src}/" "${OPT_TARGET}/"
  mkdir -p "${OPT_TARGET}/logs" "${OPT_TARGET}/data"
  if [[ -d "${src}/data" ]]; then
    rsync -a --ignore-existing "${src}/data/" "${OPT_TARGET}/data/"
  fi
  chown -R 1000:1000 "${OPT_TARGET}"
}

resolve_compose_rel_path() {
  local root="$1"
  if [[ -n "${COMPOSE_REL_PATH}" ]]; then
    return 0
  fi
  if [[ -f "${root}/docker-compose.yml" ]]; then
    COMPOSE_REL_PATH="docker-compose.yml"
  elif [[ -f "${root}/docker/docker-compose.yml" ]]; then
    COMPOSE_REL_PATH="docker/docker-compose.yml"
  else
    die "не найден compose в ${root} (ожидается docker-compose.yml или docker/docker-compose.yml)"
  fi
}

enable_service_on_host() {
  local unit_src="${OPT_TARGET}/${SYSTEMD_BUNDLE_DIR}/${SYSTEMD_UNIT}"
  [[ -f "$unit_src" ]] || die "не найден unit: ${unit_src}"
  need_cmd systemctl
  log "Установка ${SYSTEMD_UNIT}…"
  cp "$unit_src" "${SYSTEMD_UNIT_DIR}/${SYSTEMD_UNIT}"
  systemctl daemon-reload
  systemctl enable "${SYSTEMD_UNIT}"
  systemctl start "${SYSTEMD_UNIT}" 2>/dev/null || true
}

start_stack() {
  local project_root="$1"
  log "Запуск stack в ${project_root} …"
  ( cd "$project_root" && docker compose -f "$COMPOSE_REL_PATH" up -d --no-build )
}

main() {
  local deploy_dir=""
  local copy_to_opt=0
  local no_up=0
  local enable_service=0
  local tar_explicit=""

  while [[ $# -gt 0 ]]; do
    case "$1" in
      -h | --help)
        usage
        exit 0
        ;;
      --copy-to-opt)
        copy_to_opt=1
        shift
        ;;
      --no-up)
        no_up=1
        shift
        ;;
      --enable-service)
        enable_service=1
        shift
        ;;
      --tar)
        [[ -n "${2:-}" ]] || die "ожидается путь после --tar"
        tar_explicit=$2
        shift 2
        ;;
      -*)
        die "неизвестный параметр: $1"
        ;;
      *)
        [[ -z "$deploy_dir" ]] || die "указано несколько каталогов"
        deploy_dir=$1
        shift
        ;;
    esac
  done

  need_cmd docker
  deploy_dir="${deploy_dir:-.}"
  deploy_dir=$(cd "$deploy_dir" && pwd)

  if [[ -n "$tar_explicit" ]]; then
    TAR_FILE=$tar_explicit
  fi

  local conf
  conf=$(find_image_conf "${deploy_dir}")
  load_image_conf "${conf}"

  local src_project="${deploy_dir}/${PROJECT_NAME}"
  [[ -d "$src_project" ]] || die "ожидается каталог: ${src_project}"

  # Если conf пришёл из репо, а в проекте bundle есть свой — перечитать.
  if [[ -f "${src_project}/image.conf" && "${conf}" != "${src_project}/image.conf" ]]; then
    load_image_conf "${src_project}/image.conf"
  fi

  local tar_path
  tar_path=$(resolve_tar_path "$deploy_dir")
  [[ -f "$tar_path" ]] || die "архив образа: $tar_path"

  local project_root="$src_project"
  if (( copy_to_opt )); then
    if [[ "${EUID}" -ne 0 ]]; then
      die "для --copy-to-opt запустите от root: sudo $0 ..."
    fi
    copy_project_to_opt "$src_project"
    project_root="${OPT_TARGET}"
    if (( enable_service )); then
      enable_service_on_host
    else
      log "Подсказка: can0 на хосте поднимает ${SYSTEMD_UNIT}:"
      log "  sudo cp ${OPT_TARGET}/${SYSTEMD_BUNDLE_DIR}/${SYSTEMD_UNIT} ${SYSTEMD_UNIT_DIR}/"
      log "  sudo systemctl daemon-reload && sudo systemctl enable --now ${SYSTEMD_UNIT}"
      log "или повторите установку с --enable-service"
    fi
  elif (( enable_service )); then
    die "--enable-service требует --copy-to-opt"
  elif [[ ! -d "${OPT_TARGET}/etc" ]]; then
    log "WARN: ${OPT_TARGET}/etc не найден — compose монтирует тома из ${OPT_TARGET}; используйте --copy-to-opt."
  fi

  resolve_compose_rel_path "${project_root}"

  local compose_file="${project_root}/${COMPOSE_REL_PATH}"
  [[ -f "$compose_file" ]] || die "не найден compose: $compose_file (COMPOSE_REL_PATH=${COMPOSE_REL_PATH})"

  compose_down_project "$project_root"
  stop_existing_container "$DEFAULT_CONTAINER_NAME"

  log "Загрузка образа из ${tar_path} …"
  gunzip -c "$tar_path" | docker load

  if (( no_up )); then
    log "Готово (--no-up: контейнер не запускался)."
    exit 0
  fi

  start_stack "$project_root"
  log "Готово."
}

main "$@"
