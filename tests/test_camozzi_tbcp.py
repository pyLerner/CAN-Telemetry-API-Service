from __future__ import annotations

import sys
from pathlib import Path

_proj_root = Path(__file__).resolve().parents[1]
_src_dir = _proj_root / "src"
if str(_src_dir) not in sys.path:
    sys.path.insert(0, str(_src_dir))

import asyncio
from typing import Any

import pytest
from models.data_models import CacheConfig, TelemetryConfig
from telemetry.cache import TelemetryCache

from vehicle_can.decoders.camozzi_tbcp import CamozziTbcpDecoder
from vehicle_can.decoders.registry import load_decoder_class

INACTIVE, ACTIVE, ERROR, N_A = 0b00, 0b01, 0b10, 0b11


class Msg:
    def __init__(self, arbitration_id: int, data: bytes, is_extended_id: bool = True) -> None:
        self.arbitration_id = arbitration_id
        self.data = data
        self.is_extended_id = is_extended_id


def _dozc2(
    opened: int = INACTIVE,
    closing: int = INACTIVE,
    opening: int = INACTIVE,
    closed: int = INACTIVE,
) -> bytes:
    """DOZC2 payload; neighbouring fields are set to 03 to catch mask errors."""
    byte3 = (N_A << 0) | (N_A << 2) | (opened << 4) | (N_A << 6)
    byte4 = (N_A << 0) | (closing << 2) | (opening << 4) | (closed << 6)
    return bytes([0x55, 0x55, byte3, byte4, 0xFF, 0xFF, 0xFF, 0xFF])


def _cache(door_count: int = 3) -> TelemetryCache:
    return TelemetryCache(
        CacheConfig(
            stale_after_seconds=3600.0,
            default_door_state="unknown",
            coalesce_by_frame=True,
            door_count=door_count,
            min_interval_per_pgn_ms=None,
            process_every_n_frames=None,
        ),
        TelemetryConfig(
            temperature_mode="can",
            sim_target_inside=22.0,
            sim_target_outside=15.0,
            sim_tick_seconds=5.0,
            sim_step_c=0.1,
            sim_max_drift_c=2.0,
        ),
        {},
    )


def _decoder(
    doors: dict[str, Any] | None = None,
    door_count: int = 3,
    reverse: dict[str, Any] | None = None,
) -> CamozziTbcpDecoder:
    dec = CamozziTbcpDecoder()
    mapping: dict[str, Any] = {"doors": doors or {}, "_cache": {"door-count": door_count}}
    if reverse is not None:
        mapping["reverse"] = reverse
    dec.configure(mapping)
    return dec


def _etc2(current_gear: int, selected_gear: int = 125) -> bytes:
    """ETC2: байт 0 — выбранная передача, байт 3 — текущая."""
    return bytes([selected_gear & 0xFF, 0x00, 0x00, current_gear & 0xFF, 0, 0, 0, 0])


def _feed(dec: CamozziTbcpDecoder, cache: TelemetryCache, *msgs: Msg) -> None:
    async def _run() -> None:
        async with cache.lock:
            for m in msgs:
                dec.decode_frame(m, cache)

    asyncio.run(_run())


def test_registry_names() -> None:
    assert load_decoder_class("camozzi-tbcp") is CamozziTbcpDecoder
    assert load_decoder_class("camozzi_tbcp") is CamozziTbcpDecoder


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"closed": ACTIVE}, "close"),
        ({"opened": ACTIVE}, "open"),
        ({"opening": ACTIVE}, "open"),
        ({"closing": ACTIVE}, "open"),
        ({"closed": ACTIVE, "closing": ACTIVE}, "open"),
        ({"closed": ACTIVE, "opened": ERROR}, "unknown"),
        ({"opening": ERROR}, "unknown"),
        ({}, "unknown"),
        ({"opened": N_A, "closing": N_A, "opening": N_A, "closed": N_A}, "unknown"),
    ],
)
def test_dozc2_state_mapping(fields: dict[str, int], expected: str) -> None:
    cache = _cache()
    _feed(_decoder(), cache, Msg(0x18FD1ECC, _dozc2(**fields)))
    assert cache._doors["1"] == expected


def test_door_number_from_source_address() -> None:
    cache = _cache()
    _feed(
        _decoder(),
        cache,
        Msg(0x18FD1ECC, _dozc2(closed=ACTIVE)),
        Msg(0x18FD1ECD, _dozc2(opened=ACTIVE)),
        Msg(0x18FD1ECE, _dozc2(closed=ACTIVE)),
    )
    assert cache._doors == {"1": "close", "2": "open", "3": "close"}


def test_priority_does_not_matter() -> None:
    cache = _cache()
    _feed(_decoder(), cache, Msg(0x0CFD1ECD, _dozc2(closed=ACTIVE)))
    assert cache._doors["2"] == "close"


