# Журнал изменений

## Не выпущено

### Задний ход `camozzi-tbcp`

- Декодер читает `DCU_ETC2` (PGN `0xF005`, SA `0x00`, байт 3, SPN 523): `gear = raw - 125`, `reverse = gear < 0`. Байты `0xFE` и `0xFF`, а также кадр короче 4 байт, флаг не меняют.
- Раскладка — `doc/can_bus3-gear.dbc`. В файле драйвера секция `[reverse]` (`pgn`, `source-address`).
- Температура по-прежнему не берётся с шины. Тег образа не менялся.

## 0.4.0-camozzi-1w — 2026-12-10

### Температура 1-wire

- Режим `TemperatureMode = "onewire"`: фоновая задача читает DS9097 через `digitemp_DS9097` и пишет зоны `inside` / `outside` в тот же кэш, что и API.
- `DecimalPlaces` (по умолчанию 1) округляет температуру в ответе API. В кэше остаётся полное значение.
- В примерах конфигов источник уже включён: `[Telemetry.OneWire]`, порт по умолчанию `/dev/ttyS0`, `DelaySeconds = 3`. ROM зон лежат отдельно в `data/onewire.toml` (`OneWireConfig`), этот каталог деплой не затирает.
- Несколько ROM в одной зоне усредняются за цикл опроса. Датчик без ответа в среднее не входит. Нет файла зон — сервис дверей продолжает работать, `temperatures` пустой.
- При режиме не `can` декодеры `t856` и `dbc` температуру с шины не пишут.
- `scripts/onewire-setup.sh` сканирует шину и записывает выбранные номера как ROM. Скрипт копируется в корень deploy bundle.
- Если контейнер сервиса запущен, скрипт останавливает его и сообщает об этом, чтобы освободить UART. Если контейнер не запущен, сообщает и продолжает сканирование.
- Исправлена запись зон: выбранные номера попадают в ROM, пустая зона остаётся пустой.
- Образ содержит пакет `digitemp`. Compose пробрасывает `/dev/ttyS0` и добавляет группу `dialout` (`DIALOUT_GID`, по умолчанию 20).
- Версия образа: `can-telemetry-api:0.4.0-camozzi-1w`.
- В модулях `src` добавлены русские докстринги, объявление кодировки UTF-8 и аннотации типов.

## 0.2.0-camozzi — 2026-12-04

### Драйвер дверей Камоцци `camozzi-tbcp`

- Добавлен встроенный декодер `camozzi-tbcp` (`src/vehicle_can/decoders/camozzi_tbcp.py`, алиас `camozzi_tbcp`) по документу ТВСР.00125-01 95 01 (`doc/МининТроллейбус/TBCP-00125-01-95-01_pdf_A_2.pdf`):
  - читает пакет событий DOZC2 (PGN `0xFD1E`), сопоставляя кадры по PGN, так что приоритет не важен;
  - номер двери определяется по адресу ЭБУ (`base-address = 0xCC` + N или явная таблица `addresses`);
  - правило для API: поле `02` → `unknown-state`; «закрыты» без движения → `close`; «открыты», «открываются» или «закрываются» → `open`; иначе → `unknown-state`.
- Драйвер заполняет только двери. Задний ход и температуру не отдаёт.
- В примерах конфигов по умолчанию заданы `Decoder = "camozzi-tbcp"` и `DoorCount = 3`.

### Отдельные конфиги драйверов

- Настройки драйверов вынесены в `etc/decoders/<Decoder>.toml` (`t856.toml`, `camozzi-tbcp.toml`). Драйвер переключается одним значением `[CAN].Decoder`.
- Новый параметр `[CAN].DecoderConfig`: явный путь к файлу драйвера относительно основного конфига. Если файл указан явно, но отсутствует, сервис не стартует.
- Файл драйвера глубоко сливается поверх `[Mapping]` основного конфига. Старые конфиги с `[Mapping.*]` работают без изменений. Код `t856`, кэш и API не менялись.
- Путь подключённого файла драйвера пишется в лог при старте.

### Docker

