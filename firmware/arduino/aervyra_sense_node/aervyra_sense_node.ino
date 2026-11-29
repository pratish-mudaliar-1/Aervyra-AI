/* ============================================================================
   AERVYRA AI · Dual-ESP32 Architecture: SENSE Node (Node #1)
   ============================================================================
   Role: Dedicated Sensor Acquisition, Validation & I2C LCD Display Node
   Platform: ESP32 DevKit V1 (30-pin)
   
   Hardware Connections:
     - GPIO 4:  DS18B20 1-Wire Data bus (4.7 kOhm pull-up to 3V3)
                  Probe 0: Peltier Cold Side Heatsink (t_cold)
                  Probe 1: Peltier Hot Side Heatsink (t_hot)
                  Probe 2: Whole Box Interior Air (t_box)
     - GPIO 15: DHT22 / DHT11 Ambient Temperature & RH (10 kOhm pull-up to 3V3)
     - GPIO 21: I2C SDA (Connected to 1602 LCD Display)
     - GPIO 22: I2C SCL (Connected to 1602 LCD Display)
     - GPIO 2:  Onboard Heartbeat LED (blinks on every packet sent)
     
   Inter-ESP UART Link (to CTRL Node ESP32 #2):
     - GPIO 17 (TX2) --> Connect to CTRL Node GPIO 16 (RX2)
     - GPIO 16 (RX2) <-- Connect to CTRL Node GPIO 17 (TX2)
     - GND           <--> Connect to CTRL Node GND (MANDATORY COMMON GROUND)
     - Baud Rate: 115200, 8N1
     
   Two-Way Communication:
     1. SENSE -> CTRL (every 500 ms):
        {"v":1,"src":"sns","seq":<n>,"ms":<time>,"t_cold":<c>,"t_hot":<h>,"t_box":<b>,"t_amb":<a>,"rh":<r>,"ok":<mask >}*<crc32_hex>\n
     2. CTRL -> SENSE (every 500 ms feedback):
        {"v":1,"src":"ctl","duty":<d>,"amps":<i>,"volts":<v>,"watts":<p>,"rs":<cost>,"zone":"<z>","rate":<r>,"fault":<f>}*<crc32_hex>\n
        (Provides live rupees, wattage, and duty to the LCD on the sensor board!)
   ============================================================================ */

#include <Arduino.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <DHT.h>

// ---------------- GPIO PIN ASSIGNMENTS ----------------
#define PIN_OW          4    // DS18B20 1-Wire Data Bus (4.7k pull-up to 3V3)
#define PIN_DHT         15   // DHT Ambient Sensor (10k pull-up to 3V3)
#define PIN_I2C_SDA     21   // I2C SDA for LCD Display
#define PIN_I2C_SCL     22   // I2C SCL for LCD Display
#define PIN_LED         2    // Onboard Status LED

#define UART_RX2        16   // UART2 RX (from CTRL TX)
#define UART_TX2        17   // UART2 TX (to CTRL RX)

// ---------------- SENSOR OBJECTS ----------------
OneWire ow(PIN_OW);
DallasTemperature ds(&ow);

#define DHTTYPE DHT11        // Using blue DHT11 module on GPIO 15
DHT dht(PIN_DHT, DHTTYPE);

// ---------------- I2C LCD DISPLAY ----------------
LiquidCrystal_I2C lcd(0x27, 16, 2);
bool lcdFound = false;
uint8_t lcdAddr = 0x27;
uint8_t lcdPage = 0;         // Alternates Page 0 (Temps) and Page 1 (Tariff/Rupees)
uint32_t tLcdPage = 0;
uint32_t tLcd = 0;

// ---------------- SENSOR STATE VARIABLES ----------------
float tCold = -127.0f;
float tHot  = -127.0f;
float tBox  = -127.0f;
float tAmb  = 25.0f;
float rh    = 50.0f;

uint8_t sensorBitmask = 0;   // 1=Cold, 2=Hot, 4=Box, 8=DHT
uint32_t packetSeq    = 0;
int probeCount        = 0;

