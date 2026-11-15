# Hardware Discrepancy & Verification Questions

**Date:** 2026-11-15  
**Context:** Verification of physical Peltier bench hardware configuration against reference twin files (`Aervyra_3D_Bench_v2.html` and `Aervyra_3D_Digital_Twin_Live.html`) and firmware implementation.

---

### 1. Temperature Probes (DS18B20) Spatial Role & Assignment
* **Observation:** The reference 3D twin (`Aervyra_AI_3D_Bench_v2.html`) models DS#1 on the cold heatsink, DS#2 on the hot heatsink, and DS#3 inside the enclosed acrylic chamber ("box air"). The hardware change specification states $T_{cold}$, $T_{hot}$, and $T_{amb}$ (room ambient air).
* **Question:** Is DS#3 physically positioned to measure the interior chamber air of the bench enclosure, or is it exposed to measure the ambient room temperature outside the bench?

---

### 2. Humidity Sensor Model & Accuracy
* **Observation:** The reference HTML twin and earlier firmware documentation reference a DHT22 ($\pm 2\%$ RH, 0.1°C resolution). The hardware change specification specifies a DHT11 ($\pm 5\%$ RH, 1°C resolution, $\sim 3\text{ s}$ update interval).
* **Question:** Which physical sensor is mounted on the ESP32 bench board: DHT11 (blue casing) or DHT22/AM2302 (white casing)? Furthermore, does it sample ambient room humidity or internal chamber humidity?

---

### 3. Additional Actuators: Chamber Fan & PTC Heater
* **Observation:** The reference twin includes sliders and 3D visuals for an internal chamber circulation fan and a PTC heater (with PWM heating power). The hardware change specification models only the Peltier element (`duty` 0–100%) and hot-side exhaust fan.
* **Question:** Are the chamber circulation fan and PTC heater physically installed and wired to ESP32 GPIOs on this bench, or are they hypothetical components from an earlier concept?

---

### 4. Hot-Side Fan Tachometer Feedback
* **Observation:** The JSON payload reports `"rpm": 2150`, and fault code 4 triggers if the fan is not spinning.
* **Question:** Is the hot-side fan a genuine 4-wire PWM fan with hardware pulse tachometer input wired to an ESP32 interrupt/pulse-counter pin, or is the reported RPM an open-loop estimate derived from the PWM duty cycle?

---

### 5. Current & Power Monitor IC
* **Observation:** Reference code notes occasionally mention INA226 (16-bit, $I^2C$ address `0x40`), whereas the active prompt specification specifies INA219 (12-bit, high-side current/power monitor).
* **Question:** What is the exact IC part soldered on the I2C power monitoring breakout board (INA219 or INA226), and what is the exact shunt resistor value ($R_{shunt}$, e.g. $0.1\,\Omega$ or $0.01\,\Omega$) used for current scaling?
