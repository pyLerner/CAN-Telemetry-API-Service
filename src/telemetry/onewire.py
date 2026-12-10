# coding: utf-8
"""Разбор вывода digitemp и усреднение датчиков 1-wire по зонам."""

from __future__ import annotations

import re

_HEX = set("0123456789ABCDEF")
_ROM_LINE = re.compile(r"^ROM\s+(\d+)\s+(.*)$", re.IGNORECASE)
_SAMPLE_LINE = re.compile(
    r"^\s*(\d+)\s+([+-]?\d+(?:\.\d+)?)\s*$"
)
_ROM_BYTE = re.compile(r"0x([0-9A-Fa-f]{2})")


def normalize_rom(raw: str) -> str:
    """Приводит ROM к виду ``28.A1B2...``: байт семейства, точка, остальные 14 hex-цифр.

    Сравнение зон и файла ``digitemprc`` идёт только через эту форму, поэтому
    регистр и разделители во входной строке не важны. Если hex-цифр не 16,
    возвращается исходная строка без пробелов по краям, в верхнем регистре.
    """
    hexdigits = "".join(ch for ch in raw.upper() if ch in _HEX)
    if len(hexdigits) == 16:
        return f"{hexdigits[:2]}.{hexdigits[2:]}"
    return raw.strip().upper()


def parse_digitemprc(text: str) -> dict[int, str]:
    """Строит словарь «номер датчика digitemp → ROM» из файла ``.digitemprc``.

    Берёт строки ``ROM <индекс> 0x.. 0x..`` (ровно 8 байт). Остальные строки
    файла (порт, формат лога) пропускает.
    """
    out: dict[int, str] = {}
    for line in text.splitlines():
        match = _ROM_LINE.match(line.strip())
        if match is None:
            continue
        hexes = _ROM_BYTE.findall(match.group(2))
        if len(hexes) != 8:
            continue
        out[int(match.group(1))] = normalize_rom("".join(hexes))
    return out


def parse_sample_line(line: str) -> tuple[int, float] | None:
    """Разбирает одну строку stdout digitemp в формате ``-o '%s %.1C'``.

    Ожидается ``<номер> <температура>``. Баннер и прочий текст дают ``None``.
    """
    match = _SAMPLE_LINE.match(line.strip())
    if match is None:
        return None
    return int(match.group(1)), float(match.group(2))


class CycleAggregator:
    """Собирает отсчёты digitemp в циклы опроса и считает среднее по зоне.

    Цикл закрывается, когда ответили все датчики из ``digitemprc``, либо когда
    номер повторился: начался следующий цикл, а кто-то промолчал. Молчащий
    датчик в среднее не входит. ROM, не попавший ни в одну зону, игнорируется.
    """

    def __init__(
        self,
        index_to_rom: dict[int, str],
        zones: dict[str, tuple[str, ...]],
    ) -> None:
        """Запоминает соответствие индексов ROM и ROM зонам API.

        Один ROM принадлежит не больше чем одной зоне: при повторе в конфиге
        остаётся последняя зона.
        """
        self._index_to_rom = {
            idx: normalize_rom(rom) for idx, rom in index_to_rom.items()
        }
        self._rom_to_zone: dict[str, str] = {}
        for zone, roms in zones.items():
            for rom in roms:
                self._rom_to_zone[normalize_rom(rom)] = zone
        self._known = set(self._index_to_rom)
        self._cycle: dict[int, float] = {}

    def push(self, index: int, value: float) -> dict[str, float]:
        """Добавляет отсчёт. Возвращает средние зон, если цикл только что закрылся.

        Пустой словарь значит, что публиковать в кэш пока нечего.
        """
        published: dict[str, float] = {}
        if index in self._cycle:
            published = self._flush()
        self._cycle[index] = value
        if self._known and self._known <= self._cycle.keys():
            published.update(self._flush())
        return published

    def _flush(self) -> dict[str, float]:
        """Среднее по каждой зоне из накопленного цикла и сброс цикла."""
        by_zone: dict[str, list[float]] = {}
        for index, temp in self._cycle.items():
            rom = self._index_to_rom.get(index)
            if rom is None:
                continue
            zone = self._rom_to_zone.get(rom)
            if zone is None:
                continue
            by_zone.setdefault(zone, []).append(temp)
        self._cycle = {}
        return {zone: sum(values) / len(values) for zone, values in by_zone.items() if values}
