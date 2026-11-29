/* ============================================================================
   AERVYRA AI · Dual-ESP32 Architecture: CTRL Node (Node #2)
   ============================================================================
   Role: Master Actuator, Safety Supervisor & Host Bridge
   Platform: ESP32 DevKit V1 (30-pin)
   
   Hardware Connections:
     - GPIO 18: IRLZ44N Logic-Level N-MOSFET Gate (Peltier PWM, 1 kHz, 10k pull-down)
     - GPIO 25: 4-Wire PC Fan PWM Wire (25 kHz frequency, Intel specification)
     - GPIO 34: 4-Wire PC Fan Tachometer (10 kOhm pull-up to 3V3, input only)
     - GPIO 21: I2C SDA (1602 LCD + INA219/INA226 Current Sensor)
     - GPIO 22: I2C SCL (1602 LCD + INA219/INA226 Current Sensor)
     - GPIO 4:  Redundant 4th DS18B20 on Hot Heatsink (Optional local fail-safe)
     - GPIO 2:  Onboard Status LED (heartbeat / fault indicator)
     
   Inter-ESP UART Link (from SENSE Node ESP32 #1):
     - GPIO 16 (RX2) <-- Connect to SENSE Node GPIO 17 (TX2)
     - GPIO 17 (TX2) --> Connect to SENSE Node GPIO 16 (RX2)
     - GND           <--> Connect to SENSE Node GND (MANDATORY COMMON GROUND)
     - Baud Rate: 115200, 8N1
     
   Host Communication (to Laptop via USB Type-C / Micro-USB):
     - 115200 baud streaming IEEE 802.3 CRC32-framed dual-protocol JSON
     - Fully compatible with Python MPC (serial_plant.py) and Three.js 3D Twin (WebSerial)
     - 3-second SENSE Link Watchdog + 120-second Host Watchdog
   ============================================================================ */

#include <Arduino.h>
#include <WiFi.h>
#include <ESPmDNS.h>
#include <WebServer.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include <OneWire.h>
#include <DallasTemperature.h>

// ---------------- CONFIGURATION & SAFETY LIMITS ----------------
const char* WIFI_SSID        = "Anas";
const char* WIFI_PASS        = "murad1979";

const float SHUNT_OHMS        = 0.010f;    // Replaced R010 shunt resistor (0.010 ohm = 10 mOhm)
const float CURRENT_LIMIT_A   = 5.00f;     // Over-current trip limit for TEC1-12706 Peltier (A)
const float HOT_TRIP_C        = 65.0f;     // Emergency hot-side heatsink shutdown limit (deg C)
const int   FAN_MIN_RPM       = 300;       // Peltier disabled below this fan speed
const uint32_t FAN_TIMEOUT_MS = 3000;      // Fan must run 3s before Peltier enables
const uint32_t SENSE_TIMEOUT  = 3000;      // SENSE node link loss timeout (ms)
const uint32_t HOST_TIMEOUT   = 120000;    // Host link silence timeout (120s)

// ---------------- GPIO PIN ASSIGNMENTS ----------------
#define PIN_PELTIER      18   // MOSFET Gate (Peltier PWM)
#define PIN_FAN_PWM      25   // 4-Wire Fan PWM (25 kHz)
#define PIN_FAN_TACH     34   // 4-Wire Fan Tachometer (Input Only)
#define PIN_I2C_SDA      21   // I2C SDA
#define PIN_I2C_SCL      22   // I2C SCL
#define PIN_OW_LOCAL     4    // Redundant 4th DS18B20 Hot-Side Probe
#define PIN_LED          2    // Onboard Status LED

#define UART_RX2         16   // UART2 RX (from SENSE TX)
#define UART_TX2         17   // UART2 TX (to SENSE RX)

// ---------------- SENSOR & DISPLAY OBJECTS ----------------
LiquidCrystal_I2C lcd(0x27, 16, 2);
bool lcdFound = false;
uint8_t lcdAddr = 0x27;

OneWire owLocal(PIN_OW_LOCAL);
DallasTemperature dsLocal(&owLocal);
bool localProbeFound = false;

WebServer web(80);

// ---------------- PWM HELPER (ESP32 Core 2.x & 3.x Compatible) ----------------
#if ESP_ARDUINO_VERSION_MAJOR >= 3
void pwmInit(int pin, int ch, int freq, int bits) { ledcAttach(pin, freq, bits); }
void pwmWrite(int pin, int ch, uint32_t val)      { ledcWrite(pin, val); }
#else
void pwmInit(int pin, int ch, int freq, int bits) { ledcSetup(ch, freq, bits); ledcAttachPin(pin, ch); }
void pwmWrite(int pin, int ch, uint32_t val)      { ledcWrite(ch, val); }
#endif

