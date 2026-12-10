# coding: utf-8
"""Загрузка TOML-конфига сервиса в неизменяемые структуры."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from telemetry.onewire import normalize_rom


@dataclass(frozen=True)
class ApiConfig:
    """Адрес HTTP API. ``workers`` больше 1 процесс всё равно снижает до одного."""
    host: str
    port: int
    workers: int


@dataclass(frozen=True)
class SystemConfig:
    """Каталоги, флаг отключения CAN и подробный лог декодеров."""
    program_directory: str
    log_dir: str
    disable_can: bool
    debug: bool


@dataclass(frozen=True)
class CanConfig:
    """Транспорт SocketCAN и имя декодера кадров."""
    interface: str
    channel: str
    bitrate: int
    fd: bool
    profile: str
    decoder: str
    receive_timeout: float
    # Абсолютный путь к TOML декодера, уже слитому в mapping. None, если файла нет.
    decoder_config: str | None = None


@dataclass(frozen=True)
class CacheConfig:
    """Устаревание снимка, число дверей и прореживание кадров CAN."""
    stale_after_seconds: float
    default_door_state: str
    coalesce_by_frame: bool
    door_count: int
    min_interval_per_pgn_ms: int | None
    process_every_n_frames: int | None


@dataclass(frozen=True)
class OneWireConfig:
    """Источник 1-wire: порт DS9097, файл шины digitemp и ROM зон.

    ``zones_error`` заполнен, если файл зон отсутствует или не читается.
    Сервис при этом стартует, а температура в API остаётся пустой.
    """
    serial: str = "/dev/ttyS0"
    command: str = "digitemp_DS9097"
    config_file: str = "data/digitemprc"
    delay_seconds: float = 3.0
    restart_backoff_seconds: float = 5.0
    zones_file: str = "data/onewire.toml"
    zones: dict[str, tuple[str, ...]] = field(default_factory=dict)
    zones_error: str | None = None


@dataclass(frozen=True)
class TelemetryConfig:
    """Режим температуры (``can``, ``onewire``, ``simulated``) и параметры источников.

    ``decimal_places`` применяется только при отдаче в API.
    """
    temperature_mode: str
    sim_target_inside: float
    sim_target_outside: float
    sim_tick_seconds: float
    sim_step_c: float
    sim_max_drift_c: float
    decimal_places: int = 1
    onewire: OneWireConfig = field(default_factory=OneWireConfig)


@dataclass(frozen=True)
class AppConfig:
    """Полный конфиг процесса: API, система, CAN, кэш, телеметрия и маппинг декодера."""
    api: ApiConfig
    system: SystemConfig
    can: CanConfig
    cache: CacheConfig
    telemetry: TelemetryConfig
    mapping: dict[str, Any]


def _profile_bitrate(profile: str, explicit_bitrate: int | None) -> int:
    """Битрейт шины: явный из конфига, иначе 250 кбит/с для bus-fms и 500 для остальных."""
    if explicit_bitrate is not None and explicit_bitrate > 0:
        return int(explicit_bitrate)
    if profile.lower() in ("bus-fms", "bus_fms"):
        return 250_000
    return 500_000


def _pick(raw: dict[str, Any], *keys: str, default: Any = None) -> Any:
    """Первое найденное имя ключа. Поддерживает и PascalCase, и kebab-case."""
    for k in keys:
        if k in raw:
            return raw[k]
    return default


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Сливает вложенные словари. Значения из ``override`` перекрывают ``base``."""
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _resolve_decoder_config(
    config_path: Path, decoder: str, explicit: Any
) -> Path | None:
    """Путь к TOML декодера.

    Явный ``DecoderConfig`` обязан существовать, иначе старт падает.
    Без него ищется ``decoders/<Decoder>.toml`` рядом с основным конфигом;
    нет файла — декодер работает без дополнительного маппинга.
    """
    base_dir = config_path.resolve().parent
    if explicit is not None and str(explicit).strip():
        p = Path(str(explicit).strip())
        if not p.is_absolute():
            p = base_dir / p
        if not p.is_file():
            raise FileNotFoundError(f"Decoder config not found: {p}")
        return p
    if ":" in decoder or "/" in decoder:
        return None
    candidate = base_dir / "decoders" / f"{decoder.strip()}.toml"
    return candidate if candidate.is_file() else None


