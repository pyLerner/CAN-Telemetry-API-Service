# coding: utf-8
"""Декодер дверей Камоцци (ТВСР.00125-01 95 01): один кадр DOZC2 на проём."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from vehicle_can.decoders.base import j1939_pgn_from_id

if TYPE_CHECKING:
    from telemetry.cache import TelemetryCache

log = logging.getLogger("can-telemetry.camozzi-tbcp")

_FIELD_ACTIVE = 0b01
_FIELD_ERROR = 0b10


class CamozziTbcpDecoder:
    """Двери Камоцци по документу ТВСР.00125-01 95 01.

    Номер двери — адрес источника J1939: ``base-address + N`` (по умолчанию
    ``0xCC`` — дверь 1). Кадр DOZC2, PGN ``0xFD1E``. Поля по 2 бита:
    00 неактивно, 01 активно, 02 ошибка, 03 нет данных.
    Ошибка даёт ``unknown``. «Закрыты» без движения — ``close``.
    Открыты, открываются или закрываются — ``open``.
    Задний ход и температуру этот декодер не пишет.
    """

    _PGN_DOZC2 = 0xFD1E
    _BASE_ADDRESS = 0xCC

    def __init__(self) -> None:
        self._debug: bool = False
        self._pgn: int = self._PGN_DOZC2
        self._door_count: int = 3
        self._door_unknown_state: str = "unknown"
        self._sa_to_door: dict[int, str] = self._default_addresses(
            self._BASE_ADDRESS, self._door_count
        )

    def configure(self, mapping: dict[str, Any]) -> None:
        """PGN, число дверей и таблица «адрес ЭБУ → номер двери»."""
        door_cfg = _as_dict(mapping.get("doors"))
        system_cfg = _as_dict(mapping.get("_system"))
        cache_cfg = _as_dict(mapping.get("_cache"))

        self._debug = bool(system_cfg.get("debug", False))
        self._door_count = max(1, int(_to_number(cache_cfg.get("door-count"), 3)))
        self._pgn = _parse_id(door_cfg.get("pgn")) or self._PGN_DOZC2

        self._door_unknown_state = str(door_cfg.get("unknown-state", "unknown")).strip()
        if self._door_unknown_state not in ("unknown", "open", "close"):
            self._door_unknown_state = "unknown"

        explicit = _parse_addresses(door_cfg.get("addresses"), self._door_count)
        if explicit:
            self._sa_to_door = explicit
        else:
            base = _parse_id(door_cfg.get("base-address"))
            self._sa_to_door = self._default_addresses(
                self._BASE_ADDRESS if base is None else base, self._door_count
            )

        if self._debug:
            log.debug(
                "Camozzi TBCP configured: pgn=%s doors=%s unknown=%s",
                hex(self._pgn),
                {hex(sa): door for sa, door in sorted(self._sa_to_door.items())},
                self._door_unknown_state,
            )

    def decode_frame(self, msg: Any, cache: TelemetryCache) -> None:
        """Обновляет одну дверь, если PGN и адрес источника совпали с таблицей."""
        if not getattr(msg, "is_extended_id", True):
            return
        arb = int(msg.arbitration_id)
        if j1939_pgn_from_id(arb) != self._pgn:
            return
        door = self._sa_to_door.get(arb & 0xFF)
        if door is None:
            return
        data = bytes(msg.data)
        if len(data) < 4:
            cache.set_door(door, self._door_unknown_state)
            return
        fields = _dozc2_fields(data)
        state = _door_api_state(fields, self._door_unknown_state)
        cache.set_door(door, state)
        if self._debug:
            log.debug(
                "Camozzi TBCP DOZC2 raw-computed values: sa=%s door=%s fields=%s api_state=%s",
                hex(arb & 0xFF),
                door,
                fields,
                state,
            )

    @staticmethod
    def _default_addresses(base: int, door_count: int) -> dict[int, str]:
        """Адреса ``base``…``base+N-1`` соответствуют дверям ``1``…``N``."""
        return {(base + i) & 0xFF: str(i + 1) for i in range(door_count)}


def _field(data: bytes, byte_no: int, bit_no: int) -> int:
    """2 бита поля «байт.бит» из PDF: нумерация с 1, бит 1 — младший."""
    return (int(data[byte_no - 1]) >> (bit_no - 1)) & 0b11


def _dozc2_fields(data: bytes) -> dict[str, int]:
    """Четыре поля DOZC2: открыты, закрываются, открываются, закрыты."""
    return {
        "opened": _field(data, 3, 5),
        "closing": _field(data, 4, 3),
        "opening": _field(data, 4, 5),
        "closed": _field(data, 4, 7),
    }


def _door_api_state(fields: dict[str, int], unknown_state: str) -> str:
    """Правило API: ошибка → unknown, закрыта без движения → close, движение → open."""
    if _FIELD_ERROR in fields.values():
        return unknown_state
    moving = fields["opening"] == _FIELD_ACTIVE or fields["closing"] == _FIELD_ACTIVE
    if fields["closed"] == _FIELD_ACTIVE and not moving:
        return "close"
    if moving or fields["opened"] == _FIELD_ACTIVE:
        return "open"
    return unknown_state


def _parse_addresses(raw: Any, door_count: int) -> dict[int, str]:
    """Явная таблица адресов из конфига. Номер двери вне 1…DoorCount отбрасывается."""
    if not isinstance(raw, dict):
        return {}
    out: dict[int, str] = {}
    for door, sa_raw in raw.items():
        try:
            door_no = int(str(door).strip())
        except ValueError:
            continue
        sa = _parse_id(sa_raw)
        if sa is None or not 1 <= door_no <= door_count:
            continue
        out[sa & 0xFF] = str(door_no)
    return out


def _as_dict(v: Any) -> dict[str, Any]:
    """Словарь секции конфига или пустой словарь."""
    return v if isinstance(v, dict) else {}


def _to_number(value: Any, default: float) -> float:
    """Число из конфига или значение по умолчанию."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_id(value: Any) -> int | None:
    """Целое или строка ``0x..``. Логическое значение не считается адресом."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int(value)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            return int(s, 0)
        except ValueError:
            return None
    return None
