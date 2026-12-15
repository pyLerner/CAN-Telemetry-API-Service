# CAN Telemetry API Service

Асинхронный сервис: чтение шины **CAN** (SocketCAN / `python-can`), обновление **in-memory кэша** телеметрии и выдача данных по **REST API** в соответствии с [doc/API-TELEMETRY-V1.md](doc/API-TELEMETRY-V1.md).

## Нормативный контекст (общественный транспорт)

- **[ITxPT](https://itxpt.org/specifications/)** — архитектура бортовых ИТ-систем, сервисы вроде **FMStoIP** для доступа к CAN-FMS по IP.
- **[(Bus) FMS-Standard](https://bus-fms-standard.com/Bus/index.htm)** / **[FMS-Standard](https://www.fms-standard.com/)** — телематический интерфейс для автобусов и коммерческого транспорта: типично **ISO 11898** @ **250 kbit/s**, прикладной уровень **SAE J1939** (PGN/SPN).
- **Канальный уровень CAN** — Bosch CAN 2.0 / **ISO 11898-1**.

Практическая расшифровка кадров в этом репозитории задаётся **подключаемым декодером** и **DBC / маппингом** в TOML (см. ниже), без жёстко зашитых PGN в ядре HTTP.

## Архитектура

```mermaid
flowchart LR
  canBus[SocketCAN] --> reader[can_reader_task]
  reader --> decoder[Decoder]
  decoder --> cache[TelemetryCache]
  cache --> api[FastAPI]
```

- Единственный писатель кэша из шины — цикл чтения CAN; обработчики API только читают снимок.
- Пакет **`vehicle_can`** намеренно **не** называется `can`, чтобы не перекрывать модуль **`python-can`**.

## Требования

- Linux с SocketCAN (для реальной шины) или `vcan` для отладки.
- Python **3.11+** (в проекте задано **3.13** в `.python-version`).
- [uv](https://docs.astral.sh/uv/) для зависимостей.

## Установка и запуск

```bash
uv sync
uv run python src/main.py --config etc/telemetry-provider.toml
```

Для тестов и разработки без CAN установите в конфиге `DisableCan = true` (секция `[System]`).

## Docker (RK3568)

Сборка и запуск в контейнере на плате с **host network** и SocketCAN **`can0`** (интерфейс поднимает **`can0-setup.service`** на хосте; контейнер только ждёт `can0` и читает шину).

Имя и версия образа задаются в одном месте — [docker/can-telemetry/docker/image.conf](docker/can-telemetry/docker/image.conf) (`IMAGE_NAME=can-telemetry-api`, `IMAGE_VERSION=0.4.0-camozzi-1w`). Подробности: [docker/can-telemetry/README.md](docker/can-telemetry/README.md).

### Сборка на рабочей станции и установка из архива (рекомендуется)

```bash
# 1. Cross-build arm64 + deploy bundle (docker/CanTelemetryDockerApp-v<версия>-<дата>.tar.gz)
./docker/can-telemetry/docker/build-off-board.sh

# 2. На плате: распаковать bundle и установить
tar -xzf CanTelemetryDockerApp-v0.4.0-camozzi-1w-*.tar.gz
cd CanTelemetryDockerApp
sudo ./install-docker-from-tar.sh --copy-to-opt
```

При обновлении `install-docker-from-tar.sh --copy-to-opt` обновляет `etc/`, compose и `image.conf` в `/opt/can-telemetry`. Каталог `logs/` при этом не трогается, а в `data/` дописываются только новые файлы, существующие не перезаписываются.

### Удалённая установка готового bundle (SSH)

```bash
./docker/install-remote.sh teamhd <host> [port]
./docker/install-remote.sh --build teamhd <host> [port]   # сначала cross-build
```

Скрипт копирует последний `docker/CanTelemetryDockerApp-*.tar.gz` на плату и запускает `install-docker-from-tar.sh --copy-to-opt` (образ не собирается на плате). Нативный `can-telemetry.service` отключается.

### Запасной путь: сборка на плате из клона

```bash
# 1. Установить etc, compose, image.conf в /opt/can-telemetry (logs/data сохраняются)
sudo ./docker/can-telemetry/install-to-opt.sh

# 2. Собрать образ на плате (BuildKit отключён для старого Docker)
./docker/can-telemetry/docker/build-rk3568.sh

# 3. Запустить
cd /opt/can-telemetry && docker compose up -d

# 4. Отключить нативный systemd-сервис приложения (can0-setup оставить)
sudo systemctl disable --now can-telemetry.service
```

Проверка: `curl -s http://127.0.0.1:7080/api/ping`, логи: `/opt/can-telemetry/logs/can-telemetry.log`.

Конфиг на плате: `/opt/can-telemetry/etc/telemetry-provider.toml` и `/opt/can-telemetry/etc/decoders/*.toml` (шаблоны в репозитории: [docker/can-telemetry/etc/](docker/can-telemetry/etc/)).

## Конфигурация

Пример: [etc/telemetry-provider.toml](etc/telemetry-provider.toml) — общие настройки; параметры драйверов — в [etc/decoders/](etc/decoders/) (`<Decoder>.toml`).

**Полный справочник по каждому параметру, устареванию кэша, throttle и пошаговое подключение новой спецификации CAN / настройка `[Mapping]`:** [doc/CONFIGURATION.md](doc/CONFIGURATION.md).

Кратко по секциям:

| Секция | Назначение |
|--------|------------|
| `[API]` | HTTP: `Host`, `HTTP_Port` (**7080**), `Workers` (для in-memory кэша эффективно **1**) |
| `[System]` | `LogDir`, `ProgramDirectory`, **`DisableCan`** |
| `[CAN]` | SocketCAN (`Interface`, `Channel`, `Bitrate`, `FD`), **`Profile`**, **`Decoder`**, `DecoderConfig`, `ReceiveTimeout` |
| `[Cache]` | `StaleAfterSeconds`, двери (`DoorCount`), `CoalesceByFrame`, throttle (`MinIntervalPerPgnMs`, `ProcessEveryNFrames`) |
| `[Telemetry]` | **`TemperatureMode`**: `can` / `simulated` / `onewire`; для `onewire` — `[Telemetry.OneWire]` (порт по умолчанию `/dev/ttyS0`) |
| `[Mapping]` | Необязательно: данные для `dbc` / `bus-fms` (`dbc_path`, `signal_map`, …); файл драйвера сливается поверх |

### Декодеры (`[CAN].Decoder`)

Встроенные имена: `camozzi-tbcp`, `t856`, `bus-fms`, `dbc`, `noop` (см. `vehicle_can/decoders/registry.py`). Альтернатива — FQN класса: `my_pkg.decoders.foo:MyDecoder`. Подробности — в [doc/CONFIGURATION.md](doc/CONFIGURATION.md).

Драйвер переключается одной строкой `Decoder = "..."`; его настройки автоматически берутся из `etc/decoders/<Decoder>.toml` (или из пути в `[CAN].DecoderConfig`). В примерах конфигов по умолчанию `Decoder = "camozzi-tbcp"`.

| Драйвер | Файл настроек | Что отдаёт |
|---------|---------------|------------|
| `camozzi-tbcp` | [etc/decoders/camozzi-tbcp.toml](etc/decoders/camozzi-tbcp.toml) | Двери Камоцци (ТВСР.00125-01 95 01): DOZC2 PGN `0xFD1E`, дверь по адресу ЭБУ `0xCC + N`; `DoorCount = 3`. Задний ход — ETC2 PGN `0xF005`, байт 3, `raw - 125 < 0`. Температура в этой поставке — 1-wire (`TemperatureMode = "onewire"`), не шина |
| `t856` | [etc/decoders/t856.toml](etc/decoders/t856.toml) | Двери `0x18FF6527` (PDF §2.6), задний ход, температура; обычно `DoorCount = 6` |

## HTTP API

См. [doc/API-TELEMETRY-V1.md](doc/API-TELEMETRY-V1.md): `GET /api/ping`, `GET /api/telemetry/v1/doors/state`, `GET /api/telemetry/v1/gear/state`, `GET /api/telemetry/v1/temperature/state`.

## Тесты

```bash
uv sync --group dev
uv run pytest -v
```

Отдельный файл (как в NMEA): `uv run tests/test_api_endpoints.py -v` — под капотом `python -m pytest` для этого файла, в начале добавляется `src` в `PYTHONPATH`.
