"""
aervyra/plant/http_plant.py
----------------------------
HTTP plant adapter implementing PlantInterface for the Peltier bench ESP32.

The ESP32 serves JSON at GET http://<ip>/data, polled at 1 Hz.
The ESP32 has NO clock; the host adds timestamps.
Commands are GET /cmd?mode=off|coast|full  and optionally GET /cmd?reset=1.

Design rules:
  - One HTTP request in flight at a time.
  - Timeout < http_timeout_ms (config, < 800 ms).
  - Reconnect with exponential backoff (reconnect_backoff_s → max_backoff_s).
  - No catch-up bursts: missed polls are counted, never back-filled.
  - actuation_enabled=False (default): send() refuses and logs shadow mode.
"""

from __future__ import annotations

import json
import logging
import math
import time
import uuid
import urllib.request
import urllib.error
from datetime import datetime, timezone
from typing import Any, Optional

from aervyra.interfaces import (
    Ack,
    Command,
    LinkState,
    PlantInterface,
    Reading,
    fault_name as _lookup_fault_name,
)

logger = logging.getLogger(__name__)


class HttpPlant(PlantInterface):
    """
    HTTP adapter for the Peltier bench ESP32.

    Parameters
    ----------
    device_id         : identifier string from configs/devices.yaml
    base_url          : e.g. "http://192.168.0.108/data"
    http_timeout_ms   : HTTP request timeout in milliseconds (< 800)
    actuation_enabled : if False, send() refuses all commands (shadow mode)
    poll_interval_s   : target poll period [s]
    reconnect_backoff_s : initial backoff on failure [s]
    max_backoff_s     : maximum backoff cap [s]
    """

    def __init__(
        self,
        device_id: str = "peltier_a",
        base_url: str = "http://aervyra-ctrl.local/data",
        http_timeout_ms: int = 700,
        actuation_enabled: bool = False,
        poll_interval_s: float = 1.0,
        reconnect_backoff_s: float = 2.0,
        max_backoff_s: float = 30.0,
    ) -> None:
        self.device_id = device_id
        raw_url = base_url.rstrip("/")
        if raw_url.endswith("/data"):
            root = raw_url[:-5]
        else:
            root = raw_url

        self._data_url = root + "/data"
        self._cmd_url_base = root + "/cmd"

        self._timeout_s = max(0.1, http_timeout_ms / 1000.0)
        self._actuation_enabled = actuation_enabled
        self._poll_interval_s = poll_interval_s
        self._backoff_s = reconnect_backoff_s
        self._max_backoff_s = max_backoff_s
        self._current_backoff_s = reconnect_backoff_s

        # Segment & state tracking
        self._segment_id: str = str(uuid.uuid4())
        self._last_up: Optional[int] = None
        self._last_wh: Optional[float] = None
        self._last_rh: Optional[float] = None
        self._last_rh_update_ts: Optional[datetime] = None

        self._consecutive_errors: int = 0
        self._last_good_ts: Optional[datetime] = None
        self._cmd_seq: int = 0
        self._closed: bool = False

        # Diagnostic stats
        self.stats: dict[str, int] = {
            "polls_sent": 0,
            "polls_ok": 0,
            "polls_error": 0,
            "polls_timeout": 0,
            "resets_detected": 0,
            "commands_sent": 0,
            "commands_refused_shadow": 0,
        }

    # ------------------------------------------------------------------
    # PlantInterface Implementation
    # ------------------------------------------------------------------

    def read(self) -> Reading:
        """Perform one HTTP GET /data and return a Reading v2."""
        if self._closed:
            return self._error_reading("HttpPlant is closed")

        ts_req = datetime.now(timezone.utc)
        self.stats["polls_sent"] += 1

        try:
            req = urllib.request.Request(
                self._data_url,
                headers={"User-Agent": "Aervyra/2.0"},
            )
            with urllib.request.urlopen(req, timeout=self._timeout_s) as resp:
                raw_bytes = resp.read()
            ts_resp = datetime.now(timezone.utc)
            data: dict[str, Any] = json.loads(raw_bytes.decode("utf-8"))
        except urllib.error.URLError as exc:
            self.stats["polls_error"] += 1
            self._consecutive_errors += 1
            logger.warning("HttpPlant poll error (%s): %s", self.device_id, exc)
            return self._error_reading(f"HTTP error: {exc}")
        except TimeoutError:
            self.stats["polls_timeout"] += 1
            self._consecutive_errors += 1
            logger.warning("HttpPlant poll timeout (%s)", self.device_id)
            return self._error_reading("HTTP timeout")
        except Exception as exc:
            self.stats["polls_error"] += 1
            self._consecutive_errors += 1
            logger.warning("HttpPlant unexpected error (%s): %s", self.device_id, exc)
            return self._error_reading(f"Unexpected error: {exc}")

        self.stats["polls_ok"] += 1
        self._consecutive_errors = 0
        self._last_good_ts = ts_resp
        self._current_backoff_s = self._backoff_s

        return self._parse_payload(data, ts_req, ts_resp)

    def send(self, command: Command) -> Ack:
        """
        Transmit a Command to the plant.
        Returns Ack(accepted=False) when actuation_enabled=False (shadow mode).
        """
        self._cmd_seq += 1
        now = datetime.now(timezone.utc)

        if not self._actuation_enabled:
            reason = f"shadow mode: would have sent mode={command.mode}"
            logger.info("HttpPlant %s: %s", self.device_id, reason)
            self.stats["commands_refused_shadow"] += 1
            return Ack(ts=now, seq=command.seq, accepted=False, reason=reason)

        duty_val = getattr(command, "duty", None)
        if duty_val is not None:
            url = f"{self._cmd_url_base}?duty={max(0, min(100, int(duty_val)))}"
        else:
            url = f"{self._cmd_url_base}?mode={command.mode}"
        if command.reset:
            url += "&reset=1"

        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Aervyra/2.0"})
            with urllib.request.urlopen(req, timeout=self._timeout_s) as resp:
                resp.read()
            self.stats["commands_sent"] += 1
            return Ack(ts=now, seq=command.seq, accepted=True, reason="")
        except Exception as exc:
            reason = f"Command HTTP error: {exc}"
            logger.warning("HttpPlant %s: %s", self.device_id, reason)
            return Ack(ts=now, seq=command.seq, accepted=False, reason=reason)

    def heartbeat(self) -> LinkState:
        """Return link state based on recent poll health."""
        if self._last_good_ts is None:
            return LinkState.LOST
        age_s = (datetime.now(timezone.utc) - self._last_good_ts).total_seconds()
        if age_s > 10.0:
            return LinkState.LOST
        if self._consecutive_errors > 0:
            return LinkState.DEGRADED
        return LinkState.CONNECTED

    def close(self) -> None:
        """Idempotent close."""
        self._closed = True

    # ------------------------------------------------------------------
    # Internal Parser
    # ------------------------------------------------------------------

    def _parse_payload(
        self,
        data: dict[str, Any],
        ts_req: datetime,
        ts_resp: datetime,
    ) -> Reading:
        latency_ms = (ts_resp - ts_req).total_seconds() * 1000.0
        ts_mid = ts_req + (ts_resp - ts_req) / 2

        t_cold = float(data.get("t_cold", math.nan))
        t_hot = float(data.get("t_hot", math.nan))
        t_amb = float(data.get("t_amb", math.nan))

        rh_raw = data.get("rh")
        rh: Optional[float] = float(rh_raw) if rh_raw is not None else None

        v = float(data.get("v", 0.0))
        i = float(data.get("i", 0.0))
        p = float(data.get("p", 0.0))
        wh = float(data.get("wh", 0.0))

        duty = int(data.get("duty", 0))
        mode = int(data.get("mode", 0))
        on = int(data.get("on", 0))
        fault = int(data.get("fault", 0))
        rpm = int(data.get("rpm", 0))
        up = int(data.get("up", 0))

        # Reset Detection: if up decreases or wh decreases
        reset_detected = False
        if self._last_up is not None and up < self._last_up:
            reset_detected = True
        elif self._last_wh is not None and wh < self._last_wh:
            reset_detected = True

        if reset_detected:
            self._segment_id = str(uuid.uuid4())
            self.stats["resets_detected"] += 1
            logger.warning(
                "HttpPlant %s: device reset detected (up: %s -> %s, wh: %s -> %s). New segment_id=%s",
                self.device_id, self._last_up, up, self._last_wh, wh, self._segment_id
            )

        # Stale/duplicate detection: if up does not advance
        is_stale = (self._last_up is not None and up == self._last_up and not reset_detected)

        # wh_delta_corrected: strictly within segment
        if reset_detected or self._last_wh is None:
            wh_delta = 0.0
        else:
            wh_delta = max(0.0, wh - self._last_wh)

        # rh_age_s tracking
        if rh != self._last_rh:
            self._last_rh_update_ts = ts_resp
            self._last_rh = rh
        rh_age_s = 0.0
        if self._last_rh_update_ts is not None:
            rh_age_s = (ts_resp - self._last_rh_update_ts).total_seconds()

        # Update cache
        self._last_up = up
        self._last_wh = wh

        delta_t = t_hot - t_cold

        valid_flags = {
            "t_cold_ok": math.isfinite(t_cold) and t_cold not in (85.0, -127.0),
            "t_hot_ok": math.isfinite(t_hot) and t_hot not in (85.0, -127.0),
            "t_amb_ok": math.isfinite(t_amb) and t_amb not in (85.0, -127.0),
            "rh_ok": rh is None or (0.0 <= rh <= 100.0),
            "v_ok": math.isfinite(v) and v >= 0.0,
            "i_ok": math.isfinite(i) and i >= 0.0,
            "p_ok": math.isfinite(p) and p >= 0.0,
            "fault_ok": fault == 0,
            "up_ok": not is_stale,
            "ts_ok": True,
        }

        rejection_reasons: list[str] = []
        if reset_detected:
            rejection_reasons.append("device_reset_detected")
        if is_stale:
            rejection_reasons.append("stale_duplicate: up not advancing")
        if fault != 0:
            rejection_reasons.append(f"fault={fault} ({_lookup_fault_name(fault)})")

        return Reading(
            device_id=self.device_id,
            segment_id=self._segment_id,
            source="hardware",
            ts_host_request=ts_req,
            ts_host_response=ts_resp,
            ts=ts_mid,
            poll_latency_ms=latency_ms,
            up=up,
            t_cold=t_cold,
            t_hot=t_hot,
            t_amb=t_amb,
            rh=rh,
            rh_age_s=rh_age_s,
            v=v,
            i=i,
            p=p,
            wh=wh,
            wh_delta_corrected=wh_delta,
            delta_t=delta_t,
            cost_rs=0.0,
            duty=duty,
            mode=mode,
            on=on,
            fault=fault,
            fault_name=_lookup_fault_name(fault),
            rpm=rpm,
            valid_flags=valid_flags,
            is_stale=is_stale,
            rejection_reasons=rejection_reasons,
        )

    def _error_reading(self, reason: str) -> Reading:
        now = datetime.now(timezone.utc)
        return Reading(
            device_id=self.device_id,
            segment_id=self._segment_id,
            source="hardware",
            ts_host_request=now,
            ts_host_response=now,
            ts=now,
            poll_latency_ms=0.0,
            up=self._last_up or 0,
            t_cold=math.nan,
            t_hot=math.nan,
            t_amb=math.nan,
            rh=None,
            rh_age_s=0.0,
            v=0.0,
            i=0.0,
            p=0.0,
            wh=0.0,
            wh_delta_corrected=0.0,
            delta_t=math.nan,
            cost_rs=0.0,
            duty=0,
            mode=0,
            on=0,
            fault=0,
            fault_name="ok",
            rpm=0,
            valid_flags={
                "t_cold_ok": False,
                "t_hot_ok": False,
                "t_amb_ok": False,
                "rh_ok": False,
                "v_ok": False,
                "i_ok": False,
                "p_ok": False,
                "fault_ok": False,
                "up_ok": False,
                "ts_ok": False,
            },
            is_stale=False,
            rejection_reasons=[reason],
        )
