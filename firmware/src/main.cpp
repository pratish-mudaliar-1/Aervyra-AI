/**
 * firmware/src/main.cpp
 * ---------------------
 * Aervyra Hardware Plant Controller Firmware for ESP32 DevKit v1.
 *
 * Capabilities:
 *   1. Newline-delimited JSON with CRC32 error detection (<json>*<crc32_hex>\n).
 *   2. Non-blocking DS18B20 12-bit temperature conversion (750 ms async).
 *   3. DHT22 relative humidity acquisition.
 *   4. INA226 I2C current and bus power measurement (V_shunt = I * R_shunt).
 *   5. Hardware PWM generation via LEDC peripheral (1 kHz, 10-bit resolution).
 *   6. Independent serial watchdog with local bang-bang thermostat fallback [18°C, 30°C].
 *
 * Pinout (Standard DevKit v1):
 *   - DS18B20 OneWire: GPIO 4 (with 4.7 kΩ pull-up to 3.3V)
 *   - DHT22 Data:      GPIO 19 (with 10 kΩ pull-up to 3.3V)
 *   - INA226 SDA:      GPIO 21
 *   - INA226 SCL:      GPIO 22
 *   - PWM Output:      GPIO 18
 */

#include <Arduino.h>
#include <Wire.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <DHT.h>
#include <ArduinoJson.h>

// ---------------------------------------------------------------------------
// Hardware Pin Definitions & Config
// ---------------------------------------------------------------------------

#define PIN_ONEWIRE       4
#define PIN_DHT           19
#define PIN_PWM           18
#define PIN_I2C_SDA       21
#define PIN_I2C_SCL       22

#define DHTTYPE           DHT22
#define INA226_I2C_ADDR   0x40

// Shunt Resistor Value in Ohms (Default: 0.1 Ohm for 100 mΩ module)
#define SHUNT_RESISTOR_OHM 0.100f

// PWM Configuration (LEDC on ESP32)
#define PWM_CHANNEL       0
#define PWM_FREQ_HZ       1000
#define PWM_RESOLUTION    10    // 10-bit: 0 to 1023

// Watchdog & Safety Limits
#define WATCHDOG_TIMEOUT_MS  60000UL  // 60 seconds
#define TELEMETRY_INTERVAL_MS 1000UL   // 1 Hz telemetry reporting
#define PROTOCOL_VERSION      1

#define TEMP_SAFE_LOW_C       18.0f
#define TEMP_SAFE_HIGH_C      26.0f
#define TEMP_HARD_LIMIT_C     30.0f

// ---------------------------------------------------------------------------
// Peripheral Objects & Global State
// ---------------------------------------------------------------------------

OneWire oneWire(PIN_ONEWIRE);
DallasTemperature ds18b20(&oneWire);
DHT dht(PIN_DHT, DHTTYPE);

enum LinkState {
    CONNECTED,
    LOCAL_THERMOSTAT
};

LinkState g_link_state = CONNECTED;
unsigned long g_last_host_packet_ms = 0;
unsigned long g_last_telemetry_ms = 0;
unsigned long g_ds_request_ms = 0;
bool g_ds_conversion_pending = false;

uint32_t g_seq_telemetry = 1000;
float g_current_pwm_duty = 0.0f;
float g_last_temp_c = 22.0f;
float g_last_humidity_pct = 50.0f;
float g_last_bus_v = 12.0f;
float g_last_current_a = 0.0f;
float g_last_power_w = 0.0f;

bool g_flag_temp_ok = true;
bool g_flag_humidity_ok = true;
bool g_flag_bus_v_ok = true;
bool g_flag_current_ok = true;
bool g_flag_power_ok = true;

// ---------------------------------------------------------------------------
// CRC32 Implementation (Standard IEEE 802.3 Ethernet Polynomial: 0xEDB88320)
// ---------------------------------------------------------------------------

uint32_t compute_crc32(const uint8_t *data, size_t length) {
    uint32_t crc = 0xFFFFFFFF;
    for (size_t i = 0; i < length; i++) {
        uint8_t byte = data[i];
        crc ^= byte;
        for (uint8_t j = 0; j < 8; j++) {
            uint32_t mask = -(crc & 1);
            crc = (crc >> 1) ^ (0xEDB88320 & mask);
        }
    }
    return ~crc;
}

// ---------------------------------------------------------------------------
// INA226 Minimal I2C Read Functions
// ---------------------------------------------------------------------------

void init_ina226() {
    Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL, 100000);
    // Configuration Register (0x00): Average 16 samples, 1.1ms conversion, continuous
    Wire.beginTransmission(INA226_I2C_ADDR);
    Wire.write(0x00);
    Wire.write(0x45);
    Wire.write(0x27);
    Wire.endTransmission();
}

