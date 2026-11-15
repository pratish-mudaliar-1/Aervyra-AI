"""
aervyra/ingest.py
-----------------
Live ingestion service for the Peltier bench ESP32.

Runs in a background thread at 1 Hz. For each device in devices.yaml:
  1. Poll HttpPlant.read() with timeout < 800 ms.
  2. Timestamp from host clock.
  3. Detect device resets (up or wh decreases) → new segment_id.
  4. Compute wh_delta_corrected within-segment only.
  5. Compute cost_rs = wh_delta_corrected/1000 * tariff(ts).
  6. Append raw JSON response + host timestamps to data/raw/<device_id>.jsonl.
  7. Write Reading v2 to SQLite (WAL mode, single writer).
  8. Update poll-health state (CONNECTED/DEGRADED/LOST).
  9. Broadcast to SSE subscribers.

Missed polls are counted and logged; never back-filled or interpolated.
No catch-up bursts after reconnect.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from aervyra.interfaces import LinkState, Reading

logger = logging.getLogger(__name__)


class PollHealthTracker:
    """
    Tracks poll success rate over a sliding window.
    Returns LinkState based on success rate and age of last good sample.
    """

    def __init__(
        self,
        window_size: int = 60,
        degraded_below_pct: float = 80.0,
        lost_after_s: float = 10.0,
    ) -> None:
        self._window: list[bool] = []
        self._window_size = window_size
        self._degraded_below_pct = degraded_below_pct
        self._lost_after_s = lost_after_s
        self._last_good_ts: Optional[datetime] = None
        self._missed_polls: int = 0

    def record(self, success: bool) -> None:
        self._window.append(success)
        if len(self._window) > self._window_size:
            self._window.pop(0)
        if success:
            self._last_good_ts = datetime.now(timezone.utc)
        else:
            self._missed_polls += 1

    @property
    def missed_polls(self) -> int:
        return self._missed_polls

    @property
    def link_state(self) -> LinkState:
        if self._last_good_ts is None:
            return LinkState.LOST
        age_s = (datetime.now(timezone.utc) - self._last_good_ts).total_seconds()
        if age_s > self._lost_after_s:
            return LinkState.LOST
        if not self._window:
            return LinkState.LOST
        success_pct = 100.0 * sum(self._window) / len(self._window)
        if success_pct < self._degraded_below_pct:
            return LinkState.DEGRADED
        return LinkState.CONNECTED

    @property
    def age_of_last_good_s(self) -> Optional[float]:
        if self._last_good_ts is None:
            return None
        return (datetime.now(timezone.utc) - self._last_good_ts).total_seconds()


class RawJsonlWriter:
    """
    Append-only JSONL writer for raw firmware responses and host timestamps.
    One file per device: data/raw/<device_id>.jsonl
    """

    def __init__(self, raw_dir: str, device_id: str) -> None:
        self._path = Path(raw_dir) / f"{device_id}.jsonl"
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def append(
        self,
        ts_req: datetime,
        ts_resp: datetime,
        raw_record: dict[str, Any],
    ) -> None:
        line = json.dumps({
            "ts_host_request": ts_req.isoformat(),
            "ts_host_response": ts_resp.isoformat(),
            "raw": raw_record,
        }, separators=(",", ":"))
        with self._lock:
            with self._path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")


class IngestService:
    """
    Background polling loop for one ESP32 device.
    """

    def __init__(
        self,
        device_id: str,
        plant: Any,
        db_path: str = "data/aervyra.db",
        raw_dir: str = "data/raw",
        tariff_fn: Optional[Callable[[datetime], float]] = None,
        on_reading: Optional[Callable[[Reading], None]] = None,
        poll_interval_s: float = 1.0,
        window_size: int = 60,
        degraded_below_pct: float = 80.0,
        lost_after_s: float = 10.0,
        wh_power_xcheck_tol_pct: float = 10.0,
    ) -> None:
        self.device_id = device_id
        self._plant = plant
        self._db_path = db_path
        self._tariff_fn = tariff_fn or (lambda ts: 7.0)
        self._on_reading = on_reading
        self._poll_interval_s = poll_interval_s
        self._wh_xcheck_tol_pct = wh_power_xcheck_tol_pct

        self._health = PollHealthTracker(window_size, degraded_below_pct, lost_after_s)
        self._raw_writer = RawJsonlWriter(raw_dir, device_id)

        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._latest_reading: Optional[Reading] = None
        self._lock = threading.Lock()

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name=f"ingest-{self.device_id}",
            daemon=True,
        )
        self._thread.start()
        logger.info("IngestService started for device %s", self.device_id)

    def stop(self, timeout_s: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout_s)
        self._plant.close()
        logger.info("IngestService stopped for device %s", self.device_id)

    @property
    def link_state(self) -> LinkState:
        return self._health.link_state

    @property
    def missed_polls(self) -> int:
        return self._health.missed_polls

    @property
    def latest_reading(self) -> Optional[Reading]:
        with self._lock:
            return self._latest_reading

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            loop_start = time.monotonic()
            try:
                self._poll_once()
            except Exception as exc:
                logger.exception("IngestService error on %s: %s", self.device_id, exc)
                self._health.record(False)

            elapsed = time.monotonic() - loop_start
            sleep_s = max(0.0, self._poll_interval_s - elapsed)
            self._stop_event.wait(timeout=sleep_s)

    def _poll_once(self) -> None:
        reading = self._plant.read()
        success = math.isfinite(reading.t_cold) and math.isfinite(reading.t_hot)
        self._health.record(success)

        if not success:
            logger.debug("IngestService %s: poll failed", self.device_id)
            return

        # Compute cost_rs from tariff
        try:
            tariff_rate = self._tariff_fn(reading.ts)
            cost_rs = (reading.wh_delta_corrected / 1000.0) * tariff_rate
        except Exception:
            cost_rs = 0.0

        # Wh vs Power integration cross-check
        expected_wh = reading.p * (self._poll_interval_s / 3600.0)
        if reading.wh_delta_corrected > 0 and expected_wh > 0:
            diff_pct = abs(reading.wh_delta_corrected - expected_wh) / expected_wh * 100.0
            if diff_pct > self._wh_xcheck_tol_pct:
                logger.warning(
                    "IngestService %s: wh/p cross-check diff=%.1f%% (measured=%.4f Wh, expected=%.4f Wh)",
                    self.device_id, diff_pct, reading.wh_delta_corrected, expected_wh
                )

        reading = dataclasses.replace(reading, cost_rs=cost_rs)

        # Write to append-only raw JSONL
        self._raw_writer.append(
            reading.ts_host_request,
            reading.ts_host_response,
            _reading_to_dict(reading),
        )

        # Write to SQLite
        self._write_db(reading)

        with self._lock:
            self._latest_reading = reading

        if self._on_reading is not None:
            try:
                self._on_reading(reading)
            except Exception as exc:
                logger.debug("on_reading callback exception: %s", exc)

    def _write_db(self, reading: Reading) -> None:
        try:
            conn = sqlite3.connect(self._db_path, timeout=10.0)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("""
                INSERT OR IGNORE INTO readings_v2 (
                    device_id, segment_id, source,
                    ts, ts_host_request, ts_host_response, poll_latency_ms,
                    up, t_cold, t_hot, t_amb, rh, rh_age_s,
                    v, i, p, wh, wh_delta_corrected,
                    duty, mode, on_flag, fault, fault_name, rpm,
                    delta_t, cost_rs,
                    valid_t_cold, valid_t_hot, valid_t_amb, valid_rh,
                    valid_v, valid_i, valid_p, valid_fault, valid_up,
                    is_stale, rejection_reasons
                ) VALUES (
                    ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                )
            """, (
                reading.device_id, reading.segment_id, reading.source,
                reading.ts.isoformat(),
                reading.ts_host_request.isoformat(),
                reading.ts_host_response.isoformat(),
                reading.poll_latency_ms,
                reading.up, reading.t_cold, reading.t_hot, reading.t_amb,
                reading.rh, reading.rh_age_s,
                reading.v, reading.i, reading.p, reading.wh, reading.wh_delta_corrected,
                reading.duty, reading.mode, reading.on, reading.fault,
                reading.fault_name, reading.rpm,
                reading.delta_t, reading.cost_rs,
                int(reading.valid_flags.get("t_cold_ok", False)),
                int(reading.valid_flags.get("t_hot_ok", False)),
                int(reading.valid_flags.get("t_amb_ok", False)),
                int(reading.valid_flags.get("rh_ok", True)),
                int(reading.valid_flags.get("v_ok", False)),
                int(reading.valid_flags.get("i_ok", False)),
                int(reading.valid_flags.get("p_ok", False)),
                int(reading.valid_flags.get("fault_ok", False)),
                int(reading.valid_flags.get("up_ok", True)),
                int(reading.is_stale),
                json.dumps(reading.rejection_reasons),
            ))
            conn.commit()
            conn.close()
        except Exception as exc:
            logger.error("IngestService DB write error (%s): %s", self.device_id, exc)


class IngestManager:
    """Manages IngestServices across all configured devices."""

    def __init__(self) -> None:
        self._services: dict[str, IngestService] = {}

    def add(self, service: IngestService) -> None:
        self._services[service.device_id] = service

    def start_all(self) -> None:
        for svc in self._services.values():
            svc.start()

    def stop_all(self) -> None:
        for svc in self._services.values():
            svc.stop()

    def get(self, device_id: str) -> Optional[IngestService]:
        return self._services.get(device_id)

    def all_link_states(self) -> dict[str, LinkState]:
        return {did: svc.link_state for did, svc in self._services.items()}

    def latest_readings(self) -> dict[str, Optional[Reading]]:
        return {did: svc.latest_reading for did, svc in self._services.items()}

    @classmethod
    def from_devices_yaml(
        cls,
        devices_yaml_path: str,
        db_path: str,
        raw_dir: str,
        tariff_fn: Callable[[datetime], float],
        on_reading: Optional[Callable[[Reading], None]] = None,
        actuation_enabled: bool = False,
    ) -> "IngestManager":
        import yaml
        from aervyra.plant.http_plant import HttpPlant

        manager = cls()
        with open(devices_yaml_path, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}

        for dev in cfg.get("devices", []):
            if not dev.get("enabled", True):
                continue
            plant = HttpPlant(
                device_id=dev["device_id"],
                base_url=dev["base_url"],
                http_timeout_ms=dev.get("http_timeout_ms", 700),
                actuation_enabled=actuation_enabled,
                poll_interval_s=dev.get("poll_interval_s", 1.0),
                reconnect_backoff_s=dev.get("reconnect_backoff_s", 2.0),
                max_backoff_s=dev.get("max_backoff_s", 30.0),
            )
            svc = IngestService(
                device_id=dev["device_id"],
                plant=plant,
                db_path=db_path,
                raw_dir=raw_dir,
                tariff_fn=tariff_fn,
                on_reading=on_reading,
                poll_interval_s=dev.get("poll_interval_s", 1.0),
            )
            manager.add(svc)

        return manager


def _reading_to_dict(r: Reading) -> dict[str, Any]:
    return {
        "device_id": r.device_id,
        "segment_id": r.segment_id,
        "source": r.source,
        "ts": r.ts.isoformat(),
        "poll_latency_ms": r.poll_latency_ms,
        "up": r.up,
        "t_cold": r.t_cold,
        "t_hot": r.t_hot,
        "t_amb": r.t_amb,
        "rh": r.rh,
        "rh_age_s": r.rh_age_s,
        "v": r.v,
        "i": r.i,
        "p": r.p,
        "wh": r.wh,
        "wh_delta_corrected": r.wh_delta_corrected,
        "duty": r.duty,
        "mode": r.mode,
        "on": r.on,
        "fault": r.fault,
        "fault_name": r.fault_name,
        "rpm": r.rpm,
        "delta_t": r.delta_t,
        "cost_rs": r.cost_rs,
        "valid_flags": r.valid_flags,
        "is_stale": r.is_stale,
        "rejection_reasons": r.rejection_reasons,
    }
