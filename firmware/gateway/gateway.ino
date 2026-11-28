// Gateway (ESP32-S3): reads its own DHT11, receives node readings over ESP-NOW,
// publishes everything to Mosquitto. Copy secrets.example.h to secrets.h.
#include <WiFi.h>
#include <esp_now.h>
#include <esp_mac.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <DHT.h>
#include <time.h>
#include "secrets.h"

#define DHT_PIN  4
#define DHT_TYPE DHT11

const char* GATEWAY_ID    = "esp32s3_01";
const char* GATEWAY_DEPOT = "entrepot_principal";
const char* GATEWAY_ZONE  = "chambre_froide_positive";
const char* GATEWAY_MODEL = "DHT11";

const char* ALLOWED_NODES[] = { "node_01", "node_02" };

const float TEMP_MIN = 2.0;
const float TEMP_MAX = 8.0;
const float HYST     = 0.5;

const unsigned long READ_EVERY = 10000;
const unsigned long WIFI_RETRY = 15000;
const unsigned long MQTT_RETRY = 5000;
const int BUFFER_SIZE = 100;
const int MAX_DEVICES = 8;
const uint16_t PACKET_MAGIC = 0xC01D;

// Must match node.ino exactly
struct __attribute__((packed)) NodePacket {
  uint16_t magic;
  char     device_id[24];
  char     depot_id[32];
  char     zone_type[32];
  char     model[8];
  float    t;
  float    h;
  uint32_t seq;
};

struct Reading {
  uint32_t ts;
  float t, h;
  char device_id[24];
  char depot_id[32];
  char zone_type[32];
  char model[8];
};

struct DeviceState { char id[24]; bool alert; };

DHT dht(DHT_PIN, DHT_TYPE);
WiFiClient net;
PubSubClient mqtt(net);
QueueHandle_t rxQueue;
char clientId[64];

Reading ring[BUFFER_SIZE];
int head = 0, count = 0;

DeviceState devices[MAX_DEVICES];
int deviceCount = 0;

bool sensorOk = true, wifiWasUp = false, blinkOn = false;
unsigned long lastRead = 0, lastBlink = 0, lastWifiRetry = 0, lastMqttRetry = 0;

void copyField(char* dst, const char* src, size_t n) {
  strncpy(dst, src, n - 1);
  dst[n - 1] = '\0';
}

// ---------- alerts ----------
void updateAlert(const char* id, float t) {
  DeviceState* d = nullptr;
  for (int i = 0; i < deviceCount; i++)
    if (strcmp(devices[i].id, id) == 0) d = &devices[i];
  if (!d && deviceCount < MAX_DEVICES) {
    d = &devices[deviceCount++];
    copyField(d->id, id, sizeof d->id);
    d->alert = false;
  }
  if (!d) return;

  bool outside = (t > TEMP_MAX || t < TEMP_MIN);
  bool backIn  = (t < TEMP_MAX - HYST && t > TEMP_MIN + HYST);
  if (!d->alert && outside)    { d->alert = true;  Serial.printf("ALERT %s %.1f C\n", id, t); }
  else if (d->alert && backIn) { d->alert = false; Serial.printf("%s back to normal\n", id); }
}

bool anyAlert() {
  for (int i = 0; i < deviceCount; i++) if (devices[i].alert) return true;
  return false;
}

// ---------- LED: red blink = any alert, purple = own sensor error, blue = no Wi-Fi, yellow = no broker, green = OK
void led(uint8_t r, uint8_t g, uint8_t b) { rgbLedWrite(RGB_BUILTIN, r, g, b); }

