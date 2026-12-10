# coding: utf-8
"""Открытие и закрытие шины SocketCAN через python-can."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from models.data_models import CanConfig

try:
    import can
except ImportError:
    can = None  # type: ignore[assignment]


def open_bus(cfg: CanConfig, logger: logging.Logger) -> Any | None:
    """Открывает ``can.Bus``. ``None``, если пакета нет или интерфейс не поднялся."""
    if can is None:
        logger.error("python-can not installed")
        return None
    try:
        bus = can.Bus(
            interface=cfg.interface,
            channel=cfg.channel,
            bitrate=cfg.bitrate,
            fd=cfg.fd,
        )
        logger.info(
            "CAN bus open: interface=%s channel=%s bitrate=%s",
            cfg.interface,
            cfg.channel,
            cfg.bitrate,
        )
        return bus
    except Exception as e:
        logger.exception("Failed to open CAN bus: %s", e)
        return None


def shutdown_bus(bus: Any, logger: logging.Logger) -> None:
    """Закрывает шину. ``None`` и ошибка ``shutdown`` не роняют процесс."""
    if bus is None:
        return
    try:
        bus.shutdown()
    except Exception as e:
        logger.warning("CAN bus shutdown: %s", e)
