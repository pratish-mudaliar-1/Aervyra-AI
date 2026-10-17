# Aervyra ESP32 Firmware Documentation

This directory contains the production C++ firmware for the **ESP32 DevKit v1** micro-controller board that interfaces the Aervyra brain with the physical bench hardware.

---

## 1. Hardware Pinout Table

| Device | Interface | ESP32 Pin | Logic Level | Notes |
|:-------|:----------|:----------|:------------|:------|
| **DS18B20** | OneWire | **GPIO 4** | 3.3V | Requires 4.7 kΩ pull-up resistor between Data and 3.3V. |
| **DHT22** | Single-bus | **GPIO 19** | 3.3V | Requires 10 kΩ pull-up resistor between Data and 3.3V. |
| **INA226 SDA** | I2C Data | **GPIO 21** | 3.3V | Internal pull-up or 4.7 kΩ module pull-up to 3.3V. |
| **INA226 SCL** | I2C Clock | **GPIO 22** | 3.3V | Clock speed configured for 100 kHz standard mode. |
| **Actuator PWM** | LEDC PWM | **GPIO 18** | 3.3V | 1 kHz switching frequency, 10-bit resolution (0–1023). Drives MOSFET gate / solid-state relay. |
| **GND** | Ground | **GND** | 0V | Common ground across ESP32, sensors, and power stages. |

---

## 2. INA226 Shunt Math & Calibration

The INA226 high-side power monitor measures current by sensing the differential voltage across an inline shunt resistor:
$$V_{\text{shunt}} = V_{IN+} - V_{IN-}$$
$$I = \frac{V_{\text{shunt}}}{R_{\text{shunt}}}$$
$$P = V_{\text{bus}} \cdot I$$

- **Maximum differential voltage:** $\pm 81.92\text{ mV}$ (PGA gain = 1).
- **With a $0.100\,\Omega$ ($100\text{ m}\Omega$) shunt resistor:**
  $$I_{\text{max}} = \frac{81.92\text{ mV}}{0.100\,\Omega} = 0.8192\text{ A}$$
- **With a $0.010\,\Omega$ ($10\text{ m}\Omega$) shunt resistor:**
  $$I_{\text{max}} = \frac{81.92\text{ mV}}{0.010\,\Omega} = 8.192\text{ A}$$

Before physical runs, measure your board's shunt resistance with a multimeter and enter the measured value in `configs/default.yaml` (`ina226.shunt_ohm`) and `firmware/src/main.cpp` (`SHUNT_RESISTOR_OHM`).

---

## 3. Communication Framing & Watchdog Safety

The serial protocol operates over USB serial (115200 baud, 8-N-1):
- Format: `<json_payload>*<crc32_hex>\n`
- The ESP32 verifies the IEEE 802.3 CRC32 before parsing JSON. Corrupted packets are dropped.
- **Hardware Watchdog:** If no valid host packet is received for $> 60\text{ s}$ (`WATCHDOG_TIMEOUT_MS`), the firmware automatically transitions to `LinkState.LOCAL_THERMOSTAT`.
- In `LOCAL_THERMOSTAT` mode, local bang-bang logic maintains the safe band $[18^\circ\text{C}, 30^\circ\text{C}]$:
  - If $T_{\text{box}} > 26.0^\circ\text{C} \implies \text{PWM duty} = 1.0$ (Cooling ON).
  - If $T_{\text{box}} < 18.0^\circ\text{C} \implies \text{PWM duty} = 0.0$ (Cooling OFF).
  - If temperature sensor fails $\implies \text{PWM duty} = 0.0$ (Failsafe OFF).

---

## 4. Building and Flashing with PlatformIO

1. Install [PlatformIO Core](https://platformio.org/install/cli) or the PlatformIO IDE extension in VS Code.
2. Connect your ESP32 board via USB.
3. Build and upload:
   ```bash
   pio run --target upload
   ```
4. Open the serial monitor:
   ```bash
   pio device monitor -b 115200
   ```