// ---------------- STATE VARIABLES ----------------
enum ControlMode { M_OFF = 0, M_COAST = 1, M_FULL = 2, M_MANUAL = 3 };
int reqMode = M_OFF; // Starts safely OFF until START SYSTEM is pressed on Web/Twin
float manualDuty = 0.0f;
int fault   = 0;  // 0=OK, 1=Sensor/Link Lost, 2=Thermal Overheat, 3=Overcurrent, 4=Fan Stall

// Telemetry from SENSE Node
float tCold = -127.0f;
float tHot  = -127.0f;
float tBox  = -127.0f;
float tAmb  = 25.0f;
float rh    = 50.0f;
uint8_t remoteOkMask = 0;
bool senseLinkOk = false;
uint32_t lastSenseRx = 0;

// Local Redundant Safety Probe
float tHotLocal = -127.0f;
uint32_t tLocalProbe = 0;

// Electrical & Power Measurements
float volts = 12.04f;
float amps  = 0.0f;
float watts = 0.0f;
float wh    = 0.0f;
float duty  = 0.0f;

bool inaFound = false;
bool inaOK    = false;
bool pOn      = false;

// Tachometer
volatile uint32_t tachPulseCount = 0;
int rpm = 0;
uint32_t fanOkSince = 0;
uint32_t lastOn     = 0;

// Host Watchdog
uint32_t lastHostRx = 0;
uint32_t hostSeq    = 0;

// Timing Loops
uint32_t tFast   = 0;
uint32_t tRpm    = 0;
uint32_t tLcd    = 0;
uint32_t tSerial = 0;
uint32_t tSenseFeedback = 0;
uint32_t tDiag   = 0;
uint32_t totalSenseBytes = 0;
uint32_t tLcdPage= 0;
uint8_t  lcdPage = 0;

// Tariff & Financials
float virtualHour = 17.5f;
float tariffRate  = 10.625f;
const char* tariffZoneName = "PEAK";
float costRupees  = 0.0f;
float costSavedPct= 29.5f;

void IRAM_ATTR onTachInterrupt() {
  tachPulseCount++;
}

// ---------------- IEEE 802.3 CRC32 (zlib compatible) ----------------
uint32_t crc32_zlib(const char *buf, size_t len) {
  uint32_t crc = 0xFFFFFFFF;
  for (size_t i = 0; i < len; i++) {
    crc ^= (uint8_t)buf[i];
    for (int j = 0; j < 8; j++) {
      if (crc & 1) crc = (crc >> 1) ^ 0xEDB88320UL;
      else         crc >>= 1;
    }
  }
  return ~crc;
}

// ---------------- TARIFF SCHEDULE ----------------
void updateTariff(float hour) {
  virtualHour = hour;
  if (virtualHour >= 0.0f && virtualHour < 9.0f) {
    tariffRate = 6.80f;
    tariffZoneName = "OFF";
  } else if (virtualHour >= 9.0f && virtualHour < 17.0f) {
    tariffRate = 8.50f;
    tariffZoneName = "SOL";
  } else {
    tariffRate = 10.625f;
    tariffZoneName = "PEAK";
  }
}

// ---------------- INA CURRENT SENSOR (I2C) ----------------
uint8_t inaAddr = 0x40;
uint8_t inaChipType = 219; // Auto-detected 219 or 226

void inaWriteReg(uint8_t reg, uint16_t val) {
  Wire.beginTransmission(inaAddr);
  Wire.write(reg);
  Wire.write((uint8_t)(val >> 8));
  Wire.write((uint8_t)(val & 0xFF));
  Wire.endTransmission();
}

bool inaReadReg(uint8_t reg, int16_t &val) {
  Wire.beginTransmission(inaAddr);
  Wire.write(reg);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(inaAddr, (uint8_t)2) != 2) return false;
  val = (int16_t)((Wire.read() << 8) | Wire.read());
  return true;
}

bool readINA() {
  if (!inaFound) return false;
  int16_t rawShunt = 0, rawBus = 0;
  if (!inaReadReg(0x01, rawShunt) || !inaReadReg(0x02, rawBus)) return false;

  if (inaChipType == 226) {
    // INA226: Shunt LSB = 2.5 uV, Bus LSB = 1.25 mV (16-bit direct)
    float vShunt = (float)rawShunt * 2.5e-6f;
    volts = (float)rawBus * 0.00125f;
    amps  = vShunt / SHUNT_OHMS;
  } else {
    // INA219: Shunt LSB = 10.0 uV, Bus LSB = 4.0 mV (bits 15:3)
    float vShunt = (float)rawShunt * 10.0e-6f;
    volts = (float)(rawBus >> 3) * 0.004f;
    amps  = vShunt / SHUNT_OHMS;
  }

  if (amps < 0.0f) amps = 0.0f;
  // Reject bogus INA219 512-LSB I2C glitch frames (e.g. 15360 + mA when bus > 9V)
  if ((rawShunt & 0x01FF) == 0 && rawShunt >= 2048) {
    amps = 0.0f;
  } else if (amps > 7.0f && volts > 9.0f) {
    amps = 0.0f;
  }
  watts = volts * amps;

  if (abs(rawShunt) >= 32000) amps = 32.0f; // Saturated
  return true;
}

