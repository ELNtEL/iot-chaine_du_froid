"""Contract section 7 and DEVELOPER_INSTRUCTIONS checklist: two test companies never see each other."""
from conftest import KEY_A, KEY_B, TENANT_A, TENANT_B, activate, reading, rows, status


def setup_two_companies(client):
    activate(client, TENANT_A, KEY_A, {"temp_max": 8.0})
    activate(client, TENANT_B, KEY_B, {"temp_max": 30.0})


def test_a_key_cannot_read_b(client, noyau):
    setup_two_companies(client)
    assert status(client, TENANT_B, KEY_A).status_code == 401
    assert status(client, TENANT_A, KEY_B).status_code == 401


def test_each_company_only_sees_its_own_depots(client, noyau):
    setup_two_companies(client)
    reading(TENANT_A, depot="depot_a", device="node_a", temp=5.0)
    reading(TENANT_B, depot="depot_b", device="node_b", temp=5.0)

    depots_a = {d["depot_id"] for d in status(client, TENANT_A, KEY_A).json()["data"]["depots"]}
    depots_b = {d["depot_id"] for d in status(client, TENANT_B, KEY_B).json()["data"]["depots"]}
    assert depots_a == {"depot_a"}
    assert depots_b == {"depot_b"}


def test_same_depot_name_in_two_companies_stays_separate(client, noyau):
    setup_two_companies(client)
    reading(TENANT_A, depot="entrepot", temp=20.0)       # too warm for A (max 8)
    reading(TENANT_B, depot="entrepot", temp=20.0)       # fine for B (max 30)
    assert rows("last_reading", TENANT_A)[0]["status"] == "ALERTE"
    assert rows("last_reading", TENANT_B)[0]["status"] == "OK"


def test_alerts_go_out_with_the_right_company_and_key(client, noyau):
    setup_two_companies(client)
    reading(TENANT_A, temp=20.0)
    events_a, events_b = noyau.events(TENANT_A), noyau.events(TENANT_B)
    assert len(events_a) == 1 and events_b == []
    call = next(c for c in noyau.calls if c["url"].endswith("/webhooks/agent-events"))
    assert call["headers"]["Authorization"] == f"Bearer {KEY_A}"


def test_deactivating_a_leaves_b_untouched(client, noyau):
    setup_two_companies(client)
    reading(TENANT_A, temp=20.0)
    reading(TENANT_B, temp=40.0)
    client.post("/tenant/deactivate", headers={"Authorization": f"Bearer {KEY_A}", "X-Tenant-Id": TENANT_A})
    assert rows("last_reading", TENANT_A) == [] and rows("alert_log", TENANT_A) == []
    assert rows("last_reading", TENANT_B) and rows("alert_log", TENANT_B)
    assert status(client, TENANT_B, KEY_B).status_code == 200


def test_device_cannot_claim_another_company_in_its_payload(client, noyau):
    setup_two_companies(client)
    # published on A's topic, but the JSON says B: rejected, nothing stored for either company
    reading(TENANT_B, topic=f"tenant/{TENANT_A}/depot/depot_1/sensor/node_01")
    assert rows("last_reading", TENANT_A) == [] and rows("last_reading", TENANT_B) == []


def test_inactive_company_is_ignored(client, noyau):
    reading("not-subscribed", temp=50.0)
    assert rows("last_reading", "not-subscribed") == []
    assert noyau.calls == []
