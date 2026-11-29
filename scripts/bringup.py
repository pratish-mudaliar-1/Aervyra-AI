#!/usr/bin/env python3
"""
scripts/bringup.py
------------------
Quick HTTP hardware bring-up check for the Aervyra Dual-ESP32 Peltier bench.

Usage:
    python scripts/bringup.py --ip 192.168.0.107
    python scripts/bringup.py --ip aervyra-ctrl.local
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from aervyra.plant.http_plant import HttpPlant


def main() -> int:
    parser = argparse.ArgumentParser(description="Aervyra HTTP Hardware Bring-Up Check")
    parser.add_argument("--ip", default="auto", help="ESP32 IP or 'auto' (default: auto)")
    args = parser.parse_args()

    hosts = (
        ["aervyra-ctrl.local", "192.168.4.1", "192.168.0.107"]
        if args.ip == "auto"
        else [args.ip]
    )

    for host in hosts:
        plant = HttpPlant(device_id="peltier_a", base_url=f"http://{host}/data", http_timeout_ms=1000)
        reading = plant.read()
        plant.close()
        if reading.valid_flags.get("ts_ok") and reading.v >= 0:
            print(f"[OK] Connected to http://{host}/data")
            print(
                f"     t_cold={reading.t_cold}C t_hot={reading.t_hot}C "
                f"t_amb={reading.t_amb}C rh={reading.rh}% "
                f"V={reading.v}V I={reading.i}A P={reading.p}W duty={reading.duty}% fault={reading.fault}"
            )
            return 0

    print(f"[ERROR] Could not reach ESP32 on any of: {hosts}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