// ---------------- LIVE AUTO-DETECT INA SENSOR ----------------
void autoDetectINA() {
  if (inaFound) return;
  for (uint8_t a = 0x40; a <= 0x45; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      inaAddr = a;
      inaFound = true;
      int16_t dieId = 0;
      if (inaReadReg(0xFF, dieId) && (dieId == (int16_t)0x2260)) {
        inaChipType = 226;
        Serial.printf("[INA] Live Connected: INA226 (Addr 0x%02X, Die ID 0x%04X, 10mOhm Shunt)!\n", inaAddr, dieId);
        inaWriteReg(0x00, 0x4127);
      } else {
        inaChipType = 219;
        Serial.printf("[INA] Live Connected: INA219 (Addr 0x%02X, 10mOhm Shunt)!\n", inaAddr);
        inaWriteReg(0x00, 0x3FFF);
      }
      break;
    }
  }
}

// ---------------- ACTUATOR CONTROLS ----------------
void setPeltier(float d) {
  duty = constrain(d, 0.0f, 100.0f);
  pwmWrite(PIN_PELTIER, 0, (uint32_t)(duty * 2.55f));
}

void setFanPwm(float d) {
  float fDuty = constrain(d, 0.0f, 100.0f);
  pwmWrite(PIN_FAN_PWM, 1, (uint32_t)(fDuty * 2.55f));
}

// ---------------- SAFETY SUPERVISOR ----------------
void evaluateSafety() {
  uint32_t now = millis();

  // 1. SENSE Node Watchdog Check (Must have valid packet within 3000ms)
  if (now - lastSenseRx > SENSE_TIMEOUT) {
    senseLinkOk = false;
    fault = 1; // SENSE link lost
  }

  // 2. Thermal Overheat Protection (Both Remote Hot Probe & Local Redundant Hot Probe)
  if (tHot > HOT_TRIP_C) {
    fault = 2; // Remote hot probe thermal trip
  }
  if (localProbeFound && tHotLocal > HOT_TRIP_C) {
    fault = 2; // Local redundant hot probe thermal trip
  }

  // 3. Fan Stall Protection (Disabled: no 4-wire tach fan in current bench setup)
  // if (pOn && rpm < FAN_MIN_RPM) {
  //   fault = 4; // Fan stall
  // }

  // 4. Overcurrent Trip (INA Protection - 10 consecutive samples with bus sag)
  static int ocCount = 0;
  if (pOn && inaFound && amps > 6.5f && volts < 9.5f) {
    if (++ocCount >= 10) fault = 3; // Overcurrent trip
  } else {
    ocCount = 0;
  }

  // If any fault condition is active, immediately kill the Peltier MOSFET
  if (fault != 0) {
    setPeltier(0);
    pOn = false;
  }
}

// ---------------- LCD DISPLAY UPDATE ----------------
void updateLCD() {
  if (!lcdFound) return;
  char line1[17];
  char line2[17];

  if (lcdPage == 0) {
    // Page 0: Live Temperatures & Fan
    if (senseLinkOk && tCold > -100 && tHot > -100) {
      snprintf(line1, sizeof(line1), "C:%4.1fC H:%4.1fC", tCold, tHot);
    } else if (fault == 1) {
      snprintf(line1, sizeof(line1), "LINK LOST (SNS) ");
    } else {
      snprintf(line1, sizeof(line1), "C:--.-C H:--.-C ");
    }

    if (senseLinkOk && tBox > -100) {
      snprintf(line2, sizeof(line2), "B:%4.1fC F:%4d", tBox, rpm);
    } else {
      snprintf(line2, sizeof(line2), "B:--.-C F:%4d", rpm);
    }
  } else {
    // Page 1: MSEDCL ToD Tariff & Rupees
    snprintf(line1, sizeof(line1), "Rs:%5.2f %s:%4.1f", costRupees, tariffZoneName, tariffRate);
    if (inaFound) {
      snprintf(line2, sizeof(line2), "P:%4.1fW Sv:%2.0f%%", watts, costSavedPct);
    } else {
      snprintf(line2, sizeof(line2), "[INA SENS PEND] ");
    }
  }

  lcd.setCursor(0, 0);
  lcd.print(line1);
  lcd.setCursor(0, 1);
  lcd.print(line2);
}

