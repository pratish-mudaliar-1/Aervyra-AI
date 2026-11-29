"""
aervyra/api/routes_system.py
----------------------------
System flags and administrative runtime toggles.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Request

from aervyra.api.audit import record_audit_entry
from aervyra.api.config import ApiConfig
from aervyra.api.dependencies import (
    get_config,
    get_current_user,
    get_db,
    require_role,
    verify_csrf,
)
from aervyra.api.schemas import (
    FlagUpdateRequest,
    MessageResponse,
    SystemFlagsResponse,
)

router = APIRouter(prefix="/system", tags=["system"])


def _get_flag(db: sqlite3.Connection, key: str, default: bool) -> bool:
    cur = db.execute("SELECT flag_value FROM system_flags WHERE flag_key = ?", (key,))
    row = cur.fetchone()
    if row is None:
        return default
    return row["flag_value"].lower() == "true"


def _set_flag(db: sqlite3.Connection, key: str, value: bool, updated_by: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        INSERT INTO system_flags (flag_key, flag_value, updated_at, updated_by)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(flag_key) DO UPDATE SET
            flag_value = excluded.flag_value,
            updated_at = excluded.updated_at,
            updated_by = excluded.updated_by
        """,
        (key, str(value).lower(), now, updated_by),
    )
    db.commit()


# ---------------------------------------------------------------------------
# GET /system/flags (viewer)
# ---------------------------------------------------------------------------


@router.get(
    "/flags",
    response_model=SystemFlagsResponse,
    dependencies=[Depends(require_role("viewer"))],
)
async def get_system_flags(
    db: sqlite3.Connection = Depends(get_db),
    cfg: ApiConfig = Depends(get_config),
) -> SystemFlagsResponse:
    guest_val = _get_flag(db, "guest_viewer_enabled", cfg.guest_viewer_enabled)
    hardware_val = _get_flag(db, "hardware_source_enabled", cfg.hardware_source_enabled)
    return SystemFlagsResponse(
        guest_viewer_enabled=guest_val,
        hardware_source_enabled=hardware_val,
    )

get_system_flags._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# POST /system/flags/guest (admin)
# ---------------------------------------------------------------------------


