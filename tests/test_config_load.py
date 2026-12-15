from __future__ import annotations

import sys
from pathlib import Path

_proj_root = Path(__file__).resolve().parents[1]
_src_dir = _proj_root / "src"
if str(_src_dir) not in sys.path:
    sys.path.insert(0, str(_src_dir))

import shutil

import pytest
from models.data_models import load_config
from vehicle_can.decoders.camozzi_tbcp import CamozziTbcpDecoder
from vehicle_can.decoders.registry import build_decoder
from vehicle_can.decoders.t856 import T856Decoder

_ETC = _proj_root / "etc"
_DOCKER_ETC = _proj_root / "docker" / "can-telemetry" / "etc"

_MAIN_TEMPLATE = """
[System]
DisableCan = true

[CAN]
Decoder = "{decoder}"
{extra}

[Cache]
DoorCount = 3
"""


def _write_main(tmp_path: Path, decoder: str, extra: str = "") -> Path:
    p = tmp_path / "telemetry-provider.toml"
    p.write_text(_MAIN_TEMPLATE.format(decoder=decoder, extra=extra), encoding="utf-8")
    return p


def _copy_decoders(tmp_path: Path) -> None:
    shutil.copytree(_ETC / "decoders", tmp_path / "decoders")


def test_load_example_config() -> None:
    cfg = load_config(_ETC / "telemetry-provider.toml")
    assert cfg.api.port == 7080
    assert cfg.can.bitrate == 250_000
    assert cfg.can.decoder == "camozzi-tbcp"
    assert cfg.can.decoder_config == str((_ETC / "decoders" / "camozzi-tbcp.toml").resolve())
    assert cfg.cache.door_count == 3
    assert cfg.telemetry.temperature_mode == "onewire"
    assert cfg.telemetry.onewire.serial == "/dev/ttyS0"
    assert cfg.telemetry.onewire.delay_seconds == 3.0
    assert cfg.telemetry.onewire.command == "digitemp_DS9097"
    assert cfg.telemetry.onewire.config_file == "data/digitemprc"
    assert cfg.telemetry.onewire.zones_file == "data/onewire.toml"
    assert cfg.telemetry.decimal_places == 1
    assert cfg.system.debug is False
    assert cfg.mapping["doors"]["pgn"] == "0xFD1E"
    assert isinstance(build_decoder(cfg), CamozziTbcpDecoder)


def test_docker_config_matches_decoder_files() -> None:
    cfg = load_config(_DOCKER_ETC / "telemetry-provider.toml")
    assert cfg.can.decoder == "camozzi-tbcp"
    assert cfg.cache.door_count == 3
    assert cfg.telemetry.temperature_mode == "onewire"
    assert cfg.telemetry.onewire.serial == "/dev/ttyS0"
    assert cfg.telemetry.onewire.delay_seconds == 3.0
    assert cfg.telemetry.onewire.config_file == "/app/data/digitemprc"
    assert cfg.telemetry.onewire.zones_file == "/app/data/onewire.toml"
    assert cfg.mapping["doors"]["base-address"] == "0xCC"
    for name in ("t856.toml", "camozzi-tbcp.toml"):
        assert (_DOCKER_ETC / "decoders" / name).read_text(encoding="utf-8") == (
            _ETC / "decoders" / name
        ).read_text(encoding="utf-8")


def test_switch_decoder_by_single_value(tmp_path: Path) -> None:
    _copy_decoders(tmp_path)

    cfg = load_config(_write_main(tmp_path, "t856"))
    assert cfg.can.decoder_config == str((tmp_path / "decoders" / "t856.toml").resolve())
    assert cfg.mapping["temperature"]["queue-len"] == 5
    assert cfg.mapping["ids"]["doors"] == ["0x18FF6527"]
    assert cfg.mapping["reverse"]["reverse-code"] == 124
    assert isinstance(build_decoder(cfg), T856Decoder)

    cfg = load_config(_write_main(tmp_path, "camozzi-tbcp"))
    assert cfg.mapping == {
        "doors": {"pgn": "0xFD1E", "base-address": "0xCC", "unknown-state": "unknown"},
        "reverse": {"pgn": "0xF005", "source-address": "0x00"},
    }
    assert isinstance(build_decoder(cfg), CamozziTbcpDecoder)


def test_t856_file_equals_legacy_inline_mapping(tmp_path: Path) -> None:
    """Moving [Mapping.*] into decoders/t856.toml must not change cfg.mapping."""
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    body = (_ETC / "decoders" / "t856.toml").read_text(encoding="utf-8")
    inline = "".join(
        f"[Mapping.{line[1:]}\n" if line.startswith("[") else f"{line}\n"
        for line in body.splitlines()
    )
    legacy_main = legacy / "telemetry-provider.toml"
    legacy_main.write_text(
        _MAIN_TEMPLATE.format(decoder="t856", extra="") + inline, encoding="utf-8"
    )

    _copy_decoders(tmp_path)
    split = load_config(_write_main(tmp_path, "t856"))
    old = load_config(legacy_main)
    assert old.can.decoder_config is None
    assert split.mapping == old.mapping