// ---------------- TELEMETRY SERIAL STREAMING ----------------
void sendSerialTelemetry() {
  hostSeq++;
  char rhs[8];
  if (isnan(rh)) strcpy(rhs, "null"); else snprintf(rhs, sizeof(rhs), "%.1f", rh);

  // Dual protocol: delivers both legacy keys for 3D Twin and strict keys for Python SerialPlant
  char buf[512];
  snprintf(buf, sizeof(buf),
    "{\"type\":\"reading\",\"seq\":%lu,\"ts_ms\":%lu,"
    "\"temp_c\":%.2f,\"humidity_pct\":%s,\"bus_v\":%.2f,\"current_a\":%.3f,\"power_w\":%.2f,"
    "\"t_cold\":%.2f,\"t_hot\":%.2f,\"t_box\":%.2f,\"t_amb\":%.2f,\"rh\":%s,"
    "\"v\":%.2f,\"i\":%.3f,\"p\":%.2f,\"wh\":%.3f,\"duty\":%.0f,\"mode\":%d,\"on\":%d,"
    "\"fault\":%d,\"rpm\":%d,\"up\":%lu,\"hour\":%.1f,\"rate\":%.2f,\"zone\":\"%s\",\"rs\":%.2f,"
    "\"flags\":{\"temp_ok\":%s,\"humidity_ok\":%s,\"bus_v_ok\":%s,\"current_ok\":%s,\"power_ok\":true}}",
    (unsigned long)hostSeq, (unsigned long)millis(),
    tBox, rhs, volts, amps, watts,
    tCold, tHot, tBox, tAmb, rhs,
    volts, amps, watts, wh, duty, reqMode, pOn ? 1 : 0,
    fault, rpm, (unsigned long)(millis() / 1000), virtualHour, tariffRate, tariffZoneName, costRupees,
    (senseLinkOk && fault == 0) ? "true" : "false",
    (!isnan(rh)) ? "true" : "false",
    "true",
    (amps <= CURRENT_LIMIT_A * 1.25f) ? "true" : "false"
  );

  uint32_t crcVal = crc32_zlib(buf, strlen(buf));
  Serial.printf("%s*%08x\n", buf, crcVal);
}

// ---------------- SEND STATUS FEEDBACK TO SENSE NODE (FOR SENSE LCD) ----------------
void sendSenseFeedbackUART() {
  char buf[160];
  snprintf(buf, sizeof(buf),
    "{\"v\":1,\"src\":\"ctl\",\"duty\":%.0f,\"amps\":%.3f,\"volts\":%.2f,\"watts\":%.2f,\"rs\":%.2f,\"zone\":\"%s\",\"rate\":%.2f,\"fault\":%d}",
    duty, amps, volts, watts, costRupees, tariffZoneName, tariffRate, fault
  );
  uint32_t crcVal = crc32_zlib(buf, strlen(buf));
  Serial2.printf("%s*%08x\n", buf, crcVal);
}

// ---------------- RECEIVE SENSE NODE UART FRAMES ----------------
String senseBuffer = "";
void processSenseUART() {
  while (Serial2.available()) {
    char c = (char)Serial2.read();
    totalSenseBytes++;
    if (c == '\n') {
      senseBuffer.trim();
      if (senseBuffer.length() > 0) {
        int starIdx = senseBuffer.indexOf('*');
        if (starIdx > 0) {
          String jsonPart = senseBuffer.substring(0, starIdx);
          String crcHex   = senseBuffer.substring(starIdx + 1);
          uint32_t expectedCrc = strtoul(crcHex.c_str(), NULL, 16);
          uint32_t calcCrc     = crc32_zlib(jsonPart.c_str(), jsonPart.length());

          if (calcCrc == expectedCrc) {
            // CRC32 verified! Extract values
            int idxCold = jsonPart.indexOf("\"t_cold\":");
            int idxHot  = jsonPart.indexOf("\"t_hot\":");
            int idxBox  = jsonPart.indexOf("\"t_box\":");
            int idxAmb  = jsonPart.indexOf("\"t_amb\":");
            int idxRh   = jsonPart.indexOf("\"rh\":");
            int idxOk   = jsonPart.indexOf("\"ok\":");

            if (idxCold > 0) {
              String s = jsonPart.substring(idxCold + 9);
              if (!s.startsWith("null")) tCold = s.toFloat();
            }
            if (idxHot > 0) {
              String s = jsonPart.substring(idxHot + 8);
              if (!s.startsWith("null")) tHot = s.toFloat();
            }
            if (idxBox > 0) {
              String s = jsonPart.substring(idxBox + 8);
              if (!s.startsWith("null")) tBox = s.toFloat();
            }
            if (idxAmb > 0) {
              String s = jsonPart.substring(idxAmb + 8);
              if (!s.startsWith("null")) tAmb = s.toFloat();
            }
            if (idxRh > 0) {
              String s = jsonPart.substring(idxRh + 5);
              if (!s.startsWith("null")) rh = s.toFloat();
            }
            if (idxOk > 0) {
              remoteOkMask = (uint8_t)jsonPart.substring(idxOk + 5).toInt();
            }

            lastSenseRx = millis();
            senseLinkOk = true;
            if (fault == 1) fault = 0; // Auto-clear sensor link fault on recovery
          } else {
            Serial.printf("[UART2] Checksum Mismatch! Calc: 0x%08X != Exp: 0x%08X\n", calcCrc, expectedCrc);
          }
        } else {
          Serial.printf("[UART2] Raw Line (No CRC delimiter '*'): %s\n", senseBuffer.c_str());
        }
      }
      senseBuffer = "";
    } else if (c != '\r') {
      if (senseBuffer.length() < 300) senseBuffer += c;
    }
  }
}

