# Aervyra Sensor Data Import Specification

This document details the sensor data import engine in Aervyra, including CSV specifications, strict physical validation rules, rejection handling, and batch governance.

---

## 1. Overview & Architectural Goals

The Aervyra Data Import Engine (`aervyra/api/routes_imports.py`) allows engineers and administrators to import historical or external sensor logs into the platform for:
1. **Grey-box 1R1C model refitting** (`POST /model/refit`).
2. **Thermal heatmap visual aggregation** (`GET /heatmap`).
3. **M&V (Measurement and Verification) baseline comparison**.

### Key Principles
- **Strict Provenance & Fingerprinting**: Every uploaded file is hashed using SHA-256 upon reception and preserved verbatim under `data/imports/{batch_id}.csv`.
- **Zero Silent Data Drops**: Any row that fails validation is **never** discarded. It is recorded in the `rejected_rows` table with its original raw text, line number, and a detailed array of validation failure reasons.
- **Physical Sensor Consistency**: Parsing and sanitization leverage the core `aervyra.validation.Validator` to ensure imported data conforms to bench hardware constraints.

---

## 2. CSV Schema & File Format

The import endpoint accepts standard comma-separated value (`.csv`) files via `multipart/form-data`.

### Expected Column Header Format
```csv
timestamp,temp_box,temp_ambient,humidity,v_bus,i_shunt,power_w,duty_cycle
```

| Column | Type | Unit | Range / Constraints | Description |
|---|---|---|---|---|
| `timestamp` | string / float | ISO 8601 or Unix Epoch | Valid parseable timestamp | Time of measurement |
| `temp_box` | float | °C | `[-10.0, 60.0]` (excl. 85.0°C) | DS18B20 box interior sensor |
| `temp_ambient` | float | °C | `[-20.0, 50.0]` | DHT22 room/external sensor |
| `humidity` | float | % RH | `[0.0, 100.0]` | DHT22 relative humidity |
| `v_bus` | float | V | `[0.0, 36.0]` | INA226 DC bus voltage |
| `i_shunt` | float | A | `[0.0, 8.192]` | INA226 current with 10 mΩ shunt |
| `power_w` | float | W | `[0.0, 200.0]` | Electrical power ($V_{bus} \times I_{shunt}$) |
| `duty_cycle` | float | 0.0 – 1.0 | `[0.0, 1.0]` (or 0–100%) | Cooling/heating actuator duty |

### Example Valid CSV
```csv
timestamp,temp_box,temp_ambient,humidity,v_bus,i_shunt,power_w,duty_cycle
2026-10-16T10:00:00Z,23.5,21.0,45.2,12.05,1.25,15.06,0.30
2026-10-16T10:01:00Z,23.4,21.1,45.0,12.06,1.24,14.95,0.30
2026-10-16T10:02:00Z,23.3,21.1,45.1,12.04,1.26,15.17,0.30
```

---

## 3. Sensor Validation Rules & Hardware Limits

Every row is validated against the physical constraints configured in `configs/default.yaml` and evaluated by `aervyra.validation.Validator`:

### 3.1 DS18B20 Box Temperature (`temp_box`)
- **Range**: Must fall strictly within $[-10.0, 60.0]^\circ\text{C}$.
- **85.0°C Power-On Sentinel**: When a 1-Wire DS18B20 sensor experiences a power dip or communication reset, it returns a power-on reset value of exactly $+85.0^\circ\text{C}$. The validator explicitly detects and rejects this value.
- **Maximum Step Delta**: Rapid temperature jumps ($|\Delta T| > 5.0^\circ\text{C}$ between consecutive steps) are flagged as sensor disconnects.

### 3.2 DHT22 Ambient Sensor (`temp_ambient`, `humidity`)
- **Ambient Temperature**: Validated within $[-20.0, 50.0]^\circ\text{C}$.
- **Relative Humidity**: Validated within $[0.0, 100.0]\%$. Values $< 0\%$ or $> 100\%$ indicate communication framing errors or failed CRC checksums and are rejected.

### 3.3 INA226 Power Monitor (`v_bus`, `i_shunt`, `power_w`)
- **Bus Voltage**: Hardware maximum differential is $36.0\text{ V}$. Negative voltages or values $> 36.0\text{ V}$ are rejected.
- **Current Shunt**: Using the bench 10 mΩ ($0.010\ \Omega$) shunt resistor and the INA226 $\pm 81.92\text{ mV}$ full-scale ADC range:
  $$I_{max} = \frac{81.92\text{ mV}}{10\text{ m}\Omega} = 8.192\text{ A}$$
  Any current exceeding $8.192\text{ A}$ indicates shunt saturation or electrical overcurrent and is rejected.
- **Power Consistency**: Power must be non-negative and match the calculated electrical power $V_{bus} \times I_{shunt}$ within reasonable sensor precision tolerances.

### 3.4 Actuator Duty (`duty_cycle`)
- Values between $0.0$ and $1.0$ are accepted directly.
- Values between $1.0$ and $100.0$ are normalized by dividing by $100.0$.
- Negative values or values $> 100.0$ are rejected.

---

## 4. Rejection Storage & Audit Trail

Rows failing any validation check are quarantined into the `rejected_rows` table in the backend database:

```sql
CREATE TABLE rejected_rows (
    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    line_number INTEGER NOT NULL,
    raw_text TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (batch_id) REFERENCES import_batches(batch_id)
);
```

### Example Rejection Record
```json
{
  "batch_id": "batch-a1f94c",
  "line_number": 42,
  "raw_text": "2026-10-16T10:41:00Z,85.0,21.2,-5.0,12.05,9.50,114.47,0.50",
  "reasons": [
    "DS18B20 85.0°C sentinel reset detected",
    "Humidity -5.0% out of range [0.0, 100.0]",
    "Current 9.50 A exceeds INA226 max limit 8.192 A"
  ]
}
```

---

## 5. Batch Governance & Lifecycle

### 5.1 Uploading Batches (`POST /imports`)
- Accessible to: `engineer`, `admin`.
- Requires valid session cookie and `X-CSRF-Token`.
- Accepts multipart form data with fields `file` (CSV) and `source` (`"simulator"` or `"hardware"`).
- Automatically records upload timestamp, uploader user ID, SHA-256 digest, and row counts into `import_batches` and writes an entry into `audit_log`.

### 5.2 Inspecting Batches (`GET /imports` and `GET /imports/{batch_id}/report`)
- Accessible to: `viewer`, `operator`, `engineer`, `admin`.
- Provides batch status (`active` / `deactivated`), row counts (total, valid, rejected), and a detailed breakdown of all rejected lines and reasons.

### 5.3 Deactivating Batches (`POST /imports/{batch_id}/deactivate`)
- Accessible to:
  - `engineer`: Can deactivate batches they personally uploaded.
  - `admin`: Can deactivate any batch across the system.
- When a batch is deactivated:
  - Its status is set to `deactivated`.
  - Its rows are automatically excluded from grey-box model refitting queries.
  - The raw CSV and audit logs remain intact for forensic accountability.
