#!/usr/bin/env python3
"""Automated 3-stage (OFF -> COAST -> FULL) 10-minute-each bench characterization test."""

from __future__ import annotations

import argparse
import csv
import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def send_cmd(ip: str, q: str) -> None:
    with urllib.request.urlopen(f"http://{ip}/cmd?{q}", timeout=2.0) as resp:
        resp.read()


def poll_data(ip: str) -> dict:
    with urllib.request.urlopen(f"http://{ip}/data", timeout=2.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_stage(ip: str, name: str, cmd: str, minutes: float, out_dir: Path) -> Path:
    send_cmd(ip, "reset=1")
    time.sleep(0.2)
    send_cmd(ip, cmd)

    ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"test_{name}_{ts_tag}.csv"
    fields = [
        "ts_iso", "stage", "elapsed_s", "t_cold", "t_hot", "t_box", "t_amb", "rh",
        "v", "i", "p", "wh", "duty", "mode", "on", "fault", "up"
    ]

    duration_s = minutes * 60.0
    t0 = time.monotonic()
    end_t = t0 + duration_s
    print(f"\n=== STAGE [{name.upper()}] ({cmd}) for {minutes} min -> {out_path.name} ===")

    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        while time.monotonic() < end_t:
            loop_t = time.monotonic()
            try:
                d = poll_data(ip)
                elapsed = round(time.monotonic() - t0, 2)
                row = {k: d.get(k, "") for k in fields}
                row["ts_iso"] = datetime.now(timezone.utc).isoformat()
                row["stage"] = name
                row["elapsed_s"] = elapsed
                writer.writerow(row)
                f.flush()
                if int(elapsed) % 10 == 0:
                    print(
                        f"  [{name:5s} {elapsed:5.0f}/{duration_s:.0f}s] "
                        f"box={d.get('t_box')}C cold={d.get('t_cold')}C hot={d.get('t_hot')}C "
                        f"V={d.get('v')}V I={d.get('i')}A P={d.get('p')}W duty={d.get('duty')}%"
                    )
                if d.get("fault", 0) != 0:
                    print(f"  [ALERT] fault={d.get('fault')} at {elapsed:.0f}s!")
                if float(d.get("v", 0)) < 8.0:
                    print(f"  [ALERT] Low bus voltage V={d.get('v')}V at {elapsed:.0f}s!")
                if float(d.get("duty", 0)) > 0 and float(d.get("i", 0)) < 0.2:
                    print(f"  [ALERT] duty={d.get('duty')}% but I={d.get('i')}A (check Peltier wire!)")
                if float(d.get("t_hot", 0)) > 55.0:
                    print(f"  [ALERT] Hot heatsink t_hot={d.get('t_hot')}C > 55C!")
            except Exception as exc:
                print(f"  [WARN] poll error: {exc}")
            time.sleep(max(0.1, 1.0 - (time.monotonic() - loop_t)))

    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Run automated 3-stage Aervyra bench tests")
    parser.add_argument("--ip", default="192.168.0.107")
    parser.add_argument("--off-minutes", type=float, default=2.5, help="Minutes for Stage 1 OFF (default 2.5)")
    parser.add_argument("--minutes", type=float, default=10.0, help="Minutes for COAST and FULL (default 10)")
    args = parser.parse_args()

    out_dir = Path("data/bench_logs")
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        run_stage(args.ip, "1_off", "mode=off", args.off_minutes, out_dir)
        run_stage(args.ip, "2_coast", "mode=coast", args.minutes, out_dir)
        run_stage(args.ip, "3_full", "mode=full", args.minutes, out_dir)
    finally:
        try:
            send_cmd(args.ip, "mode=off")
            print("\n=== ALL 3 TESTS COMPLETE! Peltier safely turned OFF. ===")
        except Exception:
            pass


if __name__ == "__main__":
    main()
