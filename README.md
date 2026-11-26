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
| `Dockerfile`, `requirements.txt` | Container image of the agent (port 8001) |
| `agent.manifest.json` | Manifest submitted to the Noyau |
| `submit_agent.py` | Submits the manifest to the Noyau |
| `firmware/coldchain_node/` | ESP32-S3 firmware |
| `fake_sensor.py` | Simulated sensor, same topic and JSON as the firmware |
| `m.conf`, `acl.txt` | Mosquitto config and access rules |
| `mqtt_users.py` | Creates MQTT logins |
| `docker-compose.yml` | InfluxDB |
| `docker-compose.nodered.yml`, `nodered/` | Node-RED validation flow |

## Requirements

- Python 3 with `pip install -r requirements.txt`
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

## Run the agent in Docker

The contract asks for a standalone image. Mosquitto, the Noyau and InfluxDB stay on the PC;
the container reaches them through `host.docker.internal`.

```
docker build -t coldchain-agent .
docker run -d --name coldchain-agent -p 8001:8001 ^
  --add-host=host.docker.internal:host-gateway ^
  -v coldchain_data:/app/data ^
  -e MQTT_USER=agent -e MQTT_PASSWORD=<agent password> ^
  -e INFLUX_TOKEN=<token> ^
  coldchain-agent
```

Defaults set in the image (override with `-e`): `NOYAU_URL=http://host.docker.internal:8000`,
`MQTT_HOST=host.docker.internal`, `INFLUX_URL=http://host.docker.internal:8086`,
`DB_FILE=/app/data/agent.db` (on the `coldchain_data` volume, so companies survive a restart).
If the Noyau runs on another machine, set `NOYAU_URL=http://<its IP>:8000` and submit the
manifest with `base_url` = `http://<this PC's IP>:8001`.

## Alerts sent to the Noyau

| event_type | severity | when |
|---|---|---|
| `seuil_temperature_haut` / `seuil_temperature_bas` | high, critical if more than 3 °C over | temperature leaves [temp_min, temp_max] |
| `retour_normal` | info | temperature back inside the limits |
| `seuil_humidite_depasse` | medium | humidity above `humidity_max` |
| `retour_normal_humidite` | info | humidity 2 % below `humidity_max` again |
| `capteur_deconnecte` / `capteur_reconnecte` | critical / info | no reading for `offline_timeout_sec`, then back |

Alerts are sent only when the state changes. Every error answer uses the
`{status, data, error}` envelope, including unknown routes and bad JSON.

## ESP32 firmware

Board: ESP32S3 Dev Module, Flash 16MB, PSRAM OPI PSRAM. DHT11 on GPIO 4.

1. Copy `secrets.example.h` to `secrets.h` and fill in Wi-Fi, laptop IP, tenant id and MQTT password.
   For a demo at room temperature, also set the LED limits there (`LED_TEMP_MIN`, `LED_TEMP_MAX`,
   `LED_HUM_MAX`), otherwise the LED blinks red as soon as it is above 8 °C.
2. Upload `coldchain_node.ino`.
3. The laptop must allow incoming connections on port 1883 (Windows Firewall).

Topic: `tenant/{tenant_id}/depot/{depot_id}/sensor/{device_id}`

RGB LED: green OK, yellow no broker, blue no Wi-Fi, purple sensor error, blinking red temperature or humidity alert.

## Not committed

`secrets.h`, `.env`, `passwd.txt`, `start_agent.bat`, `agent.db`
