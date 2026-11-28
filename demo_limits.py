"""Switch the company's limits between demo values (room temperature) and real cold-chain values.

  python demo_limits.py demo   -> 15-25 C, humidity max 60 %, sensor silent after 60 s
  python demo_limits.py real   -> 2-8 C,  humidity max 80 %, sensor silent after 120 s

Re-activates the company with the API key it already has, so nothing else changes.
Run it from the coldchain folder while agent.py is running.
"""
import json
import sqlite3
import sys
import urllib.request

TENANT = "d67ec3a6-92b9-4df1-aac8-be47b8dfdb09"
AGENT = "http://localhost:8001"

LIMITS = {
    "demo": {"temp_min": 15.0, "temp_max": 25.0, "humidity_max": 60.0, "offline_timeout_sec": 60},
    "real": {"temp_min": 2.0, "temp_max": 8.0, "humidity_max": 80.0, "offline_timeout_sec": 120},
}

mode = sys.argv[1] if len(sys.argv) > 1 else ""
if mode not in LIMITS:
    sys.exit("usage: python demo_limits.py demo|real")

row = sqlite3.connect("agent.db").execute("SELECT api_key FROM tenants WHERE tenant_id = ?", (TENANT,)).fetchone()
if row is None:
    sys.exit("This company is not active in the agent.")

req = urllib.request.Request(
    f"{AGENT}/tenant/activate",
    data=json.dumps({"config": LIMITS[mode]}).encode(),
    headers={"Authorization": f"Bearer {row[0]}", "X-Tenant-Id": TENANT, "Content-Type": "application/json"},
    method="POST",
)
print(urllib.request.urlopen(req, timeout=5).read().decode())
print(f"Limits set to {mode}: {LIMITS[mode]}")
