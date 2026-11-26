// Sensor node (ESP32): reads a DHT and sends it to the gateway over ESP-NOW.
// No router login and no Mosquitto here: only the gateway's MAC address.
#include <WiFi.h>
#include <esp_wifi.h>
#include <esp_now.h>
#include <esp_idf_version.h>
#include <DHT.h>

#define DHT_PIN  4
#define DHT_TYPE DHT11

const char* WIFI_SSID  = "YourWiFi";                                // only used to find the gateway's channel
uint8_t GATEWAY_MAC[6] = { 0x00, 0x00, 0x00, 0x00, 0x00, 0x00 };   // printed by the gateway at boot

const char* DEVICE_ID = "node_01";
const char* DEPOT_ID  = "chambre_froide_1";
const char* ZONE_TYPE = "chambre_froide_positive";
const char* MODEL     = "DHT11";

const unsigned long SEND_EVERY = 10000;
const int FAILS_BEFORE_RESCAN = 3;
const uint16_t PACKET_MAGIC = 0xC01D;

// Must match gateway.ino exactly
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

DHT dht(DHT_PIN, DHT_TYPE);
NodePacket pkt;
uint32_t seq = 0;
int fails = 0;
volatile bool sendDone = false, sendOk = false;

#if ESP_IDF_VERSION >= ESP_IDF_VERSION_VAL(5, 5, 0)
void onSent(const esp_now_send_info_t* info, esp_now_send_status_t status) {
#else
void onSent(const uint8_t* mac, esp_now_send_status_t status) {
#endif
  sendOk = (status == ESP_NOW_SEND_SUCCESS);
  sendDone = true;
}

void copyField(char* dst, const char* src, size_t n) {
  strncpy(dst, src, n - 1);
  dst[n - 1] = '\0';
}

// ESP-NOW only works if both boards are on the same radio channel as the gateway's Wi-Fi
bool tuneToGateway() {
  int n = WiFi.scanNetworks();
  for (int i = 0; i < n; i++) {
    if (WiFi.SSID(i) == WIFI_SSID) {
      int ch = WiFi.channel(i);
      WiFi.scanDelete();
      esp_wifi_set_promiscuous(true);
      esp_wifi_set_channel(ch, WIFI_SECOND_CHAN_NONE);
      esp_wifi_set_promiscuous(false);
      Serial.printf("Using channel %d\n", ch);
      return true;
    }
  }
  WiFi.scanDelete();
  Serial.println("Wi-Fi network not found, will retry");
  return false;
}

void setup() {
  Serial.begin(115200);
  dht.begin();

  WiFi.mode(WIFI_STA);
  WiFi.disconnect();
  Serial.printf("Node MAC: %s\n", WiFi.macAddress().c_str());
  tuneToGateway();

  if (esp_now_init() != ESP_OK) { Serial.println("ESP-NOW init failed"); return; }
  esp_now_register_send_cb(onSent);

  esp_now_peer_info_t peer = {};
  memcpy(peer.peer_addr, GATEWAY_MAC, 6);
  peer.channel = 0;          // 0 = whatever channel we are on now
  peer.encrypt = false;
  if (esp_now_add_peer(&peer) != ESP_OK) Serial.println("could not add the gateway");

  pkt.magic = PACKET_MAGIC;
  copyField(pkt.device_id, DEVICE_ID, sizeof pkt.device_id);
  copyField(pkt.depot_id,  DEPOT_ID,  sizeof pkt.depot_id);
  copyField(pkt.zone_type, ZONE_TYPE, sizeof pkt.zone_type);
  copyField(pkt.model,     MODEL,     sizeof pkt.model);
}

void loop() {
  static unsigned long last = 0;
  if (millis() - last < SEND_EVERY) return;
  last = millis();

  float t = dht.readTemperature();
  float h = dht.readHumidity();
  if (isnan(t) || isnan(h)) { Serial.println("sensor read failed"); return; }

  pkt.t = t;
  pkt.h = h;
  pkt.seq = ++seq;

  sendDone = false;
  esp_now_send(GATEWAY_MAC, (const uint8_t*)&pkt, sizeof pkt);
  unsigned long start = millis();
  while (!sendDone && millis() - start < 200) delay(1);

  if (sendDone && sendOk) {
    fails = 0;
    Serial.printf("sent #%lu  %.1f C  %.1f %%\n", (unsigned long)seq, t, h);
  } else {
    fails++;
    Serial.printf("gateway did not answer (%d)\n", fails);
    if (fails >= FAILS_BEFORE_RESCAN) { tuneToGateway(); fails = 0; }
  }
}
