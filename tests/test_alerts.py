"""Alert engine: one alert per incident, recovery, humidity, silent sensors, retries, mesure_capteur format."""
import time

import agent
from conftest import KEY_A, TENANT_A, activate, reading, rows


def event_types(noyau):
    return [e["event_type"] for e in noyau.events(TENANT_A)]


def test_one_alert_per_incident_then_back_to_normal(client, noyau):
    activate(client, TENANT_A, KEY_A, {"temp_min": 2.0, "temp_max": 8.0})
    for _ in range(3):
        reading(TENANT_A, temp=9.0)                       # still hot: no new alert
    reading(TENANT_A, temp=5.0)
    assert event_types(noyau) == ["seuil_temperature_haut", "retour_normal"]


def test_severity_depends_on_how_far_out(client, noyau):
    activate(client, TENANT_A, KEY_A, {"temp_max": 8.0})
    reading(TENANT_A, depot="d1", temp=9.0)               # 1 degree over
    reading(TENANT_A, depot="d2", temp=12.0)              # 4 degrees over
    sev = {e["data"]["depot_id"]: e["severity"] for e in noyau.events(TENANT_A)}
    assert sev == {"d1": "high", "d2": "critical"}


def test_too_cold(client, noyau):
    activate(client, TENANT_A, KEY_A, {"temp_min": 2.0})
    reading(TENANT_A, temp=0.5)
    assert event_types(noyau) == ["seuil_temperature_bas"]


def test_humidity_alert_and_recovery(client, noyau):
    activate(client, TENANT_A, KEY_A, {"humidity_max": 60.0})
    reading(TENANT_A, humidity=75.0)
    reading(TENANT_A, humidity=59.0)                      # within the 2 % hysteresis: still in alert
    reading(TENANT_A, humidity=50.0)
    assert event_types(noyau) == ["seuil_humidite_depasse", "retour_normal_humidite"]


def test_alert_is_saved_even_if_the_noyau_is_down_and_retried_later(client, noyau):
    activate(client, TENANT_A, KEY_A)
    noyau.down = True
    reading(TENANT_A, temp=20.0)
    saved = rows("alert_log", TENANT_A)
    assert len(saved) == 1 and saved[0]["delivered"] == 0

    noyau.down = False
    agent.retry_undelivered()
    saved = rows("alert_log", TENANT_A)
    assert saved[0]["delivered"] == 1 and saved[0]["attempts"] == 2
    assert noyau.events(TENANT_A)[-1]["data"]["renvoi"] is True


def test_silent_sensor_then_reconnected(client, noyau):
    activate(client, TENANT_A, KEY_A, {"offline_timeout_sec": 60})
    reading(TENANT_A)
    conn = agent.db()
    conn.execute("UPDATE last_reading SET ts = ? WHERE tenant_id = ?", (int(time.time()) - 120, TENANT_A))
    conn.commit()
    conn.close()

    agent.check_silent_sensors()
    agent.check_silent_sensors()                          # second check: no duplicate alert
    assert rows("last_reading", TENANT_A)[0]["status"] == "OFFLINE"
    reading(TENANT_A)
    assert event_types(noyau) == ["capteur_deconnecte", "capteur_reconnecte"]


def test_mesure_capteur_follows_the_shared_registry(client, noyau):
    activate(client, TENANT_A, KEY_A)
    reading(TENANT_A, device="node_01", temp=4.2)
    body = noyau.measures(TENANT_A)[0]
    assert body["external_id"] == "node_01"
    p = body["payload"]
    # INTER_AGENT_DATA_CONTRACT section 8
    assert p["capteur_id"] == "node_01"
    assert p["type_mesure"] == "temperature"
    assert p["valeur"] == 4.2
    assert p["unite"] == "celsius"
    assert p["horodatage"].endswith("Z")


def test_bad_messages_never_crash_the_agent(client, noyau):
    from types import SimpleNamespace
    activate(client, TENANT_A, KEY_A)
    for payload in (b"not json", b"{}", b'{"tenant_id": "company-a"}', b"[1, 2]",
                    b'{"device_id":"n","tenant_id":"company-a","depot_id":"d","temperature_celsius":"hot"}'):
        agent.on_message(None, None, SimpleNamespace(topic=f"tenant/{TENANT_A}/depot/d/sensor/n", payload=payload))
    assert rows("last_reading", TENANT_A) == []
