#!/usr/bin/env bash
# Привязка датчиков 1-wire к зонам inside / outside.
# Пишет ROM (не номера digitemp) в <data>/onewire.toml и шину в <data>/digitemprc.
# Каталог data/ деплой не затирает.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE_CONF="${SCRIPT_DIR}/../docker/can-telemetry/docker/image.conf"

SERIAL="/dev/ttyS0"
DATA_DIR=""
USE_DOCKER=0
DOCKER_FORCED=0
IMAGE_TAG="${IMAGE_TAG:-}"
CONTAINER_NAME="${CONTAINER_NAME:-can-telemetry-api}"
PROJECT_NAME="${PROJECT_NAME:-can-telemetry}"

declare -A ROM_OF=()
declare -A TEMP_OF=()

log() { printf '%s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<EOF
Usage: onewire-setup.sh [options]

  Сканирует шину DS9097, показывает номер / ROM / °C и спрашивает,
  какие номера записать в inside и outside. В одну зону можно несколько
  номеров. В файл попадают ROM.

Options:
  --serial DEVICE     Порт адаптера (по умолчанию /dev/ttyS0).
  --data-dir DIR      Куда писать digitemprc и onewire.toml
                      (по умолчанию /opt/<PROJECT_NAME>/data).
  --docker            Запускать digitemp из образа, а не с хоста.
  --image TAG         Образ для --docker (по умолчанию из image.conf).
  -h, --help          Эта справка.

Ввод на приглашении зоны:
  0 1       эти датчики в зону
  -         зона пустая
  пусто     снять температуры ещё раз
EOF
}

load_image_conf() {
  if [[ -f "${IMAGE_CONF}" ]]; then
    # shellcheck disable=SC1090
    set -a
    source "${IMAGE_CONF}"
    set +a
    IMAGE_TAG="${IMAGE_TAG:-${IMAGE_NAME:-can-telemetry-api}:${IMAGE_VERSION:-0.4.0-camozzi-1w}}"
    CONTAINER_NAME="${CONTAINER_NAME:-can-telemetry-api}"
    PROJECT_NAME="${PROJECT_NAME:-can-telemetry}"
  fi
  IMAGE_TAG="${IMAGE_TAG:-can-telemetry-api:0.4.0-camozzi-1w}"
  if [[ -z "${DATA_DIR}" ]]; then
    DATA_DIR="/opt/${PROJECT_NAME}/data"
  fi
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      -h|--help) usage; exit 0 ;;
      --serial)
        [[ -n "${2:-}" ]] || die "ожидается порт после --serial"
        SERIAL="$2"; shift 2 ;;
      --data-dir)
        [[ -n "${2:-}" ]] || die "ожидается каталог после --data-dir"
        DATA_DIR="$2"; shift 2 ;;
      --docker) USE_DOCKER=1; DOCKER_FORCED=1; shift ;;
      --image)
        [[ -n "${2:-}" ]] || die "ожидается тег после --image"
        IMAGE_TAG="$2"; shift 2 ;;
      *) die "неизвестный аргумент: $1" ;;
    esac
  done
  [[ -e "${SERIAL}" ]] || die "порт не найден: ${SERIAL}"
}

cfg_in_tool() {
  if (( USE_DOCKER )); then
    printf '%s' "/data/digitemprc"
  else
    printf '%s' "${DATA_DIR}/digitemprc"
  fi
}

run_digitemp() {
  local cfg runner=()
  cfg="$(cfg_in_tool)"
  if command -v timeout >/dev/null 2>&1; then
    runner=(timeout 90)
  fi
  if (( USE_DOCKER )); then
    "${runner[@]}" docker run --rm --network none --user 0 \
      --device "${SERIAL}:${SERIAL}" \
      -v "${DATA_DIR}:/data" \
      --entrypoint digitemp_DS9097 \
      "${IMAGE_TAG}" \
      -c "${cfg}" "$@"
  else
    "${runner[@]}" digitemp_DS9097 -c "${cfg}" "$@"
  fi
}

