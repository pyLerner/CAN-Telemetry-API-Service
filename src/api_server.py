# coding: utf-8
"""HTTP API телеметрии: проверка живости, двери, задний ход, температура."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI
from models.data_models import AppConfig
from telemetry.cache import TelemetryCache


def _json_keys_to_kebab(obj: Any) -> Any:
    """Меняет ``_`` на ``-`` в ключах словарей на любую глубину. Значения не трогает."""
    if isinstance(obj, dict):
        return {
            k.replace("_", "-"): _json_keys_to_kebab(v) for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_json_keys_to_kebab(i) for i in obj]
    return obj


def create_app(cfg: AppConfig, cache: TelemetryCache, logger: logging.Logger) -> FastAPI:
    """Собирает приложение FastAPI поверх уже созданного кэша.

    Маршруты только читают снимок. Запись в кэш делают фоновые задачи.
    """
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Пишет в лог адрес, на котором поднят API."""
        logger.info("API binding %s:%s", cfg.api.host, cfg.api.port)
        yield

    app = FastAPI(title="CAN Telemetry API", version="1.0", lifespan=lifespan)

    @app.get("/api/ping")
    async def ping() -> dict[str, Any]:
        """Живость процесса: ``running`` и время UTC без долей секунды."""
        body = {
            "running": "ok",
            "timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        }
        return _json_keys_to_kebab(body)

    @app.get("/api/telemetry/v1/doors/state")
    async def doors_state() -> dict[str, Any]:
        """Состояния дверей ``1``…``DoorCount``: ``unknown``, ``open`` или ``close``."""
        doors = await cache.snapshot_doors()
        return _json_keys_to_kebab({"doors": doors})

    @app.get("/api/telemetry/v1/gear/state")
    async def gear_state() -> dict[str, Any]:
        """``reverse``: включён ли задний ход. Нет свежих данных — ``false``."""
        rev = await cache.snapshot_gear()
        return _json_keys_to_kebab({"reverse": rev})

    @app.get("/api/telemetry/v1/temperature/state")
    async def temperature_state() -> dict[str, Any]:
        """Температуры зон в °C, уже округлённые. Нет свежих зон — пустой объект."""
        temps = await cache.snapshot_temperatures()
        return _json_keys_to_kebab({"temperatures": temps})

    return app
