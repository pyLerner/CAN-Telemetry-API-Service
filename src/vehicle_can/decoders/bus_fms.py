# coding: utf-8
"""Профиль Bus-FMS: тот же разбор DBC, что у общего декодера."""

from __future__ import annotations

from vehicle_can.decoders.dbc_generic import DbcGenericDecoder


class BusFmsDecoder(DbcGenericDecoder):
    """Имя ``bus-fms`` в конфиге. Разбор кадров полностью совпадает с ``dbc``."""
