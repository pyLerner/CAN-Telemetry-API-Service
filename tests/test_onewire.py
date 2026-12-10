from __future__ import annotations

import asyncio
import sys
from pathlib import Path

_proj_root = Path(__file__).resolve().parents[1]
_src_dir = _proj_root / "src"
if str(_src_dir) not in sys.path:
    sys.path.insert(0, str(_src_dir))

from models.data_models import CacheConfig, TelemetryConfig
from telemetry.cache import TelemetryCache
from telemetry.onewire import CycleAggregator, normalize_rom, parse_digitemprc, parse_sample_line
from vehicle_can.decoders.t856 import T856Decoder

_RC = """
TTY /dev/ttyS0
SENSORS 3
ROM 0 0x28 0xA1 0xB2 0xC3 0xD4 0xE5 0xF6 0x07
ROM 1 0x28 0x88 0x99 0xAA 0xBB 0xCC 0xDD 0xEE
ROM 2 0x28 0x00 0x11 0x22 0x33 0x44 0x55 0x66
"""


def test_parse_digitemprc_and_sample_line() -> None:
    roms = parse_digitemprc(_RC)
    assert roms == {
        0: "28.A1B2C3D4E5F607",
        1: "28.8899AABBCCDDEE",
        2: "28.00112233445566",
    }
    assert parse_sample_line("0 23.3") == (0, 23.3)
    assert parse_sample_line(" 1 -2.5 ") == (1, -2.5)
    assert parse_sample_line("copyright banner") is None
    assert normalize_rom("28.a1b2c3d4e5f607") == "28.A1B2C3D4E5F607"


def test_two_inside_sensors_are_averaged_and_silent_one_is_skipped() -> None:
    roms = parse_digitemprc(_RC)
    zones = {
        "inside": ("28.A1B2C3D4E5F607", "28.8899AABBCCDDEE"),
        "outside": ("28.00112233445566",),
    }
    agg = CycleAggregator(roms, zones)
    assert agg.push(0, 23.0) == {}
    assert agg.push(1, 25.0) == {}
    published = agg.push(2, 10.0)
    assert published["inside"] == 24.0
    assert published["outside"] == 10.0
    # Next cycle: sensor 1 stays silent. A repeated index closes the cycle.
    assert agg.push(0, 23.0) == {}
    assert agg.push(2, 12.0) == {}
    published = agg.push(0, 22.0)
    assert published == {"inside": 23.0, "outside": 12.0}


def test_onewire_stale_zone_is_omitted() -> None:
    cfg = CacheConfig(
        stale_after_seconds=30.0,
        default_door_state="unknown",
        coalesce_by_frame=True,
        door_count=3,
        min_interval_per_pgn_ms=None,
        process_every_n_frames=None,
    )
    cache = TelemetryCache(cfg, TelemetryConfig(
        temperature_mode="onewire",
        sim_target_inside=22.0,
        sim_target_outside=15.0,
        sim_tick_seconds=5.0,
        sim_step_c=0.1,
        sim_max_drift_c=2.0,
    ))
    assert asyncio.run(cache.snapshot_temperatures()) == {}

    async def _set() -> None:
        async with cache.lock:
            cache.set_temperature("inside", 21.5)

    asyncio.run(_set())
    temps = asyncio.run(cache.snapshot_temperatures())
    assert temps == {"inside": 21.5}

    async def _set_average() -> None:
        async with cache.lock:
            cache.set_temperature("inside", (23.4 + 23.5) / 2)

    asyncio.run(_set_average())
    assert asyncio.run(cache.snapshot_temperatures()) == {"inside": 23.5}

    async def _expire() -> None:
        async with cache.lock:
            cache._temp_ts["inside"] = 1.0

    asyncio.run(_expire())
    assert asyncio.run(cache.snapshot_temperatures()) == {}


def test_t856_does_not_write_temperature_in_onewire_mode() -> None:
    cfg = CacheConfig(
        stale_after_seconds=3600.0,
        default_door_state="unknown",
        coalesce_by_frame=True,
        door_count=4,
        min_interval_per_pgn_ms=None,
        process_every_n_frames=None,
    )
    cache = TelemetryCache(
        cfg,
        TelemetryConfig(
            temperature_mode="onewire",
            sim_target_inside=22.0,
            sim_target_outside=15.0,
            sim_tick_seconds=5.0,
            sim_step_c=0.1,
            sim_max_drift_c=2.0,
        ),
    )
    dec = T856Decoder()
    dec.configure({"_telemetry": {"temperature-mode": "onewire"}, "_cache": {"door-count": 4}})

    class TempMsg:
        arbitration_id = 0x18FF6227
        is_extended_id = True
        data = bytes([0x00, 40, 41, 0x00, 10, 0x00, 0x00, 0x00])

    async def _run() -> None:
        async with cache.lock:
            dec.decode_frame(TempMsg(), cache)

    asyncio.run(_run())
    assert cache._temp_ts["inside"] == 0.0
    assert cache._temp_ts["outside"] == 0.0
    assert asyncio.run(cache.snapshot_temperatures()) == {}
