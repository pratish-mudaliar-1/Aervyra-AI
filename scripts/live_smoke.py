#!/usr/bin/env python3
"""
scripts/live_smoke.py
----------------------
Live smoke test for the real ESP32 at the URL in configs/devices.yaml.

Usage:
    python scripts/live_smoke.py

Polls for 60 seconds and prints a live telemetry summary.
Run this manually on the bench network.

NEVER sends commands (actuation_enabled=False).
"""

from __future__ import annotations

import sys
import time
import yaml
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from aervyra.plant.http_plant import HttpPlant


def main() -> None:
    cfg_path = Path(__file__).parent.parent / "configs" / "devices.yaml"
    if not cfg_path.exists():
        print(f"ERROR: {cfg_path} not found.")
        sys.exit(1)

    with open(cfg_path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}

    devices = [d for d in cfg.get("devices", []) if d.get("enabled", True)]
    if not devices:
        print("No enabled devices in configs/devices.yaml")
        sys.exit(1)

    dev = devices[0]
    print(f"\n========================================================")
    print(f" Aervyra Live Smoke Test — {dev['label']}")
    print(f" URL: {dev['base_url']}")
    print(f" Mode: SENSING ONLY (actuation_enabled=False)")
    print(f" Duration: 60 seconds at 1 Hz")
    print(f"========================================================\n")

    plant = HttpPlant(
        device_id=dev["device_id"],
        base_url=dev["base_url"],
        http_timeout_ms=dev.get("http_timeout_ms", 700),
        actuation_enabled=False,
    )

    readings: list = []
    errors = 0
    start = time.monotonic()

    try:
        while time.monotonic() - start < 60.0:
            t0 = time.monotonic()
            r = plant.read()
            elapsed = time.monotonic() - t0

            if r.rejection_reasons and not r.is_stale:
                errors += 1
                print(f"  [POLL ERROR] {r.rejection_reasons}")
            else:
                readings.append(r)
                ts_str = r.ts.strftime("%H:%M:%S")
                rh_str = f"{r.rh:.1f}%" if r.rh is not None else "null"
                print(
                    f"  [{ts_str}] "
                    f"T_cold={r.t_cold:5.1f}°C  T_hot={r.t_hot:5.1f}°C  T_amb={r.t_amb:5.1f}°C  "
                    f"ΔT={r.delta_t:5.1f}K | "
                    f"RH={rh_str:>6} | "
                    f"V={r.v:4.1f}V  I={r.i:4.2f}A  P={r.p:5.1f}W | "
                    f"mode={r.mode} on={r.on} fault={r.fault_name:<16} rpm={r.rpm:4} | "
                    f"latency={r.poll_latency_ms:3.0f}ms stale={int(r.is_stale)}"
                )

            sleep_s = max(0.0, 1.0 - elapsed)
            time.sleep(sleep_s)

    except KeyboardInterrupt:
        print("\nSmoke test interrupted by user.")
    finally:
        plant.close()

    print(f"\n====================== Summary ======================")
    print(f" Total Polls: {len(readings) + errors} | Successful: {len(readings)} | Errors: {errors}")
    if readings:
        t_colds = [r.t_cold for r in readings if not math.isnan(r.t_cold)]
        t_hots = [r.t_hot for r in readings if not math.isnan(r.t_hot)]
        stale_count = sum(1 for r in readings if r.is_stale)
        latencies = [r.poll_latency_ms for r in readings]
        if t_colds:
            print(f" Cold heatsink T_cold: min={min(t_colds):.1f}°C, max={max(t_colds):.1f}°C")
        if t_hots:
            print(f" Hot heatsink  T_hot:  min={min(t_hots):.1f}°C, max={max(t_hots):.1f}°C")
        print(f" Stale / Duplicate samples: {stale_count}")
        print(f" Latency: avg={sum(latencies)/len(latencies):.1f}ms (min={min(latencies):.0f}ms, max={max(latencies):.0f}ms)")
    print(f"======================================================\n")


if __name__ == "__main__":
    import math
    main()
