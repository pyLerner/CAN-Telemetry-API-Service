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
    """
    Camozzi door ECU decoder (doc/МининТроллейбус/TBCP-00125-01-95-01_pdf_A_2.pdf,
    ТВСР.00125-01 95 01):
    - J1939, ECU source address = base-address + N (N = door opening index from 0).
    - DOZC2 «Пакет события» PGN 0xFD1E (ID 0x18FD1E<SA>), 2-bit fields
      (00 inactive, 01 active, 02 error, 03 not available):
        3.5 doors opened, 4.3 closing, 4.5 opening, 4.7 closed.
    - API: any error => unknown-state; closed (no motion) => close;
      opened / opening / closing => open; otherwise unknown-state.
    """

    _PGN_DOZC2 = 0xFD1E
    _BASE_ADDRESS = 0xCC

    def __init__(self) -> None:
        self._debug = False
        self._pgn = self._PGN_DOZC2
        self._door_count = 3
        self._door_unknown_state = "unknown"
        self._sa_to_door: dict[int, str] = self._default_addresses(
            self._BASE_ADDRESS, self._door_count
        )

    def configure(self, mapping: dict[str, Any]) -> None:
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
        return {(base + i) & 0xFF: str(i + 1) for i in range(door_count)}


def _field(data: bytes, byte_no: int, bit_no: int) -> int:
    """Position «byte.bit» as in the PDF: both 1-based, bit 1 = LSB."""
    return (int(data[byte_no - 1]) >> (bit_no - 1)) & 0b11


def _dozc2_fields(data: bytes) -> dict[str, int]:
    return {
        "opened": _field(data, 3, 5),
        "closing": _field(data, 4, 3),
        "opening": _field(data, 4, 5),
        "closed": _field(data, 4, 7),
    }


def _door_api_state(fields: dict[str, int], unknown_state: str) -> str:
    if _FIELD_ERROR in fields.values():
        return unknown_state
    moving = fields["opening"] == _FIELD_ACTIVE or fields["closing"] == _FIELD_ACTIVE
    if fields["closed"] == _FIELD_ACTIVE and not moving:
        return "close"
    if moving or fields["opened"] == _FIELD_ACTIVE:
        return "open"
    return unknown_state


def _parse_addresses(raw: Any, door_count: int) -> dict[int, str]:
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
    return v if isinstance(v, dict) else {}


def _to_number(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_id(value: Any) -> int | None:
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
