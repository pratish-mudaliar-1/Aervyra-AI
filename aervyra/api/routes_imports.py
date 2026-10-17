"""
aervyra/api/routes_imports.py
-----------------------------
Sensor data import engine with validation, immutable batches,
and rejected-row retention (Engineer role required).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status

from aervyra.api.audit import record_audit_entry
from aervyra.api.auth import Role
from aervyra.api.dependencies import get_current_user, get_db, require_role, verify_csrf
from aervyra.api.schemas import (
    ImportBatchResponse,
    ImportReportResponse,
    MessageResponse,
    RejectedRowItem,
)
from aervyra.config import Ina226Config, SensorConfig
from aervyra.interfaces import DataSource, Reading
from aervyra.spatial.service import invalidate_spatial_cache
from aervyra.validation import Validator

router = APIRouter(prefix="/imports", tags=["Imports"])


def _get_validator(is_hardware: bool = False) -> Validator:
    sc = SensorConfig(
        ds18b20_reject_values=[85.0, -127.0],
        ds18b20_min_c=-55.0,
        ds18b20_max_c=125.0,
        dht22_min_humidity=0.0,
        dht22_max_humidity=100.0,
        max_bad_reads_before_fault=3,
        max_seq_gap=1000,
        max_stale_ts_s=86400.0 * 365.0 * 10.0,
    )
    ic = Ina226Config(shunt_ohm=0.010, max_bus_v=36.0, max_shunt_mv=81.92)
    return Validator(sc, ic)



# ---------------------------------------------------------------------------
# POST /imports
# ---------------------------------------------------------------------------


@router.post(
    "",
    response_model=ImportBatchResponse,
    dependencies=[Depends(require_role(Role.ENGINEER)), Depends(verify_csrf)],
    summary="Upload sensor CSV dataset with validation and rejected-row retention",
)
async def upload_import_batch(
    request: Request,
    file: UploadFile = File(...),
    source: str = Form("simulator"),
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> ImportBatchResponse:
    username = current_user.get("username", "unknown")
    ip = request.client.host if request.client else None

    src_lower = source.strip().lower()
    if src_lower not in ("simulator", "hardware"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Source must be 'simulator' or 'hardware'.",
        )

    content = await file.read()
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty.")

    # Calculate SHA-256
    sha256 = hashlib.sha256(content).hexdigest()
    batch_id = f"batch-{uuid.uuid4().hex[:8]}"

    # Save raw file
    raw_dir = Path("data/imports")
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_path = raw_dir / f"{batch_id}.csv"
    raw_path.write_bytes(content)

    # Parse and validate CSV
    validators: dict[str, Validator] = {}
    text_content = content.decode("utf-8", errors="replace")
    reader = csv.reader(io.StringIO(text_content))

    try:
        header = next(reader)
    except StopIteration:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CSV file has no header row.")

    # Normalise header names
    header_clean = [h.strip().lower() for h in header]
    required_cols = {"temp_c", "humidity_pct", "bus_v", "current_a", "power_w"}
    if not required_cols.issubset(set(header_clean)):
        missing = required_cols - set(header_clean)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"CSV missing mandatory columns: {missing}",
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        INSERT INTO import_batches (
            batch_id, uploader, uploaded_at, file_name, file_sha256,
            total_rows, accepted_rows, rejected_rows, source, is_active, raw_file_path
        ) VALUES (?, ?, ?, ?, ?, 0, 0, 0, ?, 1, ?)
        """,
        (
            batch_id,
            username,
            now_iso,
            file.filename or "upload.csv",
            sha256,
            src_lower,
            str(raw_path.as_posix()),
        ),
    )

    total_rows = 0
    accepted_rows = 0
    rejected_rows = 0

    col_map = {col: i for i, col in enumerate(header_clean)}

    for row_idx, row in enumerate(reader, start=1):
        total_rows += 1
        raw_line = ",".join(row)
        reasons: list[str] = []

        if len(row) < len(required_cols):
            reasons.append("Row has fewer columns than required")
            rejected_rows += 1
            db.execute(
                "INSERT INTO rejected_rows (batch_id, row_index, raw_csv_line, rejection_reasons) VALUES (?, ?, ?, ?)",
                (batch_id, row_idx, raw_line, json.dumps(reasons)),
            )
            continue

        try:
            temp_c = float(row[col_map["temp_c"]])
            humidity_pct = float(row[col_map["humidity_pct"]])
            bus_v = float(row[col_map["bus_v"]])
            current_a = float(row[col_map["current_a"]])
            power_w = float(row[col_map["power_w"]])
        except (ValueError, IndexError) as exc:
            reasons.append(f"Non-numeric field: {exc}")
            rejected_rows += 1
            db.execute(
                "INSERT INTO rejected_rows (batch_id, row_index, raw_csv_line, rejection_reasons) VALUES (?, ?, ?, ?)",
                (batch_id, row_idx, raw_line, json.dumps(reasons)),
            )
            continue

        # Timestamps and seq
        ts_str = row[col_map["ts"]] if "ts" in col_map else datetime.now(timezone.utc).isoformat()
        try:
            dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        except Exception:
            dt = datetime.now(timezone.utc)
            reasons.append(f"Invalid timestamp format '{ts_str}'")

        seq = int(row[col_map["seq"]]) if "seq" in col_map and row[col_map["seq"]].isdigit() else row_idx

        data_source = DataSource.SIMULATOR if src_lower == "simulator" else DataSource.HARDWARE
        reading = Reading(
            ts=dt,
            seq=seq,
            temp_c=temp_c,
            humidity_pct=humidity_pct,
            bus_v=bus_v,
            current_a=current_a,
            power_w=power_w,
            valid_flags={
                "temp_ok": True,
                "humidity_ok": True,
                "bus_v_ok": True,
                "current_ok": True,
                "power_ok": True,
                "seq_ok": True,
                "ts_ok": True,
            },
            source=data_source,
        )

        row_sensor_id = row[col_map["sensor_id"]].strip() if "sensor_id" in col_map else "imported"
        if row_sensor_id not in validators:
            validators[row_sensor_id] = _get_validator(is_hardware=(src_lower == "hardware"))
        val = validators[row_sensor_id]

        v_res = val.validate(reading)
        if not v_res.is_valid:
            reasons.extend(v_res.reasons)

        if reasons:
            rejected_rows += 1
            db.execute(
                "INSERT INTO rejected_rows (batch_id, row_index, raw_csv_line, rejection_reasons) VALUES (?, ?, ?, ?)",
                (batch_id, row_idx, raw_line, json.dumps(reasons)),
            )
        else:
            accepted_rows += 1
            row_ambient_c = None
            if "ambient_c" in col_map:
                try:
                    row_ambient_c = float(row[col_map["ambient_c"]])
                except (ValueError, TypeError):
                    pass
            elif "temp_ambient" in col_map:
                try:
                    row_ambient_c = float(row[col_map["temp_ambient"]])
                except (ValueError, TypeError):
                    pass

            db.execute(
                """
                INSERT INTO import_rows (
                    batch_id, row_index, ts, seq, temp_c, humidity_pct,
                    bus_v, current_a, power_w, ambient_c, sensor_id, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    row_idx,
                    ts_str,
                    seq,
                    temp_c,
                    humidity_pct,
                    bus_v,
                    current_a,
                    power_w,
                    row_ambient_c,
                    row_sensor_id,
                    src_lower,
                ),
            )

    # Update counts on batch
    db.execute(
        """
        UPDATE import_batches
        SET total_rows = ?, accepted_rows = ?, rejected_rows = ?
        WHERE batch_id = ?
        """,
        (total_rows, accepted_rows, rejected_rows, batch_id),
    )
    db.commit()
    invalidate_spatial_cache()

    record_audit_entry(
        db,
        action="import_batch_uploaded",
        target=batch_id,
        details={
            "file_name": file.filename,
            "total_rows": total_rows,
            "accepted_rows": accepted_rows,
            "rejected_rows": rejected_rows,
            "source": src_lower,
        },
        user=current_user,
        source_context=src_lower,
        ip=ip,
        success=True,
    )

    return ImportBatchResponse(
        batch_id=batch_id,
        uploader=username,
        uploaded_at=now_iso,
        file_name=file.filename or "upload.csv",
        file_sha256=sha256,
        total_rows=total_rows,
        accepted_rows=accepted_rows,
        rejected_rows=rejected_rows,
        source=src_lower,
        is_active=True,
    )


upload_import_batch._required_role = "engineer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /imports
# ---------------------------------------------------------------------------


@router.get(
    "",
    response_model=list[ImportBatchResponse],
    dependencies=[Depends(require_role(Role.ENGINEER))],
    summary="List uploaded sensor batches and their status",
)
def list_import_batches(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: sqlite3.Connection = Depends(get_db),
) -> list[ImportBatchResponse]:
    rows = db.execute(
        """
        SELECT batch_id, uploader, uploaded_at, file_name, file_sha256,
               total_rows, accepted_rows, rejected_rows, source, is_active
        FROM import_batches
        ORDER BY uploaded_at DESC
        LIMIT ? OFFSET ?
        """,
        (limit, offset),
    ).fetchall()

    return [
        ImportBatchResponse(
            batch_id=r["batch_id"],
            uploader=r["uploader"],
            uploaded_at=r["uploaded_at"],
            file_name=r["file_name"],
            file_sha256=r["file_sha256"],
            total_rows=r["total_rows"],
            accepted_rows=r["accepted_rows"],
            rejected_rows=r["rejected_rows"],
            source=r["source"],
            is_active=bool(r["is_active"]),
        )
        for r in rows
    ]


list_import_batches._required_role = "engineer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /imports/{batch_id}/report
# ---------------------------------------------------------------------------


@router.get(
    "/{batch_id}/report",
    response_model=ImportReportResponse,
    dependencies=[Depends(require_role(Role.ENGINEER))],
    summary="Detailed validation report for an import batch",
)
def get_import_report(
    batch_id: str,
    db: sqlite3.Connection = Depends(get_db),
) -> ImportReportResponse:
    cur = db.execute("SELECT * FROM import_batches WHERE batch_id = ?", (batch_id,))
    batch = cur.fetchone()
    if not batch:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Batch '{batch_id}' not found.")

    total = batch["total_rows"]
    rej_count = batch["rejected_rows"]
    rate = (rej_count / total * 100.0) if total > 0 else 0.0

    rej_rows = db.execute(
        """
        SELECT row_index, raw_csv_line, rejection_reasons
        FROM rejected_rows
        WHERE batch_id = ?
        ORDER BY row_index ASC
        LIMIT 100
        """,
        (batch_id,),
    ).fetchall()

    rejected_samples: list[RejectedRowItem] = []
    for r in rej_rows:
        reasons = []
        try:
            reasons = json.loads(r["rejection_reasons"])
        except Exception:
            reasons = [r["rejection_reasons"]]
        rejected_samples.append(
            RejectedRowItem(
                row_index=r["row_index"],
                raw_csv_line=r["raw_csv_line"],
                rejection_reasons=reasons,
            )
        )

    return ImportReportResponse(
        batch_id=batch["batch_id"],
        file_name=batch["file_name"],
        source=batch["source"],
        total_rows=total,
        accepted_rows=batch["accepted_rows"],
        rejected_rows=rej_count,
        rejection_rate_pct=round(rate, 2),
        is_active=bool(batch["is_active"]),
        rejected_samples=rejected_samples,
    )


get_import_report._required_role = "engineer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# POST /imports/{batch_id}/deactivate
# ---------------------------------------------------------------------------


@router.post(
    "/{batch_id}/deactivate",
    response_model=MessageResponse,
    dependencies=[Depends(require_role(Role.ENGINEER)), Depends(verify_csrf)],
    summary="Deactivate an import batch (Engineer: own batches; Admin: any batch)",
)
def deactivate_import_batch(
    batch_id: str,
    request: Request,
    db: sqlite3.Connection = Depends(get_db),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> MessageResponse:
    username = current_user.get("username", "unknown")
    role = current_user.get("role", "engineer")
    ip = request.client.host if request.client else None

    cur = db.execute("SELECT * FROM import_batches WHERE batch_id = ?", (batch_id,))
    batch = cur.fetchone()
    if not batch:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Batch '{batch_id}' not found.")

    # Permissions: engineer can deactivate own batch, admin can deactivate any batch
    if role != "admin" and batch["uploader"] != username:
        record_audit_entry(
            db,
            action="import_deactivate_forbidden",
            target=batch_id,
            details={"uploader": batch["uploader"], "attempted_by": username},
            user=current_user,
            ip=ip,
            success=False,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Engineers may only deactivate batches they uploaded. Admins may deactivate any batch.",
        )

    db.execute("UPDATE import_batches SET is_active = 0 WHERE batch_id = ?", (batch_id,))
    db.commit()
    invalidate_spatial_cache()

    record_audit_entry(
        db,
        action="import_batch_deactivated",
        target=batch_id,
        details={"deactivated_by": username},
        user=current_user,
        ip=ip,
        success=True,
    )

    return MessageResponse(
        message=f"Batch '{batch_id}' deactivated successfully.",
        details={"batch_id": batch_id, "is_active": False},
    )


deactivate_import_batch._required_role = "engineer"  # type: ignore[attr-defined]
