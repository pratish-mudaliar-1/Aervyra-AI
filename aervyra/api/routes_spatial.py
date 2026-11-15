"""
aervyra/api/routes_spatial.py
-----------------------------
Spatial 3-D temperature field endpoints.

STATUS: DISABLED (spatial_enabled=false in configs/default.yaml).
Reason: The bench has 3 functional DS18B20 sensors (cold/hot/ambient),
not spatially distributed indoor sensors. Spatial interpolation requires
>=3 spatially placed sensors — a premise the bench does not meet.

Code is preserved for future field pilots. See D-R1-05 in docs/DECISIONS.md.
When re-enabled: set spatial_enabled=true in configs/default.yaml.
"""

from __future__ import annotations

from typing import Any
from fastapi import APIRouter, Depends, HTTPException, status
from aervyra.api.dependencies import require_role

router = APIRouter(prefix="/spatial", tags=["Spatial"])

_SPATIAL_DISABLED_DETAIL = {
    "message": (
        "not available: sensors are functional (cold/hot/ambient), "
        "not spatially distributed. Set spatial_enabled=true in "
        "configs/default.yaml to re-enable when spatially distributed "
        "sensors are available."
    ),
    "feature": "spatial_enabled",
    "docs": "docs/DECISIONS.md#D-R1-05",
}


def _refuse_spatial() -> None:
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=_SPATIAL_DISABLED_DETAIL,
    )


@router.get("", dependencies=[Depends(require_role("viewer"))])
@router.get("/config", dependencies=[Depends(require_role("viewer"))])
@router.get("/series", dependencies=[Depends(require_role("viewer"))])
@router.get("/validation", dependencies=[Depends(require_role("viewer"))])
def spatial_disabled_endpoint(*args: Any, **kwargs: Any) -> Any:
    """Returns HTTP 409 indicating spatial sensors are not applicable to the bench."""
    _refuse_spatial()


spatial_disabled_endpoint._required_role = "viewer"  # type: ignore[attr-defined]
