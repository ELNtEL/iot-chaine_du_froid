// Cold-chain sensor node (ESP32-S3 + DHT11). Copy secrets.example.h to secrets.h.
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <DHT.h>
#include <time.h>
#include "secrets.h"

#define DHT_PIN  4
#define DHT_TYPE DHT11
const char* SENSOR_MODEL = "DHT11";

const char* DEPOT_ID  = "entrepot_principal";
const char* DEVICE_ID = "esp32s3_01";
const char* ZONE_TYPE = "chambre_froide_positive";

const float TEMP_MIN = 2.0;
const float TEMP_MAX = 8.0;
const float HYST     = 0.5;

const unsigned long PUBLISH_EVERY = 10000;
const unsigned long WIFI_RETRY    = 15000;
const unsigned long MQTT_RETRY    = 5000;
const int           BUFFER_SIZE   = 100;

DHT dht(DHT_PIN, DHT_TYPE);
WiFiClient net;
PubSubClient mqtt(net);
char topic[160];

struct Reading { uint32_t ts; float t; float h; };
Reading ring[BUFFER_SIZE];
int head = 0, count = 0;

bool alert = false, sensorOk = true, wifiWasUp = false, blinkOn = false;
unsigned long lastPublish = 0, lastBlink = 0, lastWifiRetry = 0, lastMqttRetry = 0;

void led(uint8_t r, uint8_t g, uint8_t b) { rgbLedWrite(RGB_BUILTIN, r, g, b); }

// red blink = alert, purple = sensor error, blue = no Wi-Fi, yellow = no broker, green = OK
void updateLed() {
  if (alert) {
    if (millis() - lastBlink >= 250) {
      lastBlink = millis();
      blinkOn = !blinkOn;
      blinkOn ? led(40, 0, 0) : led(0, 0, 0);
    }
  }
  else if (!sensorOk)                     led(25, 0, 25);
  else if (WiFi.status() != WL_CONNECTED) led(0, 0, 40);
  else if (!mqtt.connected())             led(30, 20, 0);
  else                                    led(0, 25, 0);
}

void handleWiFi() {
  bool up = (WiFi.status() == WL_CONNECTED);
  if (up && !wifiWasUp) {
    Serial.printf("Wi-Fi OK  IP=%s  signal=%d dBm\n", WiFi.localIP().toString().c_str(), WiFi.RSSI());
    configTime(0, 0, "pool.ntp.org", "time.google.com");
  }
  if (!up && wifiWasUp) Serial.println("Wi-Fi lost");
  if (!up && millis() - lastWifiRetry >= WIFI_RETRY) {
    lastWifiRetry = millis();
    WiFi.disconnect();
    WiFi.begin(WIFI_SSID, WIFI_PASS);
  }
  wifiWasUp = up;
}

void handleMqtt() {
  if (WiFi.status() != WL_CONNECTED) return;
  if (mqtt.connected()) { mqtt.loop(); return; }
  if (millis() - lastMqttRetry < MQTT_RETRY) return;
  lastMqttRetry = millis();

  if (mqtt.connect(DEVICE_ID, TENANT_ID, MQTT_PASSWORD)) {
    Serial.println("Mosquitto OK");
  } else {
    Serial.printf("Mosquitto failed (state %d)\n", mqtt.state());   // 4/5 = login, -2 = unreachable
  }
}

bool timeSynced() { return time(nullptr) > 1700000000; }

void isoUtc(uint32_t ts, char* out, size_t n) {
  time_t t = ts;
  struct tm tmv;
  gmtime_r(&t, &tmv);
  strftime(out, n, "%Y-%m-%dT%H:%M:%SZ", &tmv);
}

// Same fields as fake_sensor.py
bool publishReading(const Reading& r) {
  char iso[25];
  isoUtc(r.ts, iso, sizeof iso);

  JsonDocument doc;
  doc["device_id"]                 = DEVICE_ID;
  doc["tenant_id"]                 = TENANT_ID;
  doc["depot_id"]                  = DEPOT_ID;
  doc["zone_type"]                 = ZONE_TYPE;
  doc["sensor_model"]              = SENSOR_MODEL;
  doc["timestamp"]                 = r.ts;
  doc["iso_timestamp"]             = iso;
  doc["temperature_celsius"]       = roundf(r.t * 10) / 10.0;
  doc["probe_temperature_celsius"] = nullptr;
  doc["humidity_percent"]          = roundf(r.h * 10) / 10.0;
  doc["door_open"]                 = false;
  doc["battery_voltage"]           = nullptr;
  doc["status"]                    = "OK";

  char payload[512];
  size_t len = serializeJson(doc, payload, sizeof payload);
  bool ok = mqtt.publish(topic, (const uint8_t*)payload, len, false);
  Serial.printf("%s %s\n", ok ? "sent" : "send failed", payload);
  return ok;
}

void bufferReading(const Reading& r) {
  ring[head] = r;
  head = (head + 1) % BUFFER_SIZE;
  if (count < BUFFER_SIZE) count++;
}

void flushBuffer() {
  while (count > 0 && mqtt.connected()) {
    int oldest = (head - count + BUFFER_SIZE) % BUFFER_SIZE;
    if (!publishReading(ring[oldest])) return;
    count--;
    mqtt.loop();
  }
}

void setup() {
  Serial.begin(115200);
  dht.begin();
  led(40, 40, 40); delay(500); led(0, 0, 0);

  snprintf(topic, sizeof topic, "tenant/%s/depot/%s/sensor/%s", TENANT_ID, DEPOT_ID, DEVICE_ID);

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(1024);
  mqtt.setKeepAlive(30);

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
}

void loop() {
  updateLed();

  static unsigned long lastWifiCheck = 0;
  if (millis() - lastWifiCheck >= 1000) { lastWifiCheck = millis(); handleWiFi(); }
  handleMqtt();
  if (mqtt.connected() && count > 0) flushBuffer();

  if (millis() - lastPublish < PUBLISH_EVERY) return;
  lastPublish = millis();

  float t = dht.readTemperature();
  float h = dht.readHumidity();
  if (isnan(t) || isnan(h)) {
    sensorOk = false;
    Serial.println("sensor read failed");
    return;
  }
  sensorOk = true;

  bool outside = (t > TEMP_MAX || t < TEMP_MIN);
  bool backIn  = (t < TEMP_MAX - HYST && t > TEMP_MIN + HYST);
  if (!alert && outside)    { alert = true;  Serial.printf("ALERT %.1f C\n", t); }
  else if (alert && backIn) { alert = false; Serial.println("back to normal"); }

  if (!timeSynced()) return;

  Reading r = { (uint32_t)time(nullptr), t, h };
  if (mqtt.connected() && count == 0) {
    if (!publishReading(r)) bufferReading(r);
  } else {
    bufferReading(r);
  }
}
