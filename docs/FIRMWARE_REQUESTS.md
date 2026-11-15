# docs/FIRMWARE_REQUESTS.md
# Aervyra — Firmware Feature Requests for Bench ESP32

**Target Audience:** Bench hardware engineer / ESP32 firmware developer.  
**Context:** Hardware adaptation for Peltier (thermoelectric) cooling bench.

---

## 1. Verified Working Firmware Spec

The current firmware format over Wi-Fi (`GET http://<ESP32-IP>/data`) is recognized and ingested:
```json
{
  "t_cold": 24.1,
  "t_hot": 41.6,
  "t_amb": 30.2,
  "rh": 55,
  "v": 11.9,
  "i": 2.35,
  "p": 27.97,
  "wh": 1.482,
  "duty": 100,
  "mode": 2,
  "on": 1,
  "fault": 0,
  "rpm": 2150,
  "up": 312
}
```

The host software (Aervyra) correctly supplies:
- Host UTC timestamps (request time, response time, and midpoint timestamp)
- Segment detection and UUID assignment across ESP32 restarts
- Segment-isolated energy delta computation (`wh_delta_corrected`)
- ToD electricity tariff evaluation and cost computation (`cost_rs`)
- DS18B20 sentinel screening (`85.0°C` power-on, `-127.0°C` read failure)
- Hot-side safety trip monitoring (warning before firmware 65°C shutdown)

---

## 2. Firmware Requests (Prioritized)

### FR-1: Per-response monotonic sequence counter (`seq`)
- **Type:** `uint32`
- **Example:** `"seq": 4821`
- **Rationale:** Allows exact detection of lost packets over Wi-Fi without relying solely on 1-second `up` timestamps.

### FR-2: Device identifier and firmware version in payload
- **Type:** String
- **Example:** `"device_id": "peltier_a", "fw_ver": "1.0.4"`
- **Rationale:** Ensures telemetry captured across multiple bench devices on the same subnet remains unambiguous during offline replays.

### FR-3: Sub-second uptime resolution (`up_ms`)
- **Type:** `uint64` (milliseconds since boot)
- **Example:** `"up_ms": 312480`
- **Rationale:** Allows discriminating back-to-back polls arriving within the same second from genuine duplicate/stale samples.

### FR-4: Communication loss safety watchdog
- **Behavior:** If no HTTP poll/command is received from the host for more than $N$ seconds (e.g., 10 seconds), the firmware should automatically revert the Peltier to `mode=0` (off) or `mode=1` (coast) to prevent heatsink thermal runaway if the host process hangs or disconnects.

### FR-5: Explicit command rejection reason codes on `GET /cmd`
- **Example:** `{"ok": false, "reason": "fan_rpm_zero", "fault": 4}`
- **Rationale:** The Peltier is only powered if the fan is spinning (`rpm > 0`) and `fault == 0`. When a mode transition is refused, reporting the reason avoids command-state ambiguity.

### FR-6: Security on shared Wi-Fi
- **Note:** Unauthenticated `GET /cmd` is only acceptable on an isolated bench router/VLAN. If migrated to a wider campus/lab network, simple token-based header authentication or IP-binding should be enforced on mutating endpoints.
