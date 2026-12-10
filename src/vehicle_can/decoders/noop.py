# coding: utf-8
"""Декодер-заглушка: кадры принимаются и никуда не пишутся."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from telemetry.cache import TelemetryCache


class NoopDecoder:
    """Ничего не декодирует. Нужен, чтобы поднять API без разбора шины."""

    def configure(self, mapping: dict[str, Any]) -> None:
        """Маппинг игнорируется."""
        pass

    def decode_frame(self, msg: object, cache: TelemetryCache) -> None:
        """Кадр отбрасывается."""
        del msg, cache