- Структура `docker/` приведена к образцу `docker-example/`:
  - файлы образа перенесены в `docker/can-telemetry/docker/` (`Dockerfile`, `entrypoint.sh`, `build-rk3568.sh`, production `docker-compose.yml`);
  - добавлен `build-off-board.sh` для cross-build arm64 и сборки deploy bundle `CanTelemetryDockerApp-v<версия>-<дата>.tar.gz`;
  - добавлен `docker/install-docker-from-tar.sh` для установки из bundle.
- Имя и версия образа задаются в одном месте, `docker/can-telemetry/docker/image.conf`: `can-telemetry-api:0.2.0-camozzi`. Compose-файлы читают его через ссылку `.env`.
- `install-docker-from-tar.sh --copy-to-opt` и `install-to-opt.sh` больше не перезаписывают `logs/` и существующие файлы в `data/` целевого тома. Обновляются только `etc/`, compose и `image.conf`.
- В compose добавлены healthcheck (`/api/ping`) и ротация логов. Каталог `etc` монтируется только на чтение.
- `install-remote.sh`:
  - берёт версию из `image.conf` и запускает compose из `/opt/can-telemetry`;
  - исправлено исключение `docker-example/` при rsync;
  - пустой `SSH_OPTS` больше не передаётся в ssh пустым аргументом.
- Docker-конфиг дополнен `etc/decoders/`.

### Тесты и документация

- `tests/test_camozzi_tbcp.py`: правила для API, номер двери по адресу, независимость от приоритета, игнорирование чужих PGN и адресов, `addresses` и `base-address`.
- `tests/test_config_load.py`: подключение файла драйвера и переключение `Decoder`; `t856.toml` даёт тот же `mapping`, что прежние inline `[Mapping.*]`; ошибка при отсутствующем `DecoderConfig`; Docker-конфиг совпадает с `etc/`.
- Обновлены `doc/CONFIGURATION.md` (новые разделы «Файлы драйверов» и «Параметры camozzi-tbcp»), `doc/API-TELEMETRY-V1.md`, `README.md`, `docker/can-telemetry/README.md`.

## 2026-05-21

- Декодирование дверей T856 переведено на сообщение `0x18FF6527` по PDF §2.6 (поля opening/closed/closing), сверено с логами `debug/20260521/`.
- Удалены `door-map` и поддержка `0x1BFFD880`; в `etc/telemetry-provider.toml` заданы `doors = 0x18FF6527`, `io = 0x18FF6427`.
- Добавлены тесты на стабильные payload из `debug/20260521/*.log`.

## 2026-04-27

- Реализовано per-door декодирование в `src/vehicle_can/decoders/t856.py`: состояние вычисляется отдельно для каждой двери, а не как глобальный `all-open/all-close`.
- Добавлена передача `Cache.DoorCount` в декодер через `src/vehicle_can/decoders/registry.py`; количество дверей берется из `[Cache].DoorCount`.
- Обновлена конфигурация `etc/telemetry-provider.toml`: `DoorCount=6` и введена per-door схема `Mapping.doors.door-map."<N>"` (`byte`, `shift`, `open-values`, `close-values`).
- Обновлены тесты `tests/test_decoder.py`, `tests/conftest.py`, `tests/test_api_endpoints.py` для сценариев 6 дверей и независимых состояний.
- Обновлена документация `doc/CONFIGURATION.md`, `doc/API-TELEMETRY-V1.md`, `README.md` под per-door модель.

## 2026-04-26

- Заархивирован документный битовый декодер дверей T856 как `src/vehicle_can/decoders/t856.py.bydoc.arvhived`; в шапке добавлено пояснение, что он соответствует формальному PDF, но не используется в продакшене.
- Переработано декодирование дверей в `src/vehicle_can/decoders/t856.py`: используется эмпирическая карта кодов из полевых дампов (`can0-doors-dump.txt`, `can0-doors-dump-2.txt`), и добавлена шапка с описанием новой карты.
- В `etc/telemetry-provider.toml` добавлены настраиваемые ключи сопоставления дверей:
  - `door-count`
  - `probe-bytes`
  - `open-codes`
  - `close-codes`
  - `unknown-state`
- Обновлены тесты декодера в `tests/test_decoder.py`: использованы payload, похожие на реальные дампы, и добавлен тест перехода `все закрыты -> все открыты -> все закрыты`.