// ---------------- FEEDBACK RECEIVED FROM CTRL NODE ----------------
float ctrlDuty        = 0.0f;
float ctrlAmps        = 0.0f;
float ctrlVolts       = 12.0f;
float ctrlWatts       = 0.0f;
float ctrlCostRupees  = 0.0f;
float ctrlTariffRate  = 10.625f;
char  ctrlTariffZone[8] = "PEAK";
int   ctrlFault       = 0;
bool  ctrlFeedbackOk  = false;
uint32_t lastCtrlRx   = 0;

// ---------------- TIMERS ----------------
uint32_t tTempReq   = 0;
uint32_t tDhtRead   = 0;
uint32_t tStream    = 0;
bool ledState       = false;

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

// Check if a DS18B20 reading is mathematically valid (reject -127 disconnected and 85 reset)
bool isValidTemp(float t) {
  return (t > -50.0f && t < 125.0f && abs(t - 85.0f) > 0.05f);
}

// ---------------- LCD UPDATE ----------------
void updateLCD() {
  if (!lcdFound) return;
  char line1[17];
  char line2[17];

  if (lcdPage == 0) {
    // Page 0: Live Temperatures (Cold, Hot, Box, Ambient)
    if (isValidTemp(tCold) && isValidTemp(tHot)) {
      snprintf(line1, sizeof(line1), "C:%4.1fC H:%4.1fC", tCold, tHot);
    } else {
      snprintf(line1, sizeof(line1), "C:--.-C H:--.-C ");
    }

    if (isValidTemp(tBox)) {
      snprintf(line2, sizeof(line2), "B:%4.1fC A:%4.1fC", tBox, tAmb);
    } else {
      snprintf(line2, sizeof(line2), "B:--.-C A:%4.1fC", tAmb);
    }
  } else {
    // Page 1: Tariff, Accumulated Cost (Rs), Power & Duty from CTRL Node
    if (ctrlFeedbackOk && (millis() - lastCtrlRx < 4000)) {
      snprintf(line1, sizeof(line1), "Rs:%5.2f %s:%4.1f", ctrlCostRupees, ctrlTariffZone, ctrlTariffRate);
      snprintf(line2, sizeof(line2), "P:%4.1fW D:%2.0f%%", ctrlWatts, ctrlDuty);
    } else {
      snprintf(line1, sizeof(line1), "Rs:--.-- PK:10.6");
      snprintf(line2, sizeof(line2), "P:--.-W [CTRL...] ");
    }
  }

  lcd.setCursor(0, 0);
  lcd.print(line1);
  lcd.setCursor(0, 1);
  lcd.print(line2);
}

