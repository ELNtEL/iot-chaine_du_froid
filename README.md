# Cold chain monitoring agent

IoT agent for the ESTIN "Conduite de projet" course (ISIC - Groupe 6).
ESP32 sensors send temperature and humidity over MQTT. The agent checks them against
each company's limits, sends alerts to the Noyau, and publishes `mesure_capteur` on the exchange bus.

```
ESP32 + DHT11 -> Mosquitto -> agent.py -> Noyau
                                 |
                              InfluxDB
```

## Files

| File | Purpose |
|---|---|
| `agent.py` | The agent (FastAPI + MQTT listener + SQLite) |
| `agent.manifest.json` | Manifest submitted to the Noyau |
| `submit_agent.py` | Submits the manifest to the Noyau |
| `firmware/coldchain_node/` | ESP32-S3 firmware |
| `fake_sensor.py` | Simulated sensor, same topic and JSON as the firmware |
| `m.conf`, `acl.txt` | Mosquitto config and access rules |
| `mqtt_users.py` | Creates MQTT logins |
| `docker-compose.yml` | InfluxDB |
| `docker-compose.nodered.yml`, `nodered/` | Node-RED validation flow |

## Requirements

- Python 3 with `fastapi uvicorn paho-mqtt httpx`
- Mosquitto
- Docker (optional, for InfluxDB and Node-RED)
- Arduino IDE with the esp32 boards package, and the libraries
  `DHT sensor library`, `PubSubClient`, `ArduinoJson`

## Run

1. Create the MQTT logins (first time only):
   ```
   python mqtt_users.py init
   python mqtt_users.py add <tenant-id>
   ```
2. Start Mosquitto:
   ```
   "C:\Program Files\mosquitto\mosquitto.exe" -c m.conf -v
   ```
3. Start the agent (`start_agent.bat`, created by `mqtt_users.py init`):
   ```
   start_agent.bat
   ```
4. Send readings, either from the ESP32 (below) or with the simulator:
   ```
   set TENANT_ID=<tenant-id>
   set DEVICE_PASSWORD=<password>
   python fake_sensor.py
   ```

## ESP32 firmware

Board: ESP32S3 Dev Module, Flash 16MB, PSRAM OPI PSRAM. DHT11 on GPIO 4.

1. Copy `secrets.example.h` to `secrets.h` and fill in Wi-Fi, laptop IP, tenant id and MQTT password.
2. Upload `coldchain_node.ino`.
3. The laptop must allow incoming connections on port 1883 (Windows Firewall).

Topic: `tenant/{tenant_id}/depot/{depot_id}/sensor/{device_id}`

RGB LED: green OK, yellow no broker, blue no Wi-Fi, purple sensor error, blinking red temperature alert.

## Not committed

`secrets.h`, `.env`, `passwd.txt`, `start_agent.bat`, `agent.db`