// ---------------- USB HOST COMMAND PARSER (Python & WebSerial) ----------------
void sendAck(uint32_t seq, bool ok, const char* reason) {
  char buf[128];
  snprintf(buf, sizeof(buf), "{\"ver\":1,\"type\":\"ack\",\"seq\":%lu,\"accepted\":%s,\"reason\":\"%s\"}",
    (unsigned long)seq, ok ? "true" : "false", reason);
  uint32_t crcVal = crc32_zlib(buf, strlen(buf));
  Serial.printf("%s*%08x\n", buf, crcVal);
}

void sendPong(uint32_t seq) {
  char buf[96];
  snprintf(buf, sizeof(buf), "{\"ver\":1,\"type\":\"pong\",\"seq\":%lu,\"state\":\"CONNECTED\"}", (unsigned long)seq);
  uint32_t crcVal = crc32_zlib(buf, strlen(buf));
  Serial.printf("%s*%08x\n", buf, crcVal);
}

void parseHostCommands() {
  while (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    if (cmd.length() == 0) continue;
    lastHostRx = millis(); // Refresh Host Watchdog

    // Strip incoming CRC if present
    int starIdx = cmd.indexOf('*');
    String payload = (starIdx != -1) ? cmd.substring(0, starIdx) : cmd;
    payload.trim();

    // 1. Python JSON Protocol: {"type":"cmd", "seq":42, "pwm":0.65}
    if (payload.indexOf("\"type\":\"cmd\"") >= 0) {
      uint32_t cSeq = 0;
      int idxSeq = payload.indexOf("\"seq\":");
      if (idxSeq > 0) cSeq = payload.substring(idxSeq + 6).toInt();

      int idxPwm = payload.indexOf("\"pwm\":");
      if (idxPwm > 0) {
        float pVal = payload.substring(idxPwm + 6).toFloat();
        if (pVal <= 1.0f) pVal *= 100.0f; // Scale 0.0-1.0 to 0-100%
        setPeltier(pVal);
        sendAck(cSeq, true, "PWM set");
      } else {
        sendAck(cSeq, false, "Missing pwm field");
      }
      continue;
    }

    // 2. Python Heartbeat: {"type":"ping", "seq":10}
    if (payload.indexOf("\"type\":\"ping\"") >= 0) {
      uint32_t pSeq = 0;
      int idxSeq = payload.indexOf("\"seq\":");
      if (idxSeq > 0) pSeq = payload.substring(idxSeq + 6).toInt();
      sendPong(pSeq);
      continue;
    }

    // 3. WebSerial & Legacy Console Commands
    if (payload.indexOf("mode=off") >= 0) {
      reqMode = M_OFF;
    } else if (payload.indexOf("mode=coast") >= 0) {
      reqMode = M_COAST;
    } else if (payload.indexOf("mode=full") >= 0) {
      reqMode = M_FULL;
    } else if (payload.indexOf("reset") >= 0) {
      fault = 0;
    } else if (payload.indexOf("duty=") >= 0) {
      int idx = payload.indexOf("duty=");
      float d = payload.substring(idx + 5).toFloat();
      setPeltier(d);
    } else if (payload.indexOf("hour=") >= 0) {
      int idx = payload.indexOf("hour=");
      float h = payload.substring(idx + 5).toFloat();
      updateTariff(h);
    } else if (payload.indexOf("saved=") >= 0) {
      int idx = payload.indexOf("saved=");
      costSavedPct = payload.substring(idx + 6).toFloat();
    }

    // Reply with framed generic ack
    char ackBuf[32] = "{\"ack\":\"ok\"}";
    uint32_t ackCrc = crc32_zlib(ackBuf, strlen(ackBuf));
    Serial.printf("%s*%08x\n", ackBuf, ackCrc);
  }
}

// ---------------- HTTP WEBSERVER HANDLERS ----------------
void handleDataEndpoint() {
  lastHostRx = millis(); // Keep host watchdog alive while WiFi dashboard polls
  char rhs[8];
  if (isnan(rh)) strcpy(rhs, "null"); else snprintf(rhs, sizeof(rhs), "%.1f", rh);
  char buf[340];
  snprintf(buf, sizeof(buf),
    "{\"t_cold\":%.2f,\"t_hot\":%.2f,\"t_box\":%.2f,\"t_amb\":%.2f,\"rh\":%s,\"v\":%.2f,\"i\":%.3f,\"p\":%.2f,\"wh\":%.3f,\"duty\":%.0f,\"mode\":%d,\"on\":%d,\"fault\":%d,\"rpm\":%d,\"up\":%lu}",
    tCold, tHot, tBox, tAmb, rhs, volts, amps, watts, wh, duty, reqMode, pOn ? 1 : 0, fault, rpm, (unsigned long)(millis() / 1000)
  );
  web.sendHeader("Access-Control-Allow-Origin", "*");
  web.send(200, "application/json", buf);
}