ensure_port_free() {
  if ! command -v docker >/dev/null 2>&1; then
    log "docker не найден, контейнер ${CONTAINER_NAME} не проверяю. Продолжаю настройку."
    return 0
  fi
  local running
  running="$(docker inspect -f '{{.State.Running}}' "${CONTAINER_NAME}" 2>/dev/null || true)"
  if [[ "${running}" == "true" ]]; then
    log "Контейнер ${CONTAINER_NAME} запущен. Останавливаю: порт ${SERIAL} нужен для сканирования."
    docker stop "${CONTAINER_NAME}" >/dev/null
    return 0
  fi
  log "Контейнер ${CONTAINER_NAME} не запущен. Продолжаю настройку."
}

load_roms() {
  local line idx rest tok hex family
  ROM_OF=()
  [[ -f "${DATA_DIR}/digitemprc" ]] || die "digitemp не создал ${DATA_DIR}/digitemprc"
  while IFS= read -r line || [[ -n "${line}" ]]; do
    [[ "${line}" =~ ^ROM[[:space:]]+([0-9]+)[[:space:]]+(.*)$ ]] || continue
    idx="${BASH_REMATCH[1]}"
    rest="${BASH_REMATCH[2]}"
    hex=""
    for tok in ${rest}; do
      [[ "${tok}" =~ ^0[xX]([0-9A-Fa-f]{2})$ ]] || continue
      hex+="${BASH_REMATCH[1]^^}"
    done
    [[ "${#hex}" -eq 16 ]] || die "битая строка ROM: ${line}"
    family="${hex:0:2}"
    ROM_OF["${idx}"]="${family}.${hex:2}"
  done < "${DATA_DIR}/digitemprc"
  ((${#ROM_OF[@]} > 0)) || die "на шине нет датчиков"
}

scan_bus() {
  log "Поиск датчиков на ${SERIAL}…"
  run_digitemp -i -s "${SERIAL}" -q
  load_roms
}

read_temperatures() {
  local raw line idx temp
  TEMP_OF=()
  if ! raw="$(run_digitemp -s "${SERIAL}" -a -n 1 -q -o '%s %.1C')"; then
    log "Повторный опрос не удался, в таблице будет прочерк."
    return 0
  fi
  while IFS= read -r line || [[ -n "${line}" ]]; do
    [[ "${line}" =~ ^[[:space:]]*([0-9]+)[[:space:]]+([+-]?[0-9]+([.][0-9]+)?)[[:space:]]*$ ]] || continue
    idx="${BASH_REMATCH[1]}"
    temp="${BASH_REMATCH[2]}"
    [[ -n "${ROM_OF[${idx}]+x}" ]] || continue
    TEMP_OF["${idx}"]="${temp}"
  done <<< "${raw}"
}

print_table() {
  local idx temp
  log ""
  log "Номер  ROM                °C"
  while IFS= read -r idx; do
    temp="${TEMP_OF[${idx}]:-—}"
    printf '  %-4s  %-18s  %s\n' "${idx}" "${ROM_OF[${idx}]}" "${temp}" >&2
  done < <(printf '%s\n' "${!ROM_OF[@]}" | sort -n)
  log ""
}

# $1 zone name, $2 nameref of the destination array.
choose_zone() {
  local zone="$1"
  local -n dest=$2
  local line tok ok
  local -a picked=()
  local -A seen=()
  while true; do
    picked=()
    seen=()
    IFS= read -r -p "${zone}: номера через пробел, «-» если пусто, пустая строка — новый замер: " line < /dev/tty || die "ввод прерван"
    if [[ -z "${line}" ]]; then
      read_temperatures
      print_table
      continue
    fi
    if [[ "${line}" == "-" ]]; then
      dest=()
      return 0
    fi
    line="${line//,/ }"
    ok=1
    for tok in ${line}; do
      if [[ ! "${tok}" =~ ^[0-9]+$ ]]; then
        log "Не номер: ${tok}"
        ok=0
        break
      fi
      if [[ -z "${ROM_OF[${tok}]+x}" ]]; then
        log "Нет датчика ${tok} в последнем скане."
        ok=0
        break
      fi
      if [[ -z "${seen[${tok}]+x}" ]]; then
        seen["${tok}"]=1
        picked+=("${tok}")
      fi
    done
    if (( ok )); then
      if ((${#picked[@]})); then
        dest=("${picked[@]}")
      else
        dest=()
      fi
      return 0
    fi
  done
}

zones_overlap() {
  local -n left=$1
  local -n right=$2
  local a b
  for a in "${left[@]+"${left[@]}"}"; do
    for b in "${right[@]+"${right[@]}"}"; do
      [[ "${a}" == "${b}" ]] && return 0
    done
  done
  return 1
}

zone_preview() {
  local idx first=1
  if [[ "$#" -eq 0 ]]; then
    printf '%s' "—"
    return 0
  fi
  for idx in "$@"; do
    (( first )) || printf ', '
    first=0
    printf '%s → %s' "${idx}" "${ROM_OF[${idx}]}"
  done
}

unassigned_preview() {
  local -A used=()
  local idx any=0
  for idx in "$@"; do
    used["${idx}"]=1
  done
  while IFS= read -r idx; do
    [[ -n "${used[${idx}]+x}" ]] && continue
    (( any )) && printf ' '
    any=1
    printf '%s' "${idx}"
  done < <(printf '%s\n' "${!ROM_OF[@]}" | sort -n)
  (( any )) || printf '%s' "нет"
}

write_zone() {
  local name="$1"
  shift
  local idx rom first=1
  [[ "$#" -gt 0 ]] || return 0
  printf '%s = [' "${name}"
  for idx in "$@"; do
    rom="${ROM_OF[${idx}]}"
    (( first )) || printf ', '
    first=0
    printf '"%s"' "${rom}"
  done
  printf ']\n'
}

confirm_and_write() {
  # Имена копий не inside/outside: nameref иначе цепляется к локальному массиву, а не к массиву main.
  local -n in_ref=$1
  local -n out_ref=$2
  local -a in_ids=() out_ids=()
  if ((${#in_ref[@]})); then
    in_ids=("${in_ref[@]}")
  fi
  if ((${#out_ref[@]})); then
    out_ids=("${out_ref[@]}")
  fi
  log ""
  log "inside:  $(zone_preview ${in_ids[@]+"${in_ids[@]}"})"
  log "outside: $(zone_preview ${out_ids[@]+"${out_ids[@]}"})"
  log "не назначены: $(unassigned_preview ${in_ids[@]+"${in_ids[@]}"} ${out_ids[@]+"${out_ids[@]}"})"
  local answer
  IFS= read -r -p "Записать ${DATA_DIR}/onewire.toml? [y/N] " answer < /dev/tty || die "ввод прерван"
  [[ "${answer}" == "y" || "${answer}" == "Y" ]] || return 1

  local tmp
  tmp="$(mktemp "${DATA_DIR}/onewire.toml.XXXXXX")"
  {
    printf '# Сгенерировано onewire-setup.sh %s\n' "$(date -u +"%Y-%m-%dT%H:%M:%SZ")"
    printf '[OneWire.Zones]\n'
    write_zone inside ${in_ids[@]+"${in_ids[@]}"}
    write_zone outside ${out_ids[@]+"${out_ids[@]}"}
  } > "${tmp}"
  mv "${tmp}" "${DATA_DIR}/onewire.toml"
  if [[ "$(id -u)" -eq 0 ]]; then
    chown 1000:1000 "${DATA_DIR}/digitemprc" "${DATA_DIR}/onewire.toml" || true
  fi
  log "Записано ${DATA_DIR}/onewire.toml"
}

main() {
  load_image_conf
  parse_args "$@"
  if (( ! DOCKER_FORCED )) && ! command -v digitemp_DS9097 >/dev/null 2>&1; then
    USE_DOCKER=1
  fi
  if (( USE_DOCKER )); then
    command -v docker >/dev/null 2>&1 || die "нет digitemp_DS9097 на хосте и нет docker"
    log "digitemp запускается из образа ${IMAGE_TAG}"
  fi
  mkdir -p "${DATA_DIR}"
  [[ -w "${DATA_DIR}" ]] || die "нет записи в ${DATA_DIR}"
  ensure_port_free
  scan_bus
  read_temperatures
  print_table

  local -a inside=() outside=()
  while true; do
    choose_zone "inside" inside
    choose_zone "outside" outside
    if zones_overlap inside outside; then
      log "Один и тот же номер указан в обеих зонах. Введите зоны заново."
      continue
    fi
    if ((${#inside[@]} + ${#outside[@]} == 0)); then
      log "Не выбран ни один датчик, файл не записан."
      continue
    fi
    confirm_and_write inside outside && break
    log "Запись отменена. Зоны можно ввести ещё раз."
    print_table
  done
}

main "$@"