// ---------------- PROCESS FEEDBACK FROM CTRL NODE ----------------
String ctrlBuffer = "";
void processCtrlFeedbackUART() {
  while (Serial2.available()) {
    char c = (char)Serial2.read();
    if (c == '\n') {
      ctrlBuffer.trim();
      if (ctrlBuffer.length() > 0) {
        int starIdx = ctrlBuffer.indexOf('*');
        if (starIdx > 0) {
          String jsonPart = ctrlBuffer.substring(0, starIdx);
          String crcHex   = ctrlBuffer.substring(starIdx + 1);
          uint32_t expectedCrc = strtoul(crcHex.c_str(), NULL, 16);
          uint32_t calcCrc     = crc32_zlib(jsonPart.c_str(), jsonPart.length());

          if (calcCrc == expectedCrc && jsonPart.indexOf("\"src\":\"ctl\"") >= 0) {
            // CRC verified! Extract control telemetry
            int idxDuty  = jsonPart.indexOf("\"duty\":");
            int idxAmps  = jsonPart.indexOf("\"amps\":");
            int idxVolts = jsonPart.indexOf("\"volts\":");
            int idxWatts = jsonPart.indexOf("\"watts\":");
            int idxRs    = jsonPart.indexOf("\"rs\":");
            int idxZone  = jsonPart.indexOf("\"zone\":");
            int idxRate  = jsonPart.indexOf("\"rate\":");
            int idxFault = jsonPart.indexOf("\"fault\":");

            if (idxDuty > 0)  ctrlDuty = jsonPart.substring(idxDuty + 7).toFloat();
            if (idxAmps > 0)  ctrlAmps = jsonPart.substring(idxAmps + 7).toFloat();
            if (idxVolts > 0) ctrlVolts = jsonPart.substring(idxVolts + 8).toFloat();
            if (idxWatts > 0) ctrlWatts = jsonPart.substring(idxWatts + 8).toFloat();
            if (idxRs > 0)    ctrlCostRupees = jsonPart.substring(idxRs + 5).toFloat();
            if (idxRate > 0)  ctrlTariffRate = jsonPart.substring(idxRate + 7).toFloat();
            if (idxFault > 0) ctrlFault = jsonPart.substring(idxFault + 8).toInt();

            if (idxZone > 0) {
              int startQuote = jsonPart.indexOf('"', idxZone + 7);
              if (startQuote > 0) {
                int endQuote = jsonPart.indexOf('"', startQuote + 1);
                if (endQuote > startQuote) {
                  String z = jsonPart.substring(startQuote + 1, endQuote);
                  strncpy(ctrlTariffZone, z.c_str(), sizeof(ctrlTariffZone) - 1);
                  ctrlTariffZone[sizeof(ctrlTariffZone) - 1] = '\0';
                }
              }
            }

            ctrlFeedbackOk = true;
            lastCtrlRx = millis();
          }
        }
      }
      ctrlBuffer = "";
    } else if (c != '\r') {
      if (ctrlBuffer.length() < 256) ctrlBuffer += c;
    }
  }
}

