# coding: utf-8
"""Фоновые задачи: чтение CAN, симуляция температуры и опрос 1-wire."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from vehicle_can.decoders.base import CanTelemetryDecoder, j1939_pgn_from_id
from models.data_models import AppConfig, CacheConfig
from telemetry.cache import TelemetryCache
from telemetry.onewire import CycleAggregator, parse_digitemprc, parse_sample_line


def _throttle_enabled(cache_cfg: CacheConfig) -> bool:
    """True, если в конфиге кэша задан интервал или прореживание кадров."""
    if cache_cfg.min_interval_per_pgn_ms is not None:
        return True
    if (
        cache_cfg.process_every_n_frames is not None
        and cache_cfg.process_every_n_frames > 1
    ):
        return True
    return False


async def can_reader_task(
    cfg: AppConfig,
    cache: TelemetryCache,
    decoder: CanTelemetryDecoder,
    bus: Any,
    logger: logging.Logger,
) -> None:
    """Читает кадры SocketCAN и передаёт их декодеру под ``cache.lock``.

    ``bus.recv`` блокирующий, поэтому вызывается в потоке. Таймаут без кадра
    не ошибка: цикл просто ждёт следующий. При включённом throttle часть кадров
    отбрасывается до вызова декодера.
    """
    if bus is None:
        logger.info("CAN reader not started (no bus)")
        return
    timeout = cfg.can.receive_timeout
    th = _throttle_enabled(cfg.cache)
    while True:
        try:

            def _recv() -> Any:
                """Один блокирующий приём кадра; None — таймаут."""
                return bus.recv(timeout=timeout)

            msg = await asyncio.to_thread(_recv)
        except asyncio.CancelledError:
            logger.info("CAN reader task cancelled")
            break
        except Exception as e:
            logger.exception("CAN recv error: %s", e)
            await asyncio.sleep(1.0)
            continue
        if msg is None:
            continue
        pgn_key = (
            j1939_pgn_from_id(msg.arbitration_id)
            if getattr(msg, "is_extended_id", False)
            else int(msg.arbitration_id)
        )
        async with cache.lock:
            if th:
                if cache.pgn_throttle_skip(pgn_key):
                    continue
                decoder.decode_frame(msg, cache)
                cache.pgn_mark_done(pgn_key)
            else:
                decoder.decode_frame(msg, cache)


async def temperature_sim_task(
    cfg: AppConfig,
    cache: TelemetryCache,
    logger: logging.Logger,
) -> None:
    """Двигает зоны ``inside`` и ``outside`` вокруг целей, если режим ``simulated``.

    В остальных режимах задача сразу завершается и температуру не трогает.
    """
    if cfg.telemetry.temperature_mode != "simulated":
        return
    interval = max(cfg.telemetry.sim_tick_seconds, 0.1)
    logger.info("Temperature simulation enabled (tick=%s s)", interval)
    while True:
        try:
            await asyncio.sleep(interval)
            async with cache.lock:
                cache.step_simulated_temperatures()
        except asyncio.CancelledError:
            logger.info("Temperature sim task cancelled")
            break
        except Exception as e:
            logger.exception("Temperature sim error: %s", e)


def _digitemp_delay_arg(delay_seconds: float) -> str:
    """Пауза digitemp ``-d`` в целых секундах, не меньше одной."""
    return str(max(1, int(round(delay_seconds))))


async def _drain_stderr(stream: asyncio.StreamReader, logger: logging.Logger) -> None:
    """Пишет stderr digitemp в лог, чтобы буфер канала не переполнялся."""
    while True:
        raw = await stream.readline()
        if not raw:
            return
        text = raw.decode(errors="replace").rstrip()
        if text:
            logger.warning("digitemp: %s", text)


async def _run_digitemp(
    cfg: AppConfig,
    cache: TelemetryCache,
    logger: logging.Logger,
) -> None:
    """Один запуск digitemp до его завершения.

    Процесс крутится с ``-n 0`` и печатает строку на каждый датчик.
    Индекс строки сопоставляется с ROM из ``digitemprc``. В кэш пишется
    среднее зоны за завершённый цикл, а не сырое значение одного датчика.
    При отмене задачи процесс убивается, чтобы не оставить порт занятым.
    """
    ow = cfg.telemetry.onewire
    try:
        with open(ow.config_file, encoding="utf-8", errors="replace") as fh:
            rc_text = fh.read()
    except OSError as exc:
        logger.error("1-wire config unreadable (%s): %s", ow.config_file, exc)
        return
    index_to_rom = parse_digitemprc(rc_text)
    if not index_to_rom:
        logger.error("1-wire config %s has no ROM lines", ow.config_file)
        return
    aggregator = CycleAggregator(index_to_rom, ow.zones)
    proc = await asyncio.create_subprocess_exec(
        ow.command,
        "-c",
        ow.config_file,
        "-s",
        ow.serial,
        "-d",
        _digitemp_delay_arg(ow.delay_seconds),
        "-n",
        "0",
        "-q",
        "-a",
        "-o",
        "%s %.1C",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    if proc.stdout is None or proc.stderr is None:
        logger.error("digitemp pipes were not created")
        proc.kill()
        await proc.wait()
        return
    stderr_task = asyncio.create_task(_drain_stderr(proc.stderr, logger), name="digitemp_stderr")
    try:
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            sample = parse_sample_line(raw.decode(errors="replace"))
            if sample is None:
                continue
            index, value = sample
            published = aggregator.push(index, value)
            if not published:
                continue
            async with cache.lock:
                for zone, temp in published.items():
                    cache.set_temperature(zone, temp)
            if cfg.system.debug:
                logger.debug("1-wire cycle: %s", published)
        code = await proc.wait()
        logger.error("digitemp exited with code %s", code)
    finally:
        if proc.returncode is None:
            proc.kill()
        with contextlib.suppress(asyncio.CancelledError, ProcessLookupError):
            if proc.returncode is None:
                await proc.wait()
        stderr_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await stderr_task


async def onewire_reader_task(
    cfg: AppConfig,
    cache: TelemetryCache,
    logger: logging.Logger,
) -> None:
    """Держит опрос 1-wire, пока выбран режим ``onewire``.

    Нет файла зон или он пуст — задача пишет ошибку и выходит: двери при этом
    продолжают работать, а ``temperatures`` остаётся пустым. Падение digitemp
    не останавливает цикл: после паузы процесс запускается снова.
    """
    if cfg.telemetry.temperature_mode != "onewire":
        return
    ow = cfg.telemetry.onewire
    if ow.zones_error:
        logger.error("%s", ow.zones_error)
    if not ow.zones:
        logger.error(
            "1-wire zones are empty; temperatures stay empty until %s is written",
            ow.zones_file,
        )
        return
    backoff = max(ow.restart_backoff_seconds, 0.5)
    logger.info(
        "1-wire reader started (serial=%s delay=%ss config=%s zones=%s)",
        ow.serial,
        _digitemp_delay_arg(ow.delay_seconds),
        ow.config_file,
        ow.zones_file,
    )
    while True:
        try:
            await _run_digitemp(cfg, cache, logger)
        except asyncio.CancelledError:
            logger.info("1-wire reader task cancelled")
            break
        except FileNotFoundError:
            logger.error("1-wire command not found: %s", ow.command)
        except Exception as exc:
            logger.exception("1-wire reader error: %s", exc)
        await asyncio.sleep(backoff)
