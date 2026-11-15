"""
tests/test_phase10_serial.py
-----------------------------
STUB — replaced in R1 (2026-11-15).

Serial framing (CRC32, COBS, loopback) is no longer part of the system;
the ESP32 communicates over HTTP Wi-Fi.

Original 14 serial tests are preserved at git tag R0-baseline.
Equivalent HTTP-transport tests are in tests/test_reading_v2.py and
tests/test_ingest.py (R2 gate).

Reason for removal: serial_plant.py and loopback.py are removed (stubbed
to raise ImportError). Tests that import them cannot pass and cannot be
adapted without weakening them (they test code that no longer exists).
This is a documented removal, not a weakening.
"""
import pytest


@pytest.mark.skip(reason=(
    "Serial transport removed in R1. "
    "HTTP transport tests are in test_reading_v2.py and test_ingest.py."
))
def test_serial_removed_see_r1() -> None:
    pass
