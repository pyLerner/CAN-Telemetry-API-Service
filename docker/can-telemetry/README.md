# Docker: проект `can-telemetry` → `/opt/can-telemetry`

Каталог `docker/can-telemetry/` — это проект для развёртывания на плате RK3568. На плате он лежит в `/opt/can-telemetry/` и монтируется в контейнер.

## Структура

```
docker/
  .env -> can-telemetry/docker/image.conf   # переменные для dev compose
  docker-compose.yml                         # dev: сборка из исходников, тома ./can-telemetry/*
  install-docker-from-tar.sh                 # установка из deploy bundle (docker load + compose)
  install-remote.sh                          # доставка bundle по SSH (без сборки на плате)
  can-telemetry/
    docker/
      image.conf                             # IMAGE_NAME, IMAGE_VERSION, PROJECT_NAME, CONTAINER_NAME
      .env -> image.conf
      Dockerfile
      entrypoint.sh                          # ждёт can0 UP, затем запускает сервис
      docker-compose.yml                     # production: тома /opt/<PROJECT_NAME>/*
      build-off-board.sh                     # cross-build arm64 + deploy bundle
      build-rk3568.sh                        # сборка на плате (классический builder)
    etc/
      telemetry-provider.toml                # общий конфиг (Decoder = "camozzi-tbcp")
      decoders/camozzi-tbcp.toml             # настройки драйверов
      decoders/t856.toml
    logs/                                    # → /app/logs
    data/                                    # → /app/data (DBC, digitemprc, onewire.toml)
    install-to-opt.sh                        # установка из клона репозитория в /opt
```

## Версия образа

Имя и версия задаются только в [docker/image.conf](docker/image.conf):

```bash
IMAGE_NAME=can-telemetry-api
IMAGE_VERSION=0.4.0-camozzi-1w
PROJECT_NAME=can-telemetry      # каталог проекта и /opt/<PROJECT_NAME>
CONTAINER_NAME=can-telemetry-api
```

Все скрипты и оба compose-файла берут значения отсюда: compose читает их через `.env`, который является ссылкой на `image.conf`. Чтобы выпустить новую версию, достаточно поменять `IMAGE_VERSION`.

## Вариант 1: сборка на рабочей станции, установка из архива (рекомендуется)

На рабочей станции (нужны `docker buildx`, `rsync`):

```bash
./docker/can-telemetry/docker/build-off-board.sh
# локальная проверка на amd64: PLATFORM=linux/amd64 ./docker/can-telemetry/docker/build-off-board.sh
```

Результат в `docker/`:

- `can-telemetry-0.4.0-camozzi-1w-<дата>.tar.gz` — образ;
- `CanTelemetryDockerApp-v0.4.0-camozzi-1w-<дата>.tar.gz` — deploy bundle: каталог `can-telemetry/` (etc, compose, image.conf, `.env`, пустые logs/data), архив образа, `install-docker-from-tar.sh` и `onewire-setup.sh`.

На плате:

```bash
tar -xzf CanTelemetryDockerApp-v0.4.0-camozzi-1w-<дата>.tar.gz
cd CanTelemetryDockerApp
sudo ./install-docker-from-tar.sh --copy-to-opt
```

Скрипт:

1. читает `image.conf`;
2. при `--copy-to-opt` копирует проект в `/opt/can-telemetry`:
   - `etc/`, `docker-compose.yml`, `image.conf` обновляются из пакета;
   - **`logs/` не трогается**;
   - **в `data/` добавляются только отсутствующие файлы**, существующие (например, ваши DBC) не перезаписываются;
3. делает `docker compose down` и удаляет старый контейнер;
4. загружает образ (`docker load`) и запускает `docker compose up -d --no-build`.

Опции: `--no-up` (только загрузка образа), `--tar FILE` (явный архив образа), `-h` (справка).

## Удалённая установка bundle (SSH)

```bash
./docker/install-remote.sh teamhd <host> [port]
./docker/install-remote.sh --build teamhd <host> [port]   # сначала cross-build
```

Берётся самый новый `docker/CanTelemetryDockerApp-*.tar.gz` (или путь из `--bundle`), копируется на плату и устанавливается через `install-docker-from-tar.sh --copy-to-opt`. Доп. опции ssh/scp: `SSH_OPTS="-i ~/.ssh/key"`.

## Вариант 2: сборка на плате (запасной путь)

Вручную на плате из клона репозитория:

```bash
sudo ./docker/can-telemetry/install-to-opt.sh     # etc, compose, image.conf; logs/data сохраняются
./docker/can-telemetry/docker/build-rk3568.sh     # собирает <IMAGE_NAME>:<IMAGE_VERSION>
cd /opt/can-telemetry && docker compose up -d
```

Перед запуском:

- **`can0-setup.service`** должен быть включён: он поднимает `can0` на хосте, 250 kbit/s, listen-only.
- **`can-telemetry.service`** (systemd) нужно отключить, если раньше сервис запускался нативно.

## Dev compose

Из каталога `docker/`: `docker compose up -d --build`. Образ собирается из исходников, тома берутся из `./can-telemetry/etc`, `./can-telemetry/logs` и `./can-telemetry/data`.

## Проверка

```bash
curl -s http://127.0.0.1:7080/api/ping
tail -f /opt/can-telemetry/logs/can-telemetry.log
cd /opt/can-telemetry && docker compose ps     # healthcheck: /api/ping
```

## Смена драйвера и конфига

Отредактируйте `/opt/can-telemetry/etc/telemetry-provider.toml`, например:

```toml
[CAN]
Decoder = "t856"        # или "camozzi-tbcp"

[Cache]
DoorCount = 6           # camozzi-tbcp: 3
```

Настройки драйвера лежат в `/opt/can-telemetry/etc/decoders/<Decoder>.toml`. После правки:

```bash
cd /opt/can-telemetry && docker compose restart
```

Пересобирать образ не нужно. Учтите, что при следующем обновлении через `--copy-to-opt` или `install-to-opt.sh` каталог `etc/` будет заменён версией из пакета. Свои правки вносите в `docker/can-telemetry/etc/` в репозитории.

## DBC-файлы

При `Decoder = "dbc"` или `bus-fms` положите `.dbc` в `/opt/can-telemetry/data/` и укажите в конфиге:

```toml
[Mapping]
dbc_path = "/app/data/your-bus.dbc"
```