void updateLed() {
  if (anyAlert()) {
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

// ---------- network ----------
void handleWiFi() {
  bool up = (WiFi.status() == WL_CONNECTED);
  if (up && !wifiWasUp) {
    Serial.printf("Wi-Fi OK  IP=%s  channel=%d\n", WiFi.localIP().toString().c_str(), WiFi.channel());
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

  if (mqtt.connect(clientId, TENANT_ID, MQTT_PASSWORD)) Serial.println("Mosquitto OK");
  else Serial.printf("Mosquitto failed (state %d)\n", mqtt.state());   // 4/5 = login, -2 = unreachable
}

bool timeSynced() { return time(nullptr) > 1700000000; }

void isoUtc(uint32_t ts, char* out, size_t n) {
  time_t t = ts;
  struct tm tmv;
  gmtime_r(&t, &tmv);
  strftime(out, n, "%Y-%m-%dT%H:%M:%SZ", &tmv);
}

// ---------- publishing (same fields as fake_sensor.py) ----------
bool publishReading(const Reading& r) {
  char topic[160], iso[25], payload[512];
  snprintf(topic, sizeof topic, "tenant/%s/depot/%s/sensor/%s", TENANT_ID, r.depot_id, r.device_id);
  isoUtc(r.ts, iso, sizeof iso);

  JsonDocument doc;
  doc["device_id"]                 = r.device_id;
  doc["tenant_id"]                 = TENANT_ID;
  doc["depot_id"]                  = r.depot_id;
  doc["zone_type"]                 = r.zone_type;
  doc["sensor_model"]              = r.model;
  doc["timestamp"]                 = r.ts;
  doc["iso_timestamp"]             = iso;
  doc["temperature_celsius"]       = roundf(r.t * 10) / 10.0;
  doc["probe_temperature_celsius"] = nullptr;
  doc["humidity_percent"]          = roundf(r.h * 10) / 10.0;
  doc["door_open"]                 = false;
  doc["battery_voltage"]           = nullptr;
  doc["status"]                    = "OK";

  size_t len = serializeJson(doc, payload, sizeof payload);
  bool ok = mqtt.publish(topic, (const uint8_t*)payload, len, false);
  Serial.printf("%s %s %.1f C\n", ok ? "sent" : "send failed", r.device_id, r.t);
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

void submit(const Reading& r) {
  updateAlert(r.device_id, r.t);
  if (mqtt.connected() && count == 0) {
    if (!publishReading(r)) bufferReading(r);
  } else {
    bufferReading(r);
  }
}

// ---------- ESP-NOW ----------
// Runs inside the Wi-Fi task: only copy the packet into the queue, the work happens in loop()
void onRecv(const esp_now_recv_info_t* info, const uint8_t* data, int len) {
  if (len != sizeof(NodePacket)) return;
  xQueueSend(rxQueue, data, 0);
}

bool isAllowed(const char* id) {
  for (const char* n : ALLOWED_NODES) if (strcmp(n, id) == 0) return true;
  return false;
}

void handleNodePacket(NodePacket& p) {
  if (p.magic != PACKET_MAGIC) return;
  p.device_id[sizeof p.device_id - 1] = '\0';
  p.depot_id[sizeof p.depot_id - 1]   = '\0';
  p.zone_type[sizeof p.zone_type - 1] = '\0';
  p.model[sizeof p.model - 1]         = '\0';

  if (!isAllowed(p.device_id)) { Serial.printf("ignored unknown node '%s'\n", p.device_id); return; }
  if (isnan(p.t) || isnan(p.h)) return;
  Serial.printf("node %s (#%lu): %.1f C %.1f %%\n", p.device_id, (unsigned long)p.seq, p.t, p.h);
  if (!timeSynced()) return;

  Reading r = {};
  r.ts = time(nullptr);
  r.t = p.t;
  r.h = p.h;
  copyField(r.device_id, p.device_id, sizeof r.device_id);
  copyField(r.depot_id,  p.depot_id,  sizeof r.depot_id);
  copyField(r.zone_type, p.zone_type, sizeof r.zone_type);
  copyField(r.model,     p.model,     sizeof r.model);
  submit(r);
}

void readOwnSensor() {
  float t = dht.readTemperature();
  float h = dht.readHumidity();
  if (isnan(t) || isnan(h)) { sensorOk = false; Serial.println("own sensor read failed"); return; }
  sensorOk = true;
  if (!timeSynced()) { updateAlert(GATEWAY_ID, t); return; }

  Reading r = {};
  r.ts = time(nullptr);
  r.t = t;
  r.h = h;
  copyField(r.device_id, GATEWAY_ID,    sizeof r.device_id);
  copyField(r.depot_id,  GATEWAY_DEPOT, sizeof r.depot_id);
  copyField(r.zone_type, GATEWAY_ZONE,  sizeof r.zone_type);
  copyField(r.model,     GATEWAY_MODEL, sizeof r.model);
  submit(r);
}

void printMac(const char* label) {
  uint8_t m[6];
  esp_read_mac(m, ESP_MAC_WIFI_STA);   // read from the chip itself, always valid
  Serial.printf("%s: %02X:%02X:%02X:%02X:%02X:%02X\n", label, m[0], m[1], m[2], m[3], m[4], m[5]);
  Serial.printf("  for node.ino: { 0x%02X, 0x%02X, 0x%02X, 0x%02X, 0x%02X, 0x%02X }\n", m[0], m[1], m[2], m[3], m[4], m[5]);
}

// ---------- setup / loop ----------
void setup() {
  Serial.begin(115200);
  dht.begin();
  led(40, 40, 40); delay(500); led(0, 0, 0);

  rxQueue = xQueueCreate(20, sizeof(NodePacket));
  snprintf(clientId, sizeof clientId, "%s-%s", TENANT_ID, GATEWAY_ID);

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(1024);
  mqtt.setKeepAlive(30);

  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);              // keeps the radio listening for ESP-NOW
  printMac("Gateway MAC");

  if (esp_now_init() != ESP_OK) Serial.println("ESP-NOW init failed");
  esp_now_register_recv_cb(onRecv);

  WiFi.begin(WIFI_SSID, WIFI_PASS);
}

void loop() {
  updateLed();

  static unsigned long lastWifiCheck = 0;
  if (millis() - lastWifiCheck >= 1000) { lastWifiCheck = millis(); handleWiFi(); }
  handleMqtt();
  if (mqtt.connected() && count > 0) flushBuffer();

  NodePacket p;
  while (xQueueReceive(rxQueue, &p, 0) == pdTRUE) handleNodePacket(p);

  if (millis() - lastRead >= READ_EVERY) {
    lastRead = millis();
    readOwnSensor();
  }
}