def load_config(path: Path) -> AppConfig:
    """Читает основной TOML и подмешивает файл декодера и зоны 1-wire.

    Отсутствие файла зон не ошибка старта: в конфиг пишется ``zones_error``.
    """
    if not path.exists():
        raise FileNotFoundError(f"Config not found: {path}")

    with open(path, "rb") as f:
        raw = tomllib.load(f)

    api = raw.get("API", {})
    sys_ = raw.get("System", {})
    can = raw.get("CAN", {})
    cache = raw.get("Cache", {})
    telem = raw.get("Telemetry", {})
    mapping = dict(raw.get("Mapping", {}))

    decoder = str(_pick(can, "Decoder", "decoder", default="noop"))
    decoder_config_path = _resolve_decoder_config(
        path, decoder, _pick(can, "DecoderConfig", "decoder-config")
    )
    if decoder_config_path is not None:
        with open(decoder_config_path, "rb") as f:
            mapping = _deep_merge(mapping, tomllib.load(f))

    profile = str(_pick(can, "Profile", "profile", default="bus-fms"))
    bitrate_raw = _pick(can, "Bitrate", "bitrate")
    bitrate = _profile_bitrate(
        profile,
        int(bitrate_raw) if bitrate_raw is not None else None,
    )

    return AppConfig(
        api=ApiConfig(
            host=str(_pick(api, "Host", "host", default="0.0.0.0")),
            port=int(_pick(api, "HTTP_Port", "http-port", default=7080)),
            workers=int(_pick(api, "Workers", "workers", default=1)),
        ),
        system=SystemConfig(
            program_directory=str(
                _pick(
                    sys_,
                    "ProgramDirectory",
                    "program-directory",
                    default="/usr/local/can-telemetry",
                )
            ),
            log_dir=str(_pick(sys_, "LogDir", "log-dir", default="logs")),
            disable_can=bool(_pick(sys_, "DisableCan", "disable-can", default=False)),
            debug=bool(_pick(sys_, "Debug", "debug", default=False)),
        ),
        can=CanConfig(
            interface=str(_pick(can, "Interface", "interface", default="socketcan")),
            channel=str(_pick(can, "Channel", "channel", default="can0")),
            bitrate=bitrate,
            fd=bool(_pick(can, "FD", "fd", default=False)),
            profile=profile,
            decoder=decoder,
            receive_timeout=float(
                _pick(can, "ReceiveTimeout", "receive-timeout", default=0.5)
            ),
            decoder_config=(
                str(decoder_config_path) if decoder_config_path is not None else None
            ),
        ),
        cache=CacheConfig(
            stale_after_seconds=float(
                _pick(cache, "StaleAfterSeconds", "stale-after-seconds", default=30.0)
            ),
            default_door_state=str(
                _pick(cache, "DefaultDoorState", "default-door-state", default="unknown")
            ),
            coalesce_by_frame=bool(
                _pick(cache, "CoalesceByFrame", "coalesce-by-frame", default=True)
            ),
            door_count=int(_pick(cache, "DoorCount", "door-count", default=4)),
            min_interval_per_pgn_ms=(
                int(_pick(cache, "MinIntervalPerPgnMs", "min-interval-per-pgn-ms"))
                if _pick(cache, "MinIntervalPerPgnMs", "min-interval-per-pgn-ms") is not None
                else None
            ),
            process_every_n_frames=(
                int(_pick(cache, "ProcessEveryNFrames", "process-every-n-frames"))
                if _pick(cache, "ProcessEveryNFrames", "process-every-n-frames") is not None
                else None
            ),
        ),
        telemetry=TelemetryConfig(
            temperature_mode=str(
                _pick(telem, "TemperatureMode", "temperature-mode", default="simulated")
            ).lower(),
            sim_target_inside=float(
                _pick(telem, "SimTargetInside", "sim-target-inside", default=22.0)
            ),
            sim_target_outside=float(
                _pick(telem, "SimTargetOutside", "sim-target-outside", default=15.0)
            ),
            sim_tick_seconds=float(
                _pick(telem, "SimTickSeconds", "sim-tick-seconds", default=5.0)
            ),
            sim_step_c=float(_pick(telem, "SimStepC", "sim-step-c", default=0.1)),
            sim_max_drift_c=float(
                _pick(telem, "SimMaxDriftC", "sim-max-drift-c", default=2.0)
            ),
            decimal_places=_decimal_places(
                _pick(telem, "DecimalPlaces", "decimal-places", default=1)
            ),
            onewire=_load_onewire(telem),
        ),
        mapping=mapping,
    )