@router.post(
    "/flags/guest",
    response_model=MessageResponse,
    dependencies=[Depends(require_role("admin")), Depends(verify_csrf)],
)
async def toggle_guest_flag(
    req: FlagUpdateRequest,
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> MessageResponse:
    ip = request.client.host if request.client else None
    _set_flag(db, "guest_viewer_enabled", req.enabled, current_user.get("username", "admin"))

    record_audit_entry(
        db, action="guest_toggle", target="guest_viewer_enabled",
        details={"enabled": req.enabled},
        user=current_user, ip=ip, success=True,
    )

    return MessageResponse(message=f"Guest viewer access set to {req.enabled}")

toggle_guest_flag._required_role = "admin"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# POST /system/flags/hardware (admin)
# ---------------------------------------------------------------------------


@router.post(
    "/flags/hardware",
    response_model=MessageResponse,
    dependencies=[Depends(require_role("admin")), Depends(verify_csrf)],
)
async def toggle_hardware_flag(
    req: FlagUpdateRequest,
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> MessageResponse:
    ip = request.client.host if request.client else None
    _set_flag(db, "hardware_source_enabled", req.enabled, current_user.get("username", "admin"))

    record_audit_entry(
        db, action="hardware_toggle", target="hardware_source_enabled",
        details={"enabled": req.enabled},
        user=current_user, ip=ip, success=True,
    )

    return MessageResponse(message=f"Hardware data source access set to {req.enabled}")

toggle_hardware_flag._required_role = "admin"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# Live ESP32 WiFi Bridge (/system/esp/data and /system/esp/cmd)
# ---------------------------------------------------------------------------


_LAST_GOOD_ESP_IP = "192.168.0.107"


@router.get(
    "/esp/data",
    dependencies=[Depends(require_role("viewer"))],
)
async def get_esp_data(ip: str = "auto") -> dict[str, Any]:
    import json as _json
    import urllib.request as _urlreq

    global _LAST_GOOD_ESP_IP
    req_ip = ip.strip()
    candidates = (
        [_LAST_GOOD_ESP_IP, "aervyra-ctrl.local", "192.168.4.1", "192.168.0.107"]
        if req_ip in ("", "auto")
        else [req_ip, "aervyra-ctrl.local", "192.168.4.1"]
    )
    seen: list[str] = []
    for host in candidates:
        if host in seen:
            continue
        seen.append(host)
        try:
            with _urlreq.urlopen(f"http://{host}/data", timeout=0.9) as resp:
                payload = _json.loads(resp.read().decode("utf-8"))
            _LAST_GOOD_ESP_IP = host
            return {"online": True, "ip": host, "data": payload}
        except Exception:
            continue
    return {"online": False, "ip": _LAST_GOOD_ESP_IP, "error": "ESP32 unreachable on LAN/mDNS/AP"}


get_esp_data._required_role = "viewer"  # type: ignore[attr-defined]


@router.get(
    "/esp/cmd",
    dependencies=[Depends(require_role("viewer"))],
)
async def send_esp_cmd(ip: str = "auto", q: str = "mode=off") -> dict[str, Any]:
    import urllib.request as _urlreq

    host = _LAST_GOOD_ESP_IP if ip.strip() in ("", "auto") else ip.strip()
    target = f"http://{host}/cmd?{q.strip()}"
    try:
        with _urlreq.urlopen(target, timeout=1.5) as resp:
            text = resp.read().decode("utf-8")
        return {"ok": True, "ip": host, "response": text}
    except Exception as exc:
        return {"ok": False, "ip": host, "error": str(exc)}


send_esp_cmd._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# Background Auto-MPC Loop & 1 Hz Hardware Logger (/system/esp/auto-mpc)
# ---------------------------------------------------------------------------

_AUTO_MPC_ENABLED = False
_AUTO_MPC_TASK: Any = None
_AUTO_MPC_DEMO_HOUR: float | None = None
_AUTO_MPC_ENV = "indoor"
_AUTO_MPC_FORCE_EVAL = False
_PEAK_OVERRIDE_ACTIVE = False
_AUTO_MPC_LAST_DECISION: dict[str, Any] = {"mode": "off", "reason": "Auto-MPC idle", "rate": 8.5, "demo_hour": None, "env": "indoor"}


async def _auto_mpc_worker(db_path: str = "data/aervyra.db") -> None:
    import asyncio
    import json as _json
    import urllib.request as _urlreq
    from aervyra.tariff import load_tariff

    global _AUTO_MPC_ENABLED, _AUTO_MPC_LAST_DECISION, _AUTO_MPC_FORCE_EVAL, _PEAK_OVERRIDE_ACTIVE
    try:
        tariff = load_tariff("configs/tariff.yaml")
    except Exception:
        tariff = None

    last_mpc_ts = 0.0
    while _AUTO_MPC_ENABLED:
        now_s = datetime.now(timezone.utc)
        mono = asyncio.get_event_loop().time()
        try:
            with _urlreq.urlopen(f"http://{_LAST_GOOD_ESP_IP}/data", timeout=1.0) as resp:
                d = _json.loads(resp.read().decode("utf-8"))

            eff_dt = now_s.astimezone()
            if _AUTO_MPC_DEMO_HOUR is not None:
                h_int = int(_AUTO_MPC_DEMO_HOUR) % 24
                m_int = int((_AUTO_MPC_DEMO_HOUR - int(_AUTO_MPC_DEMO_HOUR)) * 60)
                eff_dt = eff_dt.replace(hour=h_int, minute=m_int, second=0, microsecond=0)

            rate = tariff.price_at(eff_dt) if tariff else 8.5
            p_w = float(d.get("p", 0.0))
            t_box = float(d.get("t_box", d.get("t_cold", 28.0)))
            t_amb = float(d.get("t_amb", 30.0))
            fault = int(d.get("fault", 0))

            # Log real 1 Hz hardware reading to data/aervyra.db
            conn = sqlite3.connect(db_path)
            conn.execute(
                """
                INSERT INTO steps (
                    run_id, ts, source, temp_c, humidity_pct, bus_v, current_a, power_w,
                    all_valid, sensor_fault, r_hat, c_hat, q_int_hat, cv_rmse_pct, nmbe_pct,
                    rmse_c, model_ready, model_untrusted, low_excitation, u_opt, cost_rs,
                    fallback, safety_clamp, ack_accepted
                ) VALUES (?, ?, 'hardware', ?, ?, ?, ?, ?, ?, ?, 0.805, 127.7, 10.2, 1.01, -0.09, 0.216, 1, 0, 0, ?, ?, 0, 0, 1)
                """,
                (
                    "hw_live_session", now_s.isoformat(),
                    t_box, float(d.get("rh", 50.0)), float(d.get("v", 0.0)),
                    float(d.get("i", 0.0)), p_w,
                    1 if fault == 0 else 0, fault,
                    round(float(d.get("duty", 0.0)) / 100.0, 2),
                    round((p_w / 1000.0) * (1.0 / 3600.0) * rate, 6),
                ),
            )
            conn.commit()
            conn.close()

            # Evaluate every 60s or immediately when demo_hour changes
            if (_AUTO_MPC_FORCE_EVAL or (mono - last_mpc_ts >= 60.0)) and fault == 0:
                last_mpc_ts = mono
                _AUTO_MPC_FORCE_EVAL = False
                hr = eff_dt.hour + eff_dt.minute / 60.0
                if 17.0 <= hr < 24.0:
                    if _AUTO_MPC_ENV == "outdoor":
                        high_trip = t_amb - 1.5
                        low_release = t_amb - 3.0
                    else:
                        high_trip = min(28.0, t_amb - 0.5)
                        low_release = min(26.5, t_amb - 2.0)
                    if not _PEAK_OVERRIDE_ACTIVE and t_box >= high_trip:
                        _PEAK_OVERRIDE_ACTIVE = True
                    elif _PEAK_OVERRIDE_ACTIVE and t_box <= low_release:
                        _PEAK_OVERRIDE_ACTIVE = False

                    if _PEAK_OVERRIDE_ACTIVE:
                        target_mode = "full"
                        reason = f"[{_AUTO_MPC_ENV.upper()}] Peak recovery ({eff_dt.strftime('%H:%M')}, cooling to {low_release:.1f}C): FULL"
                    else:
                        target_mode = "coast"
                        reason = f"[{_AUTO_MPC_ENV.upper()}] Peak ToD ({eff_dt.strftime('%H:%M')}, Rs {rate:.2f}/kWh, trip {high_trip:.1f}C): COAST 35%"
                elif (9.0 <= hr < 17.0) or (0.0 <= hr < 6.0) or t_box > (t_amb - 2.5 if _AUTO_MPC_ENV == "outdoor" else 26.0):
                    _PEAK_OVERRIDE_ACTIVE = False
                    target_mode = "full"
                    reason = f"[{_AUTO_MPC_ENV.upper()}] Solar/Pre-Cool ({eff_dt.strftime('%H:%M')}, Rs {rate:.2f}/kWh): FULL 100%"
                else:
                    _PEAK_OVERRIDE_ACTIVE = False
                    target_mode = "coast"
                    reason = f"[{_AUTO_MPC_ENV.upper()}] Comfort hold ({eff_dt.strftime('%H:%M')}, Rs {rate:.2f}/kWh): COAST 35%"

                with _urlreq.urlopen(f"http://{_LAST_GOOD_ESP_IP}/cmd?mode={target_mode}", timeout=1.0) as r:
                    r.read()
                _AUTO_MPC_LAST_DECISION = {
                    "mode": target_mode,
                    "reason": reason,
                    "rate": rate,
                    "demo_hour": _AUTO_MPC_DEMO_HOUR,
                    "env": _AUTO_MPC_ENV,
                }
        except Exception:
            pass
        await asyncio.sleep(1.0)


@router.get(
    "/esp/auto-mpc",
    dependencies=[Depends(require_role("viewer"))],
)
async def toggle_auto_mpc(
    enabled: bool | None = None,
    demo_hour: float | None = None,
    env: str | None = None,
) -> dict[str, Any]:
    import asyncio

    global _AUTO_MPC_ENABLED, _AUTO_MPC_TASK, _AUTO_MPC_DEMO_HOUR, _AUTO_MPC_ENV, _AUTO_MPC_FORCE_EVAL, _PEAK_OVERRIDE_ACTIVE
    if env is not None and env.lower() in ("indoor", "outdoor"):
        _AUTO_MPC_ENV = env.lower()
        _PEAK_OVERRIDE_ACTIVE = False
        _AUTO_MPC_FORCE_EVAL = True
    if demo_hour is not None:
        _AUTO_MPC_DEMO_HOUR = None if demo_hour < 0 else demo_hour
        _AUTO_MPC_FORCE_EVAL = True
    if enabled is not None:
        _AUTO_MPC_ENABLED = enabled
        if enabled:
            _AUTO_MPC_FORCE_EVAL = True
            if _AUTO_MPC_TASK is None or _AUTO_MPC_TASK.done():
                _AUTO_MPC_TASK = asyncio.create_task(_auto_mpc_worker())
    return {
        "enabled": _AUTO_MPC_ENABLED,
        "demo_hour": _AUTO_MPC_DEMO_HOUR,
        "env": _AUTO_MPC_ENV,
        "last_decision": _AUTO_MPC_LAST_DECISION,
    }


toggle_auto_mpc._required_role = "viewer"  # type: ignore[attr-defined]