// ============================================================================
// SETUP
// ============================================================================
void setup() {
  pinMode(PIN_LED, OUTPUT);
  digitalWrite(PIN_LED, HIGH);

  // 1. Local USB Serial for diagnostics and bench monitoring
  Serial.begin(115200);
  delay(300);
  Serial.println("\n========================================================");
  Serial.println("[AERVYRA AI] SENSE Node Firmware Initializing...");
  Serial.println("Role: Dedicated Sensor Acquisition & I2C LCD Node");
  Serial.println("========================================================");

  // 2. High-Speed Inter-ESP Hardware UART2
  Serial2.begin(115200, SERIAL_8N1, UART_RX2, UART_TX2);
  Serial.printf("[UART2] Inter-ESP link initialized on RX=%d, TX=%d @ 115200 baud\n", UART_RX2, UART_TX2);

  // 3. I2C Bus & LCD Initialization
  Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);
  Wire.setClock(100000);

  Serial.println("[I2C] Scanning bus on SENSE node...");
  for (uint8_t a = 1; a < 127; a++) {
    Wire.beginTransmission(a);
    if (Wire.endTransmission() == 0) {
      Serial.printf("  Found I2C device at 0x%02X\n", a);
      if (a == 0x27 || a == 0x3F) {
        lcdAddr = a;
        lcdFound = true;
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
    lcd.print("Aervyra AI SENSE");
    lcd.setCursor(0, 1);
    lcd.print("Sensors Init...");
  } else {
    Serial.println("[LCD] No I2C LCD detected on SENSE board. Skipping.");
  }

  // 4. 1-Wire DS18B20 Probes
  Serial.println("[DS18B20] Scanning 1-Wire bus on GPIO 4...");
  ds.begin();
  ds.setWaitForConversion(false); // Non-blocking async temperature conversion
  probeCount = ds.getDeviceCount();
  Serial.printf("[DS18B20] Found %d physical probe(s)\n", probeCount);

  for (int i = 0; i < probeCount; i++) {
    uint8_t addr[8];
    if (ds.getAddress(addr, i)) {
      Serial.printf("  Probe %d Addr: {0x%02X,0x%02X,0x%02X,0x%02X,0x%02X,0x%02X,0x%02X,0x%02X}\n",
        i, addr[0], addr[1], addr[2], addr[3], addr[4], addr[5], addr[6], addr[7]);
    }
  }

  ds.requestTemperatures();
  tTempReq = millis();

  // 5. DHT Ambient Sensor
  dht.begin();
  Serial.println("[DHT] Ambient sensor started on GPIO 15");

  digitalWrite(PIN_LED, LOW);
  Serial.println("[AERVYRA AI] SENSE Node is live. Streaming telemetry frames.");
}

// ============================================================================
// MAIN LOOP
// ============================================================================
void loop() {
  processCtrlFeedbackUART(); // Read incoming power/tariff feedback from CTRL node
  uint32_t now = millis();

  // ---------------- 1. Read DS18B20 Probes every 750 ms ----------------
  if (now - tTempReq >= 750) {
    float c = ds.getTempCByIndex(0); // Cold side heatsink
    float h = ds.getTempCByIndex(1); // Hot side heatsink
    float b = ds.getTempCByIndex(2); // Box interior air

    sensorBitmask = 0;

    if (isValidTemp(c)) { tCold = c; sensorBitmask |= (1 << 0); }
    if (isValidTemp(h)) { tHot  = h; sensorBitmask |= (1 << 1); }
    if (isValidTemp(b)) { tBox  = b; sensorBitmask |= (1 << 2); }

    ds.requestTemperatures();
    tTempReq = now;
  }

  // ---------------- 2. Read DHT Ambient every 2000 ms ----------------
  if (now - tDhtRead >= 2000) {
    float curH = dht.readHumidity();
    float curT = dht.readTemperature();

    if (!isnan(curH) && curH >= 0.0f && curH <= 100.0f) rh = curH;
    if (!isnan(curT) && curT >= -20.0f && curT <= 80.0f) {
      tAmb = curT;
      sensorBitmask |= (1 << 3);
    }
    tDhtRead = now;
  }

  // ---------------- 3. Stream Telemetry to CTRL Node every 500 ms ----------------
  if (now - tStream >= 500) {
    tStream = now;
    packetSeq++;

    char coldStr[10], hotStr[10], boxStr[10], ambStr[10], rhStr[10];
    if (isValidTemp(tCold)) snprintf(coldStr, sizeof(coldStr), "%.2f", tCold); else strcpy(coldStr, "null");
    if (isValidTemp(tHot))  snprintf(hotStr,  sizeof(hotStr),  "%.2f", tHot);  else strcpy(hotStr,  "null");
    if (isValidTemp(tBox))  snprintf(boxStr,  sizeof(boxStr),  "%.2f", tBox);  else strcpy(boxStr,  "null");
    snprintf(ambStr, sizeof(ambStr), "%.2f", tAmb);
    snprintf(rhStr,  sizeof(rhStr),  "%.1f", rh);

    char jsonBuf[256];
    snprintf(jsonBuf, sizeof(jsonBuf),
      "{\"v\":1,\"src\":\"sns\",\"seq\":%lu,\"ms\":%lu,\"t_cold\":%s,\"t_hot\":%s,\"t_box\":%s,\"t_amb\":%s,\"rh\":%s,\"ok\":%d}",
      (unsigned long)packetSeq, (unsigned long)now, coldStr, hotStr, boxStr, ambStr, rhStr, (int)sensorBitmask
    );

    uint32_t crcVal = crc32_zlib(jsonBuf, strlen(jsonBuf));
    Serial2.printf("%s*%08x\n", jsonBuf, crcVal);

    if (packetSeq % 2 == 0) {
      Serial.printf("[SENSE -> CTRL] %s*%08x  [Probes: %d, Mask: 0x%02X]\n",
        jsonBuf, crcVal, probeCount, sensorBitmask);
    }

    ledState = !ledState;
    digitalWrite(PIN_LED, ledState ? HIGH : LOW);
  }

  // ---------------- 4. Alternate LCD Page every 3s & Update every 400ms ----------------
  if (now - tLcdPage >= 3000) {
    lcdPage = (lcdPage + 1) % 2;
    tLcdPage = now;
    if (lcdFound) lcd.clear();
  }
  if (now - tLcd >= 400) {
    updateLCD();
    tLcd = now;
  }
}