def test_inline_mapping_without_decoder_file(tmp_path: Path) -> None:
    cfg = load_config(
        _write_main(tmp_path, "dbc", extra='\n[Mapping]\ndbc_path = "/app/data/x.dbc"')
    )
    assert cfg.can.decoder_config is None
    assert cfg.mapping == {"dbc_path": "/app/data/x.dbc"}


def test_decoder_file_overrides_inline_mapping(tmp_path: Path) -> None:
    _copy_decoders(tmp_path)
    main = _write_main(
        tmp_path,
        "camozzi-tbcp",
        extra='\n[Mapping]\nextra-key = 1\n[Mapping.doors]\npgn = "0x1234"\nunknown-state = "close"',
    )
    (tmp_path / "decoders" / "camozzi-tbcp.toml").write_text(
        '[doors]\nunknown-state = "open"\n', encoding="utf-8"
    )
    cfg = load_config(main)
    assert cfg.mapping == {
        "extra-key": 1,
        "doors": {"pgn": "0x1234", "unknown-state": "open"},
    }


def test_explicit_decoder_config_path(tmp_path: Path) -> None:
    (tmp_path / "custom").mkdir()
    (tmp_path / "custom" / "doors.toml").write_text(
        '[doors]\nbase-address = "0x40"\n', encoding="utf-8"
    )
    cfg = load_config(
        _write_main(tmp_path, "camozzi-tbcp", extra='DecoderConfig = "custom/doors.toml"')
    )
    assert cfg.can.decoder_config == str((tmp_path / "custom" / "doors.toml").resolve())
    assert cfg.mapping["doors"]["base-address"] == "0x40"


def test_explicit_missing_decoder_config_fails(tmp_path: Path) -> None:
    main = _write_main(tmp_path, "t856", extra='DecoderConfig = "decoders/missing.toml"')
    with pytest.raises(FileNotFoundError, match="Decoder config not found"):
        load_config(main)


def test_missing_default_decoder_file_is_optional(tmp_path: Path) -> None:
    cfg = load_config(_write_main(tmp_path, "noop"))
    assert cfg.can.decoder_config is None
    assert cfg.mapping == {}


def test_onewire_defaults_when_section_omitted(tmp_path: Path) -> None:
    p = tmp_path / "telemetry-provider.toml"
    p.write_text("[System]\nDisableCan = true\n", encoding="utf-8")
    cfg = load_config(p)
    assert cfg.telemetry.temperature_mode == "simulated"
    assert cfg.telemetry.onewire.serial == "/dev/ttyS0"
    assert cfg.telemetry.onewire.command == "digitemp_DS9097"
    assert cfg.telemetry.onewire.delay_seconds == 3.0
    assert cfg.telemetry.onewire.restart_backoff_seconds == 5.0


def test_onewire_zones_loaded(tmp_path: Path) -> None:
    zones = tmp_path / "onewire.toml"
    zones.write_text(
        "\n".join(
            [
                "[OneWire.Zones]",
                'inside = ["28.a1b2c3d4e5f607", "28.8899AABBCCDDEE"]',
                'outside = ["28.00112233445566"]',
                "",
            ]
        ),
        encoding="utf-8",
    )
    main = tmp_path / "telemetry-provider.toml"
    main.write_text(
        "\n".join(
            [
                "[Telemetry]",
                'TemperatureMode = "onewire"',
                f'OneWireConfig = "{zones}"',
                "",
                "[Telemetry.OneWire]",
                'Serial = "/dev/ttyS0"',
                "DelaySeconds = 3",
                "",
            ]
        ),
        encoding="utf-8",
    )
    cfg = load_config(main)
    assert cfg.telemetry.onewire.zones_error is None
    assert cfg.telemetry.onewire.zones["inside"] == (
        "28.A1B2C3D4E5F607",
        "28.8899AABBCCDDEE",
    )
    assert cfg.telemetry.onewire.zones["outside"] == ("28.00112233445566",)


def test_missing_zones_file_does_not_raise(tmp_path: Path) -> None:
    missing = tmp_path / "nope.toml"
    main = tmp_path / "telemetry-provider.toml"
    main.write_text(
        "\n".join(
            [
                "[Telemetry]",
                'TemperatureMode = "onewire"',
                f'OneWireConfig = "{missing}"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    cfg = load_config(main)
    assert cfg.telemetry.onewire.zones == {}
    assert cfg.telemetry.onewire.zones_error


if __name__ == "__main__":
    import subprocess

    raise SystemExit(
        subprocess.call([sys.executable, "-m", "pytest", __file__, *sys.argv[1:]])
    )