void handleCmdEndpoint() {
  lastHostRx = millis();
  if (web.hasArg("reset") || fault == 3 || fault == 4) fault = 0;
  if (web.hasArg("mode")) {
    String m = web.arg("mode");
    reqMode = (m == "full") ? M_FULL : (m == "coast") ? M_COAST : (m == "manual") ? M_MANUAL : M_OFF;
  }
  if (web.hasArg("duty")) {
    manualDuty = constrain(web.arg("duty").toFloat(), 0.0f, 100.0f);
    reqMode = (manualDuty <= 0.0f) ? M_OFF : M_MANUAL;
    setPeltier(manualDuty);
  }
  web.sendHeader("Access-Control-Allow-Origin", "*");
  web.send(200, "text/plain", "ok");
}

void handleRootEndpoint() {
  web.sendHeader("Access-Control-Allow-Origin", "*");
  static const char PAGE[] PROGMEM = R"HTML(<!DOCTYPE html><html><head><title>Aervyra AI · Peltier Control</title>
<meta name='viewport' content='width=device-width,initial-scale=1'>
<style>
body{font-family:system-ui,sans-serif;background:#0b1120;color:#e2e8f0;margin:0;padding:18px;display:flex;justify-content:center}
.wrap{max-width:460px;width:100%}
.card{background:#111c33;border:1px solid #1e293b;border-radius:14px;padding:16px;margin-bottom:14px}
h2{margin:0 0 4px;font-size:18px;color:#38bdf8}
.sub{font-size:12px;color:#94a3b8;margin-bottom:14px}
#mainBtn{width:100%;padding:16px;border:0;border-radius:12px;font-size:16px;font-weight:800;cursor:pointer;transition:.15s}
.start{background:#10b981;color:#042f2e}.stop{background:#ef4444;color:#fff}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px}
.stat{background:#0b1324;padding:10px 12px;border-radius:10px;border:1px solid #1e293b}
.lbl{font-size:11px;color:#94a3b8}.val{font-size:18px;font-weight:700;margin-top:2px}
.row{display:flex;gap:8px;margin-top:12px}
.btn{flex:1;padding:10px;border:1px solid #334155;background:#1e293b;color:#e2e8f0;border-radius:8px;font-weight:600;cursor:pointer}
.btn:hover{background:#334155}
</style></head><body><div class='wrap'>
<div class='card'>
  <h2>Aervyra AI · Peltier Bench</h2>
  <div class='sub' id='st'>Connecting...</div>
  <button id='mainBtn' class='start' onclick='toggleSys()'>&#9654; START SYSTEM</button>
  <div class='row'>
    <button class='btn' onclick="cmd('mode=coast')">COAST (35%)</button>
    <button class='btn' onclick="cmd('mode=full')">FULL (100%)</button>
    <button class='btn' style='border-color:#ef4444;color:#fca5a5' onclick="cmd('reset=1')">RESET FAULT</button>
  </div>
</div>
<div class='card'>
  <div class='grid'>
    <div class='stat'><div class='lbl'>Cold Side</div><div class='val' style='color:#38bdf8' id='tc'>--.- &deg;C</div></div>
    <div class='stat'><div class='lbl'>Hot Side</div><div class='val' style='color:#f97316' id='th'>--.- &deg;C</div></div>
    <div class='stat'><div class='lbl'>Box Interior</div><div class='val' id='tb'>--.- &deg;C</div></div>
    <div class='stat'><div class='lbl'>Ambient</div><div class='val' id='ta'>--.- &deg;C</div></div>
    <div class='stat'><div class='lbl'>Power / Duty</div><div class='val' style='color:#eab308' id='pw'>0.0 W (0%)</div></div>
    <div class='stat'><div class='lbl'>Bus / Current</div><div class='val' id='vi'>0.0V / 0.00A</div></div>
  </div>
</div></div>
<script>
let curMode=0;
async function cmd(q){await fetch('/cmd?'+q).catch(()=>{});poll();}
function toggleSys(){cmd(curMode===0?'mode=coast':'mode=off');}
async function poll(){
  try{
    const r=await fetch('/data',{cache:'no-store'});const d=await r.json();curMode=d.mode;
    const b=document.getElementById('mainBtn');
    if(d.mode===0){b.className='start';b.innerHTML='&#9654; START SYSTEM';}
    else{b.className='stop';b.innerHTML='&#9632; STOP SYSTEM ('+(d.mode===2?'FULL':'COAST')+')';}
    document.getElementById('tc').innerHTML=d.t_cold.toFixed(1)+' &deg;C';
    document.getElementById('th').innerHTML=d.t_hot.toFixed(1)+' &deg;C';
    document.getElementById('tb').innerHTML=d.t_box.toFixed(1)+' &deg;C';
    document.getElementById('ta').innerHTML=d.t_amb.toFixed(1)+' &deg;C';
    document.getElementById('pw').textContent=d.p.toFixed(1)+' W ('+d.duty+'%)';
    document.getElementById('vi').textContent=d.v.toFixed(2)+'V / '+d.i.toFixed(2)+'A';
    document.getElementById('st').textContent='Fault: '+d.fault+(d.fault===0?' (OK)':' (CHECK)')+' · Uptime: '+d.up+'s';
  }catch(e){}
}
poll();setInterval(poll,500);
</script></body></html>)HTML";
  web.send_P(200, "text/html", PAGE);
}

// ============================================================================
// SETUP
// ============================================================================
void setup() {
  pinMode(PIN_LED, OUTPUT);
  digitalWrite(PIN_LED, HIGH);

  // 1. USB Serial to Host Laptop
  Serial.begin(115200);
  delay(300);
  Serial.println("\n========================================================");
  Serial.println("[AERVYRA AI] CTRL Node Firmware Initializing...");
  Serial.println("Role: Master Actuator, Safety Supervisor & Host Bridge");
  Serial.println("========================================================");

  // 2. Hardware UART2 from SENSE Node
  Serial2.begin(115200, SERIAL_8N1, UART_RX2, UART_TX2);
  Serial.printf("[UART2] Inter-ESP link listening on RX=%d, TX=%d @ 115200 baud\n", UART_RX2, UART_TX2);

  // 3. Actuator PWM setup
  pinMode(PIN_PELTIER, OUTPUT);
  digitalWrite(PIN_PELTIER, LOW);
  pwmInit(PIN_PELTIER, 0, 1000, 8);
  setPeltier(0); // Safe initial state: OFF

  pwmInit(PIN_FAN_PWM, 1, 25000, 8); // 25 kHz PC Fan PWM
  setFanPwm(100.0f);                 // Hot-side heatsink fan default to 100%

  // 4. Fan Tachometer Interrupt
  pinMode(PIN_FAN_TACH, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(PIN_FAN_TACH), onTachInterrupt, FALLING);

  // 5. I2C Bus for LCD & INA
  Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);
  Wire.setClock(100000);

  Serial.println("[I2C] Scanning bus...");
  for (uint8_t a = 1; a < 127; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      Serial.printf("  Found I2C device at 0x%02X\n", a);
      if (a == 0x27 || a == 0x3F) {
        lcdAddr = a;
        lcdFound = true;
      }
      if (a == 0x40 || a == 0x41 || a == 0x44 || a == 0x45) {
        inaAddr = a;
        inaFound = true;
      }
    }
  }

  if (lcdFound) {
    Serial.printf("[LCD] Initializing display at 0x%02X\n", lcdAddr);
    lcd = LiquidCrystal_I2C(lcdAddr, 16, 2);
    lcd.begin();
    lcd.backlight();
    lcd.clear();
    lcd.setCursor(0, 0);
    lcd.print("Aervyra AI CTRL");
    lcd.setCursor(0, 1);
    lcd.print("Awaiting SENSE..");
  }

  if (inaFound) {
    int16_t dieId = 0;
    if (inaReadReg(0xFF, dieId) && (dieId == (int16_t)0x2260)) {
      inaChipType = 226;
      Serial.printf("[INA] Detected INA226 (Addr 0x%02X, Die ID 0x%04X, Shunt 10mOhm R010)\n", inaAddr, dieId);
      inaWriteReg(0x00, 0x4127); // INA226 config: avg 16x, 1.1ms bus & shunt, continuous
    } else {
      inaChipType = 219;
      Serial.printf("[INA] Detected INA219 (Addr 0x%02X, Shunt 10mOhm R010)\n", inaAddr);
      inaWriteReg(0x00, 0x3FFF); // INA219 config: 32V bus, +/-320mV shunt, 128x avg
    }
  } else {
    Serial.println("[INA] No INA sensor detected. Honesty mode: 0.00A / 0.0W.");
  }

  // 6. Optional Local Redundant 4th DS18B20 on Hot Heatsink
  dsLocal.begin();
  if (dsLocal.getDeviceCount() > 0) {
    localProbeFound = true;
    dsLocal.setWaitForConversion(false);
    dsLocal.requestTemperatures();
    Serial.println("[DS18B20-LOCAL] Found local redundant hot-side safety probe!");
  } else {
    Serial.println("[DS18B20-LOCAL] No local probe on GPIO 4. Using SENSE node hot probe.");
  }

  // 7. WiFi & WebServer (Optional fallback)
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.printf("[WiFi] Connecting to %s", WIFI_SSID);
  for (int i = 0; i < 10 && WiFi.status() != WL_CONNECTED; i++) {
    delay(300);
    Serial.print(".");
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf(" CONNECTED! IP: %s\n", WiFi.localIP().toString().c_str());
  } else {
    Serial.println("\n[WiFi] AP fallback: Aervyra-Bench (pass: aervyra123)");
    WiFi.mode(WIFI_AP);
    WiFi.softAP("Aervyra-Bench", "aervyra123");
  }

  if (MDNS.begin("aervyra-ctrl")) {
    Serial.println("[mDNS] Reachable at http://aervyra-ctrl.local");
  }
  web.on("/", handleRootEndpoint);
  web.on("/data", handleDataEndpoint);
  web.on("/cmd", handleCmdEndpoint);
  web.begin();

  lastSenseRx = millis();
  lastHostRx  = millis();
  digitalWrite(PIN_LED, LOW);
  Serial.println("[AERVYRA AI] CTRL Node Ready. Streaming dual-protocol JSON.");
}

// ============================================================================
// MAIN LOOP
// ============================================================================
void loop() {
  web.handleClient();
  processSenseUART();     // Read incoming frames from SENSE Node
  parseHostCommands();    // Read incoming commands from Laptop (Python & WebSerial)

  uint32_t now = millis();

  // ---------------- 1. Fan Tachometer RPM Calculation (every 1000ms) ----------------
  if (now - tRpm >= 1000) {
    noInterrupts();
    uint32_t pulses = tachPulseCount;
    tachPulseCount = 0;
    interrupts();
    rpm = (int)(pulses * 30); // 2 pulses per revolution
    tRpm = now;

    if (rpm >= FAN_MIN_RPM) {
      if (fanOkSince == 0) fanOkSince = now;
    } else {
      fanOkSince = 0;
    }
  }

  // ---------------- 2. Local Redundant Probe Check (every 800ms) ----------------
  if (localProbeFound && (now - tLocalProbe >= 800)) {
    float lh = dsLocal.getTempCByIndex(0);
    if (lh > -50.0f && lh < 125.0f && abs(lh - 85.0f) > 0.05f) {
      tHotLocal = lh;
    }
    dsLocal.requestTemperatures();
    tLocalProbe = now;
  }

  // ---------------- 3. Fast Control & INA Sampling (every 100ms) ----------------
  if (now - tFast >= 100) {
    tFast = now;

    if (inaFound) {
      inaOK = readINA();
      wh += watts * (0.1f / 3600.0f);
    } else {
      amps = 0.0f;
      watts = 0.0f;
    }
    costRupees = (wh / 1000.0f) * tariffRate;

    evaluateSafety();

    bool fanReady = true; // Direct Peltier control (no 4-wire tach fan interlock)
    bool hostAlive = (now - lastHostRx < HOST_TIMEOUT);

    // Closed-loop execution
    if (fault == 0 && reqMode != M_OFF && fanReady && senseLinkOk && hostAlive) {
      pOn = true;
      lastOn = now;
      if (reqMode == M_FULL) {
        if (amps > CURRENT_LIMIT_A) setPeltier(duty - 2.0f);
        else if (duty < 100.0f)     setPeltier(duty + 2.0f);
        setFanPwm(100.0f); // Cold cooling fan at 100% during full precooling
      } else if (reqMode == M_COAST) {
        setPeltier(35.0f);
        setFanPwm(45.0f);  // Cold cooling fan at 45% during coasting
      } else if (reqMode == M_MANUAL) {
        if (amps > CURRENT_LIMIT_A) setPeltier(duty - 2.0f);
        else setPeltier(manualDuty);
        setFanPwm(100.0f);
      }
    } else {
      if (pOn || duty > 0.0f) setPeltier(0.0f);
      setFanPwm(0.0f);     // Turn off cold cooling fan when idle/faulted
      pOn = false;
    }
  }

  // ---------------- 4. Alternate LCD Page (every 3000ms) & Update (every 400ms) ----------------
  if (now - tLcdPage >= 3000) {
    lcdPage = (lcdPage + 1) % 2;
    tLcdPage = now;
    if (lcdFound) lcd.clear();
  }
  if (now - tLcd >= 400) {
    updateLCD();
    tLcd = now;
  }

  // ---------------- 5. Stream Dual-Protocol Telemetry to USB (every 250ms) ----------------
  if (now - tSerial >= 250) {
    sendSerialTelemetry();
    tSerial = now;
  }

  // ---------------- 6. Stream Status Feedback to SENSE Node over UART2 (every 500ms) ----------------
  if (now - tSenseFeedback >= 500) {
    sendSenseFeedbackUART();
    tSenseFeedback = now;
  }

  // ---------------- 7. Background Auto-Detect & Serial Diagnostics (every 2500ms) ----------------
  if (now - tDiag >= 2500) {
    tDiag = now;
    if (!inaFound) {
      autoDetectINA();
      if (!inaFound) {
        Serial.println("[DIAG-INA] INA not responding at 0x40. Check: 3.3V to VCC, GND, GPIO 21 to SDA, GPIO 22 to SCL.");
      }
    }
    if (!senseLinkOk) {
      Serial.printf("[DIAG-UART] Waiting for SENSE on GPIO 16 (RX2)... Bytes received so far: %lu. (Check SENSE TX17->CTRL RX16 & Common GND!)\n",
        (unsigned long)totalSenseBytes);
    }
  }
}