void read_ina226(float &bus_v, float &current_a, float &power_w) {
    // Register 0x01: Shunt Voltage (LSB = 2.5 uV)
    Wire.beginTransmission(INA226_I2C_ADDR);
    Wire.write(0x01);
    if (Wire.endTransmission() == 0 && Wire.requestFrom(INA226_I2C_ADDR, 2) == 2) {
        int16_t raw_shunt = (Wire.read() << 8) | Wire.read();
        float shunt_v = (float)raw_shunt * 2.5e-6f; // Volts
        current_a = fabsf(shunt_v / SHUNT_RESISTOR_OHM);
        g_flag_current_ok = true;
    } else {
        g_flag_current_ok = false;
    }

    // Register 0x02: Bus Voltage (LSB = 1.25 mV)
    Wire.beginTransmission(INA226_I2C_ADDR);
    Wire.write(0x02);
    if (Wire.endTransmission() == 0 && Wire.requestFrom(INA226_I2C_ADDR, 2) == 2) {
        uint16_t raw_bus = (Wire.read() << 8) | Wire.read();
        bus_v = (float)raw_bus * 1.25e-3f; // Volts
        g_flag_bus_v_ok = (bus_v <= 36.0f);
    } else {
        g_flag_bus_v_ok = false;
    }

    power_w = bus_v * current_a;
    g_flag_power_ok = g_flag_bus_v_ok && g_flag_current_ok;
}

// ---------------------------------------------------------------------------
// Actuator Hardware Control
// ---------------------------------------------------------------------------

void set_actuator_pwm(float duty) {
    if (duty < 0.0f) duty = 0.0f;
    if (duty > 1.0f) duty = 1.0f;
    g_current_pwm_duty = duty;
    uint32_t duty_counts = (uint32_t)(duty * 1023.0f);
    ledcWrite(PIN_PWM, duty_counts);
}

// ---------------------------------------------------------------------------
// Protocol Framing & Transmission
// ---------------------------------------------------------------------------

void send_frame(const String &json_payload) {
    uint32_t crc = compute_crc32((const uint8_t*)json_payload.c_str(), json_payload.length());
    char crc_hex[9];
    snprintf(crc_hex, sizeof(crc_hex), "%08x", crc);
    Serial.print(json_payload);
    Serial.print('*');
    Serial.print(crc_hex);
    Serial.print('\n');
}

void send_ack(uint32_t seq, bool accepted, const char* reason = "") {
    JsonDocument doc;
    doc["ver"] = PROTOCOL_VERSION;
    doc["type"] = "ack";
    doc["seq"] = seq;
    doc["accepted"] = accepted;
    doc["reason"] = reason;

    String out;
    serializeJson(doc, out);
    send_frame(out);
}

void send_pong(uint32_t seq) {
    JsonDocument doc;
    doc["ver"] = PROTOCOL_VERSION;
    doc["type"] = "pong";
    doc["seq"] = seq;
    doc["state"] = (g_link_state == CONNECTED) ? "CONNECTED" : "LOCAL_THERMOSTAT";

    String out;
    serializeJson(doc, out);
    send_frame(out);
}

void send_telemetry() {
    JsonDocument doc;
    doc["ver"] = PROTOCOL_VERSION;
    doc["type"] = "reading";
    doc["seq"] = ++g_seq_telemetry;
    doc["ts_ms"] = millis();
    doc["temp_c"] = round(g_last_temp_c * 100.0f) / 100.0f;
    doc["humidity_pct"] = round(g_last_humidity_pct * 10.0f) / 10.0f;
    doc["bus_v"] = round(g_last_bus_v * 100.0f) / 100.0f;
    doc["current_a"] = round(g_last_current_a * 1000.0f) / 1000.0f;
    doc["power_w"] = round(g_last_power_w * 100.0f) / 100.0f;
    doc["state"] = (g_link_state == CONNECTED) ? "CONNECTED" : "LOCAL_THERMOSTAT";

    JsonObject flags = doc["flags"].to<JsonObject>();
    flags["temp_ok"] = g_flag_temp_ok;
    flags["humidity_ok"] = g_flag_humidity_ok;
    flags["bus_v_ok"] = g_flag_bus_v_ok;
    flags["current_ok"] = g_flag_current_ok;
    flags["power_ok"] = g_flag_power_ok;
    flags["seq_ok"] = true;
    flags["ts_ok"] = true;

    String out;
    serializeJson(doc, out);
    send_frame(out);
}

// ---------------------------------------------------------------------------
// Serial Line Message Processing
// ---------------------------------------------------------------------------

