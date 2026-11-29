#!/usr/bin/env python3
"""Log live Aervyra ESP32 telemetry (WiFi HTTP or USB Serial) to CSV for model identification."""

from __future__ import annotations

import argparse
import csv
import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def poll_http(ip: str) -> dict:
    with urllib.request.urlopen(f"http://{ip}/data", timeout=1.5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Log ESP32 telemetry to CSV")
    parser.add_argument("--ip", default="192.168.0.107", help="CTRL ESP32 IP")
    parser.add_argument("--label", default="test", help="Run label (e.g. off, coast, full)")
    parser.add_argument("--minutes", type=float, default=10.0, help="Duration in minutes")
    parser.add_argument("--interval", type=float, default=1.0, help="Sample interval in seconds")
    args = parser.parse_args()

    out_dir = Path("data/bench_logs")
    out_dir.mkdir(parents=True, exist_ok=True)
    ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"bench_{args.label}_{ts_tag}.csv"

    fields = [
        "ts_iso", "elapsed_s", "t_cold", "t_hot", "t_box", "t_amb", "rh",
        "v", "i", "p", "wh", "duty", "mode", "on", "fault", "up"
    ]

    end_t = time.monotonic() + args.minutes * 60.0
    t0 = time.monotonic()
    print(f"Logging http://{args.ip}/data for {args.minutes} min -> {out_path}")

    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        while time.monotonic() < end_t:
            loop_start = time.monotonic()
            try:
                d = poll_http(args.ip)
                elapsed = round(time.monotonic() - t0, 2)
                row = {k: d.get(k, "") for k in fields}
                row["ts_iso"] = datetime.now(timezone.utc).isoformat()
                row["elapsed_s"] = elapsed
                writer.writerow(row)
                f.flush()
                print(
                    f"[{elapsed:6.1f}s] box={d.get('t_box')}C cold={d.get('t_cold')}C "
                    f"hot={d.get('t_hot')}C amb={d.get('t_amb')}C P={d.get('p')}W duty={d.get('duty')}%"
                )
            except Exception as exc:
                print(f"[WARN] Poll failed: {exc}")
            sleep_s = max(0.05, args.interval - (time.monotonic() - loop_start))
            time.sleep(sleep_s)

    print(f"Done! Saved to {out_path}")


if __name__ == "__main__":
    main()
