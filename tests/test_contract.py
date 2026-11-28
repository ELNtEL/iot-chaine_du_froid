"""AGENT_INTEGRATION_CONTRACT sections 3 and 4: the 5 endpoints and the response envelope, on success AND on error."""
import pytest

from conftest import KEY_A, TENANT_A, activate, assert_envelope, reading, rows, status


def test_health(client):
    body = assert_envelope(client.get("/health"))
    assert body["status"] == "ok"
    assert isinstance(body["data"]["uptime_seconds"], int)


def test_config_schema_lists_the_limits(client):
    body = assert_envelope(client.get("/config-schema"))
    props = body["data"]["properties"]
    assert {"temp_min", "temp_max", "humidity_max", "offline_timeout_sec"} <= set(props)


def test_activate_then_status(client):
    body = assert_envelope(activate(client, TENANT_A, KEY_A, {"temp_max": 6.0}))
    assert body["data"]["activated"] is True

    body = assert_envelope(status(client, TENANT_A, KEY_A))
    assert body["status"] == "ok"
    assert body["data"]["state"] == "running"
    assert body["data"]["config"]["temp_max"] == 6.0


@pytest.mark.parametrize("headers, code", [
    ({}, 400),                                            # no X-Tenant-Id
    ({"X-Tenant-Id": TENANT_A}, 401),                     # no key
    ({"X-Tenant-Id": TENANT_A, "Authorization": "Basic abc"}, 401),
])
def test_activate_rejects_missing_identity(client, headers, code):
    resp = client.post("/tenant/activate", headers=headers, json={"config": {}})
    assert resp.status_code == code
    assert assert_envelope(resp)["status"] == "error"


def test_status_wrong_key_and_unknown_tenant(client):
    activate(client, TENANT_A, KEY_A)
    resp = status(client, TENANT_A, "wrong-key")
    assert resp.status_code == 401 and assert_envelope(resp)["status"] == "error"
    resp = status(client, "nobody", KEY_A)
    assert resp.status_code == 404 and assert_envelope(resp)["status"] == "error"


def test_deactivate_purges_everything(client, noyau):
    activate(client, TENANT_A, KEY_A)
    reading(TENANT_A, temp=20.0)                          # creates a reading AND an alert
    assert rows("last_reading", TENANT_A) and rows("alert_log", TENANT_A)

    resp = client.post("/tenant/deactivate", headers={"Authorization": f"Bearer {KEY_A}", "X-Tenant-Id": TENANT_A})
    body = assert_envelope(resp)
    assert body["data"]["deactivated"] is True and body["data"]["data_purged"] is True
    assert rows("tenants", TENANT_A) == []
    assert rows("last_reading", TENANT_A) == []
    assert rows("alert_log", TENANT_A) == []
    assert status(client, TENANT_A, KEY_A).status_code == 404


def test_deactivate_with_wrong_key_keeps_the_data(client, noyau):
    activate(client, TENANT_A, KEY_A)
    reading(TENANT_A)
    resp = client.post("/tenant/deactivate", headers={"Authorization": "Bearer wrong", "X-Tenant-Id": TENANT_A})
    assert resp.status_code == 401 and assert_envelope(resp)["status"] == "error"
    assert rows("tenants", TENANT_A) and rows("last_reading", TENANT_A)


@pytest.mark.parametrize("method, path, kwargs, code", [
    ("get", "/does-not-exist", {}, 404),
    ("delete", "/health", {}, 405),
    ("post", "/tenant/activate", {"content": b"{not json", "headers": {"Content-Type": "application/json",
                                  "X-Tenant-Id": "x", "Authorization": "Bearer k"}}, 422),
])
def test_errors_still_use_the_envelope(client, method, path, kwargs, code):
    resp = getattr(client, method)(path, **kwargs)
    assert resp.status_code == code
    assert assert_envelope(resp)["status"] == "error"


@pytest.mark.xfail(strict=True, reason="Known gap (security doc): activate accepts any key and overwrites "
                                       "an existing company. Remove this marker once it is fixed.")
def test_activate_cannot_take_over_an_existing_company(client):
    activate(client, TENANT_A, KEY_A)
    resp = activate(client, TENANT_A, "attacker-key", {"temp_max": 99})
    assert resp.status_code in (401, 403, 409)
    assert status(client, TENANT_A, KEY_A).status_code == 200
