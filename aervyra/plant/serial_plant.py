"""
aervyra/plant/serial_plant.py
------------------------------
REMOVED in R1 (2026-11-15) — replaced by HttpPlant (http_plant.py).
Serial/UART/CRC32 framing is not used; the ESP32 serves JSON over HTTP.
See git tag R0-baseline for the original implementation.
"""
raise ImportError(
    "serial_plant has been removed. Use aervyra.plant.http_plant.HttpPlant instead."
)