@pytest.mark.parametrize(
    "msg",
    [
        Msg(0x18FC1ECC, _dozc2(closed=ACTIVE)),  # DOZC1
        Msg(0x18FE1ECC, _dozc2(closed=ACTIVE)),  # DOZC3
        Msg(0x18FF6527, _dozc2(closed=ACTIVE)),  # T856 doors
        Msg(0x18FD1ECF, _dozc2(closed=ACTIVE)),  # SA beyond DoorCount
        Msg(0x18FD1E1E, _dozc2(closed=ACTIVE)),  # KVU address
        Msg(0x7CC, _dozc2(closed=ACTIVE), is_extended_id=False),
    ],
)
def test_foreign_frames_ignored(msg: Msg) -> None:
    cache = _cache()
    _feed(_decoder(), cache, msg)
    assert cache._doors == {"1": "unknown", "2": "unknown", "3": "unknown"}
    assert cache._door_ts == {"1": 0.0, "2": 0.0, "3": 0.0}


def test_short_frame_sets_unknown_state() -> None:
    cache = _cache()
    dec = _decoder({"unknown-state": "close"})
    _feed(dec, cache, Msg(0x18FD1ECC, bytes([0x00, 0x00, 0x10])))
    assert cache._doors["1"] == "close"


def test_explicit_addresses_override_base_address() -> None:
    cache = _cache()
    dec = _decoder({"base-address": "0xCC", "addresses": {"1": "0xCE", "3": "0xCC"}})
    _feed(
        dec,
        cache,
        Msg(0x18FD1ECE, _dozc2(opened=ACTIVE)),
        Msg(0x18FD1ECC, _dozc2(closed=ACTIVE)),
        Msg(0x18FD1ECD, _dozc2(closed=ACTIVE)),
    )
    assert cache._doors == {"1": "open", "2": "unknown", "3": "close"}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (124, True),
        (123, True),
        (125, False),
        (126, False),
        (251, False),
    ],
)
def test_etc2_current_gear(raw: int, expected: bool) -> None:
    cache = _cache()
    selected = 124 if raw == 125 else 125
    _feed(_decoder(), cache, Msg(0x18F00500, _etc2(raw, selected_gear=selected)))
    assert cache._reverse is expected
    assert cache._reverse_ts > 0.0


@pytest.mark.parametrize("raw", [0xFE, 0xFF])
def test_etc2_special_values_do_not_touch_reverse(raw: int) -> None:
    cache = _cache()
    _feed(_decoder(), cache, Msg(0x18F00500, _etc2(raw)))
    assert cache._reverse is False
    assert cache._reverse_ts == 0.0


def test_etc2_short_frame_does_not_touch_reverse() -> None:
    cache = _cache()
    _feed(_decoder(), cache, Msg(0x18F00500, bytes([124, 0, 0])))
    assert cache._reverse is False
    assert cache._reverse_ts == 0.0


@pytest.mark.parametrize(
    "msg",
    [
        Msg(0x18F00510, _etc2(124)),
        Msg(0x18FF0500, _etc2(124)),
        Msg(0x500, _etc2(124), is_extended_id=False),
    ],
)
def test_etc2_foreign_frames_ignored(msg: Msg) -> None:
    cache = _cache()
    _feed(_decoder(), cache, msg)
    assert cache._reverse is False
    assert cache._reverse_ts == 0.0


def test_etc2_priority_does_not_matter() -> None:
    cache = _cache()
    _feed(_decoder(), cache, Msg(0x0CF00500, _etc2(124)))
    assert cache._reverse is True


def test_door_frame_does_not_clear_reverse() -> None:
    cache = _cache()
    dec = _decoder()
    _feed(dec, cache, Msg(0x18F00500, _etc2(124)))
    assert cache._reverse is True
    stamped = cache._reverse_ts
    _feed(dec, cache, Msg(0x18FD1ECC, _dozc2(closed=ACTIVE)))
    assert cache._doors["1"] == "close"
    assert cache._reverse is True
    assert cache._reverse_ts == stamped


def test_custom_reverse_pgn_and_source() -> None:
    cache = _cache()
    dec = _decoder(reverse={"pgn": "0xFF10", "source-address": "0x22"})
    _feed(
        dec,
        cache,
        Msg(0x18F00500, _etc2(124)),
        Msg(0x18FF1022, _etc2(124)),
    )
    assert cache._reverse is True


def test_reverse_source_address_zero_is_kept() -> None:
    cache = _cache()
    dec = _decoder(reverse={"pgn": "0xF005", "source-address": 0})
    _feed(dec, cache, Msg(0x18F00500, _etc2(124)))
    assert cache._reverse is True


def test_custom_base_address_and_pgn() -> None:
    cache = _cache(door_count=2)
    dec = _decoder({"base-address": "0x40", "pgn": "0xFF10"}, door_count=2)
    _feed(
        dec,
        cache,
        Msg(0x18FF1041, _dozc2(closed=ACTIVE)),
        Msg(0x18FD1ECC, _dozc2(opened=ACTIVE)),
    )
    assert cache._doors == {"1": "unknown", "2": "close"}


if __name__ == "__main__":
    import subprocess

    raise SystemExit(
        subprocess.call([sys.executable, "-m", "pytest", __file__, *sys.argv[1:]])
    )
