"""
aervyra/api/routes_heatmap.py
-----------------------------
Server-side 2D heatmap generation and export (CSV / PNG) with source discrimination.
Accessible by authenticated viewers and unauthenticated guests when guest mode is active.
"""

from __future__ import annotations

import csv
import io
import math
import sqlite3
import struct
import zlib
from datetime import datetime, timezone

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from aervyra.api.auth import Role
from aervyra.api.dependencies import get_db, require_role
from aervyra.api.schemas import HeatmapResponse

router = APIRouter(prefix="/heatmap", tags=["Heatmap"])


def _generate_png_bytes(w: int, h: int, rgb_bytes: bytes) -> bytes:
    """Generate valid PNG image from raw RGB bytes using standard library."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    raw = b"".join(b"\x00" + rgb_bytes[y * w * 3 : (y + 1) * w * 3] for y in range(h))
    idat = chunk(b"IDAT", zlib.compress(raw))
    iend = chunk(b"IEND", b"")
    return sig + ihdr + idat + iend


def _value_to_rgb(norm: float) -> tuple[int, int, int]:
    """Map normalized [0.0, 1.0] float to a smooth thermal heatmap gradient (blue -> cyan -> yellow -> red)."""
    norm = max(0.0, min(1.0, norm))
    if norm < 0.25:
        # dark blue to cyan
        f = norm / 0.25
        return (int(30 * (1 - f)), int(100 * (1 - f) + 200 * f), int(220 * (1 - f) + 255 * f))
    elif norm < 0.5:
        # cyan to green
        f = (norm - 0.25) / 0.25
        return (int(0 * (1 - f) + 40 * f), int(200 * (1 - f) + 220 * f), int(255 * (1 - f) + 80 * f))
    elif norm < 0.75:
        # green to yellow/orange
        f = (norm - 0.5) / 0.25
        return (int(40 * (1 - f) + 255 * f), int(220 * (1 - f) + 180 * f), int(80 * (1 - f)))
    else:
        # yellow to bright red
        f = (norm - 0.75) / 0.25
        return (255, int(180 * (1 - f) + 30 * f), int(30 * (1 - f)))


def _compute_heatmap_matrix(
    db: sqlite3.Connection,
    source: str = "simulator",
    run_id: Optional[str] = None,
    metric: str = "temp_c",
    temp_min_c: float = 18.0,
    temp_max_c: float = 30.0,
    temp_bins_count: int = 12,
    time_bins_count: int = 24,
) -> tuple[list[str], list[str], list[list[float]], float, float, int]:
    """Compute 2D binned matrix from steps table."""
    allowed_metrics = {"temp_c", "power_w", "cost_rs", "u_opt"}
    if metric not in allowed_metrics:
        metric = "temp_c"

    cur = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='steps'")
    if not cur.fetchone():
        # Empty placeholder
        t_bins = [f"{h:02d}:00" for h in range(time_bins_count)]
        y_bins = [f"{temp_min_c + i * 1.0:.1f}C" for i in range(temp_bins_count)]
        mat = [[0.0] * time_bins_count for _ in range(temp_bins_count)]
        return t_bins, y_bins, mat, 0.0, 0.0, 0

    src_clean = "hardware" if source.lower() in ("hardware", "real") else "simulator"
    if src_clean == "hardware":
        query = f"SELECT ts, temp_c, {metric} as val FROM steps WHERE (LOWER(source) = 'hardware' OR LOWER(source) = 'real')"
        params: list[Any] = []
    else:
        query = f"SELECT ts, temp_c, {metric} as val FROM steps WHERE LOWER(source) = 'simulator'"
        params: list[Any] = []
    if run_id:
        query += " AND run_id = ?"
        params.append(run_id)

    rows = db.execute(query, params).fetchall()

    t_bins = [f"{h:02d}:00" for h in range(time_bins_count)]
    t_step = (temp_max_c - temp_min_c) / temp_bins_count
    y_bins = [f"{temp_min_c + i * t_step:.1f} - {temp_min_c + (i + 1) * t_step:.1f} C" for i in range(temp_bins_count)]

    # Matrix storage: cells[(r, c)] = list of values
    cells: dict[tuple[int, int], list[float]] = {}
    for r in range(temp_bins_count):
        for c in range(time_bins_count):
            cells[(r, c)] = []

    count = 0
    for row in rows:
        if isinstance(row, (dict, sqlite3.Row)):
            ts_str = row["ts"]
            temp = row["temp_c"]
            val = row["val"]
        else:
            ts_str, temp, val = row[0], row[1], row[2]
        if temp is None or val is None:
            continue

        try:
            dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            hour = dt.hour % time_bins_count
        except Exception:
            hour = 0

        # Bin temperature
        if temp < temp_min_c:
            t_idx = 0
        elif temp >= temp_max_c:
            t_idx = temp_bins_count - 1
        else:
            t_idx = int((temp - temp_min_c) / t_step)
            t_idx = min(temp_bins_count - 1, max(0, t_idx))

        cells[(t_idx, hour)].append(float(val))
        count += 1

    matrix: list[list[float]] = []
    all_vals: list[float] = []
    for r in range(temp_bins_count):
        row_vals: list[float] = []
        for c in range(time_bins_count):
            vals = cells[(r, c)]
            avg_val = float(sum(vals) / len(vals)) if vals else 0.0
            row_vals.append(round(avg_val, 2))
            if vals:
                all_vals.append(avg_val)
        matrix.append(row_vals)

    min_val = min(all_vals) if all_vals else 0.0
    max_val = max(all_vals) if all_vals else 0.0

    return t_bins, y_bins, matrix, min_val, max_val, count


# ---------------------------------------------------------------------------
# GET /heatmap
# ---------------------------------------------------------------------------


@router.get(
    "",
    response_model=HeatmapResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Generate 2D server-side heatmap matrix",
)
def get_heatmap(
    run_id: Optional[str] = Query(None, description="Optional run ID"),
    source: str = Query("simulator", description="simulator or hardware"),
    metric: str = Query("temp_c", description="temp_c, power_w, cost_rs, u_opt"),
    temp_min_c: float = Query(18.0, ge=-10.0, le=40.0),
    temp_max_c: float = Query(30.0, ge=10.0, le=60.0),
    temp_bins_count: int = Query(12, ge=2, le=24),
    time_bins_count: int = Query(24, ge=4, le=48),
    db: sqlite3.Connection = Depends(get_db),
) -> HeatmapResponse:
    t_bins, y_bins, mat, min_v, max_v, count = _compute_heatmap_matrix(
        db=db,
        source=source,
        run_id=run_id,
        metric=metric,
        temp_min_c=temp_min_c,
        temp_max_c=temp_max_c,
        temp_bins_count=temp_bins_count,
        time_bins_count=time_bins_count,
    )

    return HeatmapResponse(
        metric=metric,
        source=source.lower(),
        run_id=run_id,
        time_bins=t_bins,
        temp_bins=y_bins,
        matrix=mat,
        min_value=min_v,
        max_value=max_v,
        sample_count=count,
    )


get_heatmap._required_role = "viewer"  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# GET /heatmap/export
# ---------------------------------------------------------------------------


@router.get(
    "/export",
    dependencies=[Depends(require_role(Role.VIEWER))],
    summary="Export computed heatmap as CSV or PNG image",
)
def export_heatmap(
    format: str = Query("csv", description="csv or png"),
    run_id: Optional[str] = Query(None, description="Optional run ID"),
    source: str = Query("simulator", description="simulator or hardware"),
    metric: str = Query("temp_c", description="temp_c, power_w, cost_rs, u_opt"),
    temp_min_c: float = Query(18.0, ge=-10.0, le=40.0),
    temp_max_c: float = Query(30.0, ge=10.0, le=60.0),
    temp_bins_count: int = Query(12, ge=2, le=24),
    time_bins_count: int = Query(24, ge=4, le=48),
    db: sqlite3.Connection = Depends(get_db),
) -> Response:
    t_bins, y_bins, mat, min_v, max_v, count = _compute_heatmap_matrix(
        db=db,
        source=source,
        run_id=run_id,
        metric=metric,
        temp_min_c=temp_min_c,
        temp_max_c=temp_max_c,
        temp_bins_count=temp_bins_count,
        time_bins_count=time_bins_count,
    )

    source_tag = "SIMULATOR" if source.lower() == "simulator" else "REAL HARDWARE"

    if format.lower() == "png":
        # Render a clean PNG bitmap:
        # Cell size: 16x16 px per cell
        cell_size = 16
        img_w = time_bins_count * cell_size
        img_h = temp_bins_count * cell_size
        val_range = max_v - min_v if (max_v - min_v) > 1e-6 else 1.0

        # Construct RGB buffer
        rgb_data = bytearray(img_w * img_h * 3)
        for r in range(temp_bins_count):
            for c in range(time_bins_count):
                cell_val = mat[r][c]
                norm = (cell_val - min_v) / val_range
                red, grn, blu = _value_to_rgb(norm)

                for py in range(r * cell_size, (r + 1) * cell_size):
                    for px in range(c * cell_size, (c + 1) * cell_size):
                        idx = (py * img_w + px) * 3
                        rgb_data[idx] = red
                        rgb_data[idx + 1] = grn
                        rgb_data[idx + 2] = blu

        png_bytes = _generate_png_bytes(img_w, img_h, bytes(rgb_data))
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Content-Disposition": f"inline; filename=heatmap_{metric}_{source}.png"},
        )

    # Default CSV Export
    output = io.StringIO()
    output.write(f"# AERVYRA HEATMAP EXPORT\n")
    output.write(f"# SOURCE: {source_tag}\n")
    output.write(f"# METRIC: {metric}\n")
    output.write(f"# RUN_ID: {run_id or 'ALL'}\n")
    output.write(f"# EXPORTED_AT: {datetime.now(timezone.utc).isoformat()}\n")


    writer = csv.writer(output)
    writer.writerow(["Temp_Band"] + t_bins)
    for r_idx, row in enumerate(mat):
        writer.writerow([y_bins[r_idx]] + row)

    csv_text = output.getvalue()
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=heatmap_{metric}_{source}.csv"},
    )


export_heatmap._required_role = "viewer"  # type: ignore[attr-defined]