void process_incoming_line(const String &line) {
    int star_idx = line.indexOf('*');
    if (star_idx < 0) return; // Malformed framing: ignore

    String payload = line.substring(0, star_idx);
    String crc_str = line.substring(star_idx + 1);
    crc_str.trim();

    uint32_t expected_crc = (uint32_t)strtoul(crc_str.c_str(), NULL, 16);
    uint32_t computed_crc = compute_crc32((const uint8_t*)payload.c_str(), payload.length());

    if (expected_crc != computed_crc) {
        // Corrupted packet: drop silently per protocol
        return;
    }

    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, payload);
    if (err) return;

    const char* type = doc["type"] | "";
    uint32_t seq = doc["seq"] | 0;

    if (strcmp(type, "cmd") == 0) {
        g_last_host_packet_ms = millis();
        if (g_link_state == LOCAL_THERMOSTAT) {
            g_link_state = CONNECTED;
        }
        float pwm = doc["pwm"] | -1.0f;
        if (pwm < 0.0f || pwm > 1.0f) {
            send_ack(seq, false, "PWM duty cycle out of bounds [0, 1]");
        } else {
            set_actuator_pwm(pwm);
            send_ack(seq, true, "");
        }
    } else if (strcmp(type, "ping") == 0) {
        send_pong(seq);
    }
}

// ---------------------------------------------------------------------------
// Sensor Acquisition (Non-Blocking)
// ---------------------------------------------------------------------------

void poll_sensors() {
    unsigned long now = millis();

    // 1. Asynchronous DS18B20 12-bit conversion
    if (!g_ds_conversion_pending && (now - g_ds_request_ms >= 1000UL)) {
        ds18b20.requestTemperatures();
        g_ds_conversion_pending = true;
        g_ds_request_ms = now;
    } else if (g_ds_conversion_pending && (now - g_ds_request_ms >= 750UL)) {
        float t = ds18b20.getTempCByIndex(0);
        // Reject DS18B20 disconnected / reset sentinels
        if (t == 85.0f || t == -127.0f || t < -55.0f || t > 125.0f) {
            g_flag_temp_ok = false;
        } else {
            g_last_temp_c = t;
            g_flag_temp_ok = true;
        }
        g_ds_conversion_pending = false;
    }

    // 2. DHT22 Humidity
    float h = dht.readHumidity();
    if (isnan(h) || h < 0.0f || h > 100.0f) {
        g_flag_humidity_ok = false;
    } else {
        g_last_humidity_pct = h;
        g_flag_humidity_ok = true;
    }

    // 3. INA226 Power Meter
    read_ina226(g_last_bus_v, g_last_current_a, g_last_power_w);
}

// ---------------------------------------------------------------------------
// Fallback Thermostat Controller
// ---------------------------------------------------------------------------

void check_watchdog_and_safety() {
    unsigned long now = millis();

    // Check if host communication timed out
    if (now - g_last_host_packet_ms > WATCHDOG_TIMEOUT_MS) {
        g_link_state = LOCAL_THERMOSTAT;
    }

    if (g_link_state == LOCAL_THERMOSTAT) {
        // Local bang-bang fallback protecting safe band [18°C, 30°C]
        if (!g_flag_temp_ok) {
            set_actuator_pwm(0.0f); // Sensor fault -> failsafe OFF
        } else if (g_last_temp_c > TEMP_SAFE_HIGH_C) {
            set_actuator_pwm(1.0f); // Too hot -> full cooling
        } else if (g_last_temp_c < TEMP_SAFE_LOW_C) {
            set_actuator_pwm(0.0f); // Too cold -> cooling OFF
        }
    }
}

// ---------------------------------------------------------------------------
// Arduino Setup & Main Loop
// ---------------------------------------------------------------------------

void setup() {
    Serial.begin(115200);

    // PWM configuration
    ledcAttach(PIN_PWM, PWM_FREQ_HZ, PWM_RESOLUTION);
    set_actuator_pwm(0.0f);

    // DS18B20 non-blocking setup
    ds18b20.begin();
    ds18b20.setWaitForConversion(false);
    ds18b20.setResolution(12);

    // DHT22 setup
    dht.begin();

    // INA226 setup
    init_ina226();

    g_last_host_packet_ms = millis();
    g_last_telemetry_ms = millis();
}

void loop() {
    // 1. Process serial input lines
    while (Serial.available() > 0) {
        String line = Serial.readStringUntil('\n');
        process_incoming_line(line);
    }

    // 2. Poll sensors non-blockingly
    poll_sensors();

    // 3. Check watchdog timer & local thermostat fallback
    check_watchdog_and_safety();

    // 4. Periodic telemetry transmission
    unsigned long now = millis();
    if (now - g_last_telemetry_ms >= TELEMETRY_INTERVAL_MS) {
        send_telemetry();
        g_last_telemetry_ms = now;
    }
}
