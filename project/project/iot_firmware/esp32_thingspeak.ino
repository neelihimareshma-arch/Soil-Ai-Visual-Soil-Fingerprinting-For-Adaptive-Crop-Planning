/*
 * SoilPrint - ESP32 ThingSpeak Sensor Node
 *
 * Sensors:
 *  - Capacitive Soil Moisture Sensor -> Analog GPIO 34 (ADC1)
 *  - DHT22 Temperature & Humidity     -> Digital GPIO 4
 *  - Analog Soil pH Sensor Module     -> Analog GPIO 35 (ADC1)
 *  - Optional RS485 Soil NPK Sensor   -> UART2 (RX=16, TX=17, DE/RE=18)
 *
 * Posts every 20 seconds to ThingSpeak fields 1-7:
 *  field1 = Soil Moisture (%)
 *  field2 = Temperature (C)
 *  field3 = Humidity (%)
 *  field4 = Soil pH
 *  field5 = Nitrogen (mg/kg or kg/ha)
 *  field6 = Phosphorus (mg/kg or kg/ha)
 *  field7 = Potassium (mg/kg or kg/ha)
 *
 * IMPORTANT: Calibration values MUST be measured and set per physical sensor!
 */

#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <DHT.h>

// ---------------- Wi-Fi & ThingSpeak Credentials ----------------
const char* WIFI_SSID = "YOUR_WIFI_SSID";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char* THINGSPEAK_WRITE_API_KEY = "YOUR_THINGSPEAK_WRITE_KEY";
const char* THINGSPEAK_UPDATE_URL = "https://api.thingspeak.com/update";

// ---------------- Pin Definitions ----------------
#define PIN_MOISTURE 34
#define PIN_PH       35
#define PIN_DHT      4
#define DHTTYPE      DHT22

#define PIN_RS485_DE 18
#define RS485_RX     16
#define RS485_TX     17

DHT dht(PIN_DHT, DHTTYPE);

// ---------------- Sensor Calibration Constants ----------------
// IMPORTANT: CALIBRATE PER SENSOR BEFORE FIELD DEPLOYMENT!
// Measure ADC in completely dry air vs submerged in water to set DRY/WET:
const int MOISTURE_RAW_DRY = 3150;
const int MOISTURE_RAW_WET = 1280;

// Calibrate pH analog probe using pH 4.0 and pH 7.0 buffer solutions:
const float PH_VOLTAGE_AT_7 = 1.65;   // Volts measured in pH 7.0 buffer
const float PH_SLOPE        = -5.70;  // pH units per Volt slope

const unsigned long POST_INTERVAL_MS = 20000; // >= 15s required by ThingSpeak free tier
unsigned long lastPostMs = 0;

float readSoilMoisturePercent() {
  int raw = analogRead(PIN_MOISTURE);
  float pct = map(raw, MOISTURE_RAW_DRY, MOISTURE_RAW_WET, 0, 100);
  if (pct < 0.0) pct = 0.0;
  if (pct > 100.0) pct = 100.0;
  return pct;
}

float readSoilPh() {
  long sum = 0;
  for (int i = 0; i < 10; i++) {
    sum += analogRead(PIN_PH);
    delay(15);
  }
  float voltage = (sum / 10.0) * (3.3 / 4095.0);
  float ph = 7.0 + ((voltage - PH_VOLTAGE_AT_7) * PH_SLOPE);
  if (ph < 0.0) ph = 0.0;
  if (ph > 14.0) ph = 14.0;
  return ph;
}

// Optional Modbus/RS485 NPK read stub (connect MAX485 DE/RE to GPIO 18).
// Returns false if RS485 NPK probe is not attached.
bool readRs485Npk(float &nOut, float &pOut, float &kOut) {
  // Replace with your Modbus RTU 7-in-1 / NPK frame request matching your probe baud & address.
  // Keeping placeholder values disabled when false so null fields don't overwrite real lab NPK:
  return false;
}

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
  dht.begin();

  pinMode(PIN_RS485_DE, OUTPUT);
  digitalWrite(PIN_RS485_DE, LOW);
  Serial2.begin(4800, SERIAL_8N1, RS485_RX, RS485_TX);

  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Connecting to WiFi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.println("\nWiFi connected.");
}

void loop() {
  unsigned long now = millis();
  if (now - lastPostMs < POST_INTERVAL_MS && lastPostMs != 0) {
    delay(200);
    return;
  }
  lastPostMs = now;

  if (WiFi.status() != WL_CONNECTED) {
    WiFi.reconnect();
    return;
  }

  float moisture = readSoilMoisturePercent();
  float tempC = dht.readTemperature();
  float humPct = dht.readHumidity();
  float phVal = readSoilPh();

  if (isnan(tempC) || isnan(humPct)) {
    Serial.println("DHT22 read failed; skipping upload.");
    return;
  }

  String body = "api_key=" + String(THINGSPEAK_WRITE_API_KEY) +
                "&field1=" + String(moisture, 1) +
                "&field2=" + String(tempC, 1) +
                "&field3=" + String(humPct, 1) +
                "&field4=" + String(phVal, 2);

  float nVal = 0, pVal = 0, kVal = 0;
  if (readRs485Npk(nVal, pVal, kVal)) {
    body += "&field5=" + String(nVal, 1) +
            "&field6=" + String(pVal, 1) +
            "&field7=" + String(kVal, 1);
  }

  WiFiClientSecure client;
  client.setInsecure(); // For production, pin the ThingSpeak root CA certificate.
  HTTPClient http;
  if (http.begin(client, THINGSPEAK_UPDATE_URL)) {
    http.addHeader("Content-Type", "application/x-www-form-urlencoded");
    int code = http.POST(body);
    String resp = http.getString();
    Serial.printf("ThingSpeak HTTP %d -> entry #%s\n", code, resp.c_str());
    http.end();
  }
}
