# coding: utf-8
"""Протокол декодера кадра и разбор PGN из идентификатора J1939."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    import can

    from telemetry.cache import TelemetryCache


@runtime_checkable
class CanTelemetryDecoder(Protocol):
    """Декодер одного кадра CAN в кэш. Вызов синхронный, замок кэша держит читатель."""

    def configure(self, mapping: dict[str, Any]) -> None:
        """Принимает словарь маппинга из TOML декодера и служебные ключи ``_system``."""
        ...

    def decode_frame(self, msg: can.Message, cache: TelemetryCache) -> None:
        """Обновляет кэш по одному кадру. Не блокируется и не ходит в сеть."""
        ...


def j1939_pgn_from_id(arbitration_id: int) -> int:
    """18-битный PGN из 29-битного расширенного идентификатора J1939."""
    return (arbitration_id >> 8) & 0x3FFFF
