# Telemetry API Reference

Base URL: `http://<host>:7080`

All responses use **kebab-case** JSON naming.

---

## Health Check

### `GET /api/ping`

Returns service liveness status.

**Response** `200 OK`

```json
{
  "running": "ok",
  "timestamp": "2025-07-15T12:00:00+00:00"
}
```

---

## Doors

### `GET /api/telemetry/v1/doors/state`

Returns current state of all doors.  
For T856 decoder: states are decoded per door from CAN frame `0x18FF6527` (PDF §2.6:
opening / closed / closing bit fields).
For camozzi-tbcp decoder: one DOZC2 frame (PGN `0xFD1E`) per door ECU; door number is taken from the
J1939 source address (`0xCC` → door 1, `0xCD` → door 2, …). Field error / not-available → `unknown`.
Number of doors in API response is `1..Cache.DoorCount`.

**Response** `200 OK`

```json
{
  "doors": {
    "1": "close",
    "2": "open",
    "3": "close",
    "4": "close",
    "5": "open",
    "6": "close"
  }
}
```

| Field | Type | Description |
|---|---|---|
| `doors` | `object` | Door number (1-based) → `DoorState` |

`DoorState` values: `unknown`, `open`, `close`

---

## Gear

### `GET /api/telemetry/v1/gear/state`

Returns current reverse gear state.  
For T856 decoder: `reverse=true` only when ETC2 gear code equals `124` (Назад); otherwise `false`.
For camozzi-tbcp decoder: `DCU_ETC2` (PGN `0xF005`, source address `0x00`), byte 3 (SPN 523).
`gear = raw - 125`; `reverse=true` when `gear < 0`. Raw `0xFE` and `0xFF` leave the previous flag.

**Response** `200 OK`

```json
{
  "reverse": false
}
```

| Field | Type | Description |
|---|---|---|
| `reverse` | `boolean` | `true` = reverse gear engaged |

---

## Temperature

### `GET /api/telemetry/v1/temperature/state`

Returns current temperature readings per zone.

For T856 decoder:
- `inside` is calculated from Temperatures1 cabin sensors using queue average.
- `outside` is calculated from Temperatures1 external field (`factor 0.03125`, `offset -273`) and averaged by queue.
- API applies configurable normalization thresholds/fallbacks from `[temperature]` in `etc/decoders/t856.toml` (same as `Mapping.temperature`).

For camozzi-tbcp decoder the bus has no temperature. With `TemperatureMode = "can"` the object is empty. With `TemperatureMode = "onewire"` each zone is the average of the 1-wire ROMs listed for it in `OneWireConfig`; a zone with no sample newer than `StaleAfterSeconds` is omitted.
- In `System.debug=true`, logs contain values after calculation/averaging and before normalization.

**Response** `200 OK`

```json
{
  "temperatures": {
    "inside": 22.3,
    "outside": 14.8
  }
}
```

| Field | Type | Description |
|---|---|---|
| `temperatures` | `object` | `TemperatureZone` → Celsius reading |

`TemperatureZone` values: `inside`, `outside` (extensible)