def _decimal_places(value: Any) -> int:
    """Число знаков после запятой. Нечисло заменяется на 1, отрицательное — на 0."""
    try:
        places = int(value)
    except (TypeError, ValueError):
        return 1
    return max(0, places)


def _load_onewire(telem: dict[str, Any]) -> OneWireConfig:
    """Собирает секцию ``[Telemetry.OneWire]`` и ROM из файла зон."""
    section = _pick(telem, "OneWire", "onewire", default={})
    if not isinstance(section, dict):
        section = {}
    zones_file = str(
        _pick(telem, "OneWireConfig", "onewire-config", default="data/onewire.toml")
    )
    zones, zones_error = _load_onewire_zones(Path(zones_file))
    return OneWireConfig(
        serial=str(_pick(section, "Serial", "serial", default="/dev/ttyS0")),
        command=str(
            _pick(section, "Command", "command", default="digitemp_DS9097")
        ),
        config_file=str(
            _pick(section, "ConfigFile", "config-file", default="data/digitemprc")
        ),
        delay_seconds=float(
            _pick(section, "DelaySeconds", "delay-seconds", default=3.0)
        ),
        restart_backoff_seconds=float(
            _pick(
                section,
                "RestartBackoffSeconds",
                "restart-backoff-seconds",
                default=5.0,
            )
        ),
        zones_file=zones_file,
        zones=zones,
        zones_error=zones_error,
    )


def _load_onewire_zones(
    path: Path,
) -> tuple[dict[str, tuple[str, ...]], str | None]:
    """Зоны ``inside``/``outside`` и текст ошибки, если файла нет или он битый.

    Пустая зона в файл не попадает и в словаре отсутствует.
    """
    if not path.is_file():
        return {}, f"OneWire zones file not found: {path}"
    try:
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    except OSError as exc:
        return {}, f"OneWire zones file unreadable: {path}: {exc}"
    except tomllib.TOMLDecodeError as exc:
        return {}, f"OneWire zones file invalid: {path}: {exc}"
    onewire = raw.get("OneWire", raw.get("onewire", {}))
    zones_raw = onewire.get("Zones", onewire.get("zones", {})) if isinstance(onewire, dict) else {}
    if not isinstance(zones_raw, dict):
        return {}, f"OneWire zones file has no [OneWire.Zones]: {path}"
    zones: dict[str, tuple[str, ...]] = {}
    for zone in ("inside", "outside"):
        roms = _rom_list(zones_raw.get(zone))
        if roms:
            zones[zone] = roms
    return zones, None


def _rom_list(value: Any) -> tuple[str, ...]:
    """Список ROM зоны: строка или массив. Повторы схлопываются после нормализации."""
    if value is None:
        return ()
    if isinstance(value, str):
        items: list[Any] = [value]
    elif isinstance(value, list):
        items = list(value)
    else:
        return ()
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        rom = normalize_rom(str(item))
        if not rom or rom in seen:
            continue
        seen.add(rom)
        out.append(rom)
    return tuple(out)
