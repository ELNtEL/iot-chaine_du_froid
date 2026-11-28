"""Shared setup: a throw-away database, no MQTT, no InfluxDB, and a fake Noyau that records every call."""
import json
import os
import sys
import tempfile
from types import SimpleNamespace

import pytest

# Must be set BEFORE agent.py is imported: it reads them at import time.
_tmp = tempfile.mkdtemp(prefix="coldchain-tests-")
os.environ["DB_FILE"] = os.path.join(_tmp, "agent_test.db")
os.environ["MQTT_HOST"] = "127.0.0.1"
os.environ["MQTT_PORT"] = "1"            # nothing listens there; the tests never start the MQTT thread
os.environ["INFLUX_TOKEN"] = ""          # InfluxDB switched off
os.environ["NOYAU_URL"] = "http://noyau.test"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agent  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

TENANT_A, KEY_A = "company-a", "key-a-123"
TENANT_B, KEY_B = "company-b", "key-b-456"


class FakeNoyau:
    """Stands in for httpx.post: records alerts and exchange objects instead of sending them."""

    def __init__(self):
        self.calls = []
        self.down = False
        self.status_code = 200

    def __call__(self, url, headers=None, json=None, timeout=None, **kwargs):
        if self.down:
            raise agent.httpx.ConnectError("Noyau unreachable (test)")
        self.calls.append({"url": url, "headers": headers or {}, "json": json})
        return SimpleNamespace(status_code=self.status_code)

    def events(self, tenant=None):
        return [c["json"] for c in self.calls if c["url"].endswith("/webhooks/agent-events")
                and (tenant is None or c["headers"].get("X-Tenant-Id") == tenant)]

    def measures(self, tenant=None):
        return [c["json"] for c in self.calls if c["url"].endswith("/exchange/agent/mesure_capteur")
                and (tenant is None or c["headers"].get("X-Tenant-Id") == tenant)]


@pytest.fixture(autouse=True)
def clean_db():
    conn = agent.db()
    for table in ("tenants", "last_reading", "alert_log"):
        conn.execute(f"DELETE FROM {table}")
    conn.commit()
    conn.close()
    agent.last_published.clear()
    yield


@pytest.fixture
def noyau(monkeypatch):
    fake = FakeNoyau()
    monkeypatch.setattr(agent.httpx, "post", fake)
    return fake


@pytest.fixture
def client():
    return TestClient(agent.app)   # no "with": the MQTT thread and watchdog are not started


def activate(client, tenant, key, config=None):
    return client.post("/tenant/activate", headers={"Authorization": f"Bearer {key}", "X-Tenant-Id": tenant},
                       json={"config": config or {}})


def status(client, tenant, key):
    return client.get(f"/tenant/{tenant}/status", headers={"Authorization": f"Bearer {key}"})


def reading(tenant, depot="depot_1", device="node_01", temp=5.0, humidity=50.0, topic=None, **extra):
    """Deliver one MQTT message to the agent exactly as paho would."""
    payload = {"device_id": device, "tenant_id": tenant, "depot_id": depot,
               "temperature_celsius": temp, "humidity_percent": humidity, **extra}
    msg = SimpleNamespace(topic=topic or f"tenant/{tenant}/depot/{depot}/sensor/{device}",
                          payload=json.dumps(payload).encode())
    agent.on_message(None, None, msg)


def rows(table, tenant):
    conn = agent.db()
    out = [dict(r) for r in conn.execute(f"SELECT * FROM {table} WHERE tenant_id = ?", (tenant,))]
    conn.close()
    return out


def assert_envelope(resp):
    body = resp.json()
    assert set(body) == {"status", "data", "error"}, body
    assert body["status"] in ("ok", "error")
    if body["status"] == "ok":
        assert body["error"] is None
    else:
        assert body["data"] is None and isinstance(body["error"], str)
    return body
