"""
aervyra/api/config.py
---------------------
Pydantic configuration loader for Aervyra backend API.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

import yaml
from pydantic import BaseModel, Field


class ApiConfig(BaseModel):
    host: str = Field("127.0.0.1", description="Bind host")
    port: int = Field(8000, description="Bind port")
    secret_key: str = Field(..., description="Secret key for signing sessions and CSRF tokens")
    session_ttl_s: int = Field(86400, gt=0, description="Session time to live in seconds")
    min_password_length: int = Field(8, ge=6, description="Minimum allowed password length")
    max_login_failures: int = Field(5, ge=1, description="Failed attempts before account lockout")
    lockout_duration_s: int = Field(900, gt=0, description="Lockout duration in seconds")
    rate_limit_login_per_minute: int = Field(10, ge=1)
    guest_viewer_enabled: bool = Field(False, description="Allow unauthenticated read-only guest access")
    hardware_source_enabled: bool = Field(False, description="Allow uploading or viewing hardware source data")
    max_upload_size_mb: int = Field(10, gt=0)
    max_upload_rows: int = Field(50000, gt=0)
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"])


def load_api_config(path: Optional[str | Path] = None) -> ApiConfig:
    """Load and validate api.yaml configuration, applying environment variable overrides."""
    config_path = Path(path) if path else Path("configs/api.yaml")
    if not config_path.exists():
        # Fallback default configuration if file is missing
        raw = {
            "secret_key": "aervyra-default-secret-key-change-in-production",
        }
    else:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}

    # Override secret key from environment variable if present
    env_secret = os.getenv("AERVYRA_API_SECRET_KEY")
    if env_secret:
        raw["secret_key"] = env_secret

    return ApiConfig.model_validate(raw)
