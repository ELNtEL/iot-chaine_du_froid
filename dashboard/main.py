"""ColdChain dashboard: a read-only view of what agent.py knows. Only real sensor data is shown."""
import argparse
import csv
import io
import os
import threading
import time
import webbrowser
from typing import List, Optional

import uvicorn
from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agent_client import AgentClient
from config import BASE_DIR, EDITABLE, load_prefs, public_prefs, save_prefs
from telemetry_store import devices_from_alerts, influx_history, influx_latest_devices, influx_raw, read_sqlite_alerts

STATIC_DIR = BASE_DIR / "static"
DEFAULT_LIMITS = {"temp_min": 2.0, "temp_max": 8.0, "humidity_max": 80.0, "offline_timeout_sec": 120}

app = FastAPI(title="ColdChain dashboard")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class PrefsUpdate(BaseModel):
    agent_url: Optional[str] = None
    tenant_id: Optional[str] = None
    api_key: Optional[str] = None
    db_path: Optional[str] = None
    influx_url: Optional[str] = None
    influx_token: Optional[str] = None
    influx_org: Optional[str] = None
    influx_bucket: Optional[str] = None
    theme: Optional[str] = None


class AckRequest(BaseModel):
    ids: List[int]


def acked_ids(prefs: dict) -> set:
    return set((prefs.get("acked") or {}).get(prefs["tenant_id"], []))


@app.get("/")
def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/bootstrap")
def api_bootstrap():
    return {"prefs": public_prefs(load_prefs())}


@app.post("/api/prefs")
def api_update_prefs(body: PrefsUpdate):
    prefs = load_prefs()
    for k, v in body.model_dump(exclude_none=True).items():
        if k in EDITABLE and not (k in ("api_key", "influx_token") and v == ""):   # empty secret = keep the old one
            prefs[k] = v.strip().rstrip("/") if k.endswith("_url") else (v.strip() if isinstance(v, str) else v)
    save_prefs(prefs)
    return {"status": "ok", "prefs": public_prefs(prefs)}


@app.get("/api/snapshot")
async def api_snapshot():
    prefs = load_prefs()
    client = AgentClient(prefs["agent_url"], prefs["tenant_id"], prefs["api_key"])
    health, status = await client.health(), await client.status()
    agent_online = health.get("status") == "ok"
    tenant_ok = status.get("status") == "ok"
    data = (status.get("data") or {}) if tenant_ok else {}

    alerts = read_sqlite_alerts(prefs["db_path"], prefs["tenant_id"], limit=200)
    devices = devices_from_alerts(alerts)
    devices.update(await influx_latest_devices(prefs, prefs["tenant_id"]))

    nodes = []
    for d in data.get("depots", []):
        device = devices.get(d["depot_id"])
        nodes.append({
            "depot_id": d["depot_id"],
            "device_id": device,
            "role": "node" if (device or "").startswith("node") else ("gateway" if device else "unknown"),
            "temperature": d.get("temperature"),
            "humidity": d.get("humidity"),
            "status": d.get("status"),
            "hum_status": d.get("hum_status"),
            "ts": d.get("ts"),
        })
    nodes.sort(key=lambda n: (n["role"] != "gateway", n["device_id"] or n["depot_id"]))

    acked = acked_ids(prefs)
    return {
        "server_ts": int(time.time()),
        "agent_online": agent_online,
        "tenant_ok": tenant_ok,
        "tenant_error": None if tenant_ok else status.get("error"),
        "uptime": (health.get("data") or {}).get("uptime_seconds", 0) if agent_online else 0,
        "pending_alerts": data.get("pending_alerts", 0),
        "unacked_alerts": sum(1 for a in alerts if a["severity"] in ("critical", "high", "medium") and a["id"] not in acked),
        "limits": {**DEFAULT_LIMITS, **(data.get("config") or {})},
        "nodes": nodes,
    }


@app.get("/api/history")
async def api_history(depot_id: str = Query(...), hours: int = Query(6, ge=1, le=720)):
    prefs = load_prefs()
    data = await influx_history(prefs, prefs["tenant_id"], depot_id, hours)
    if data is None:
        return {"timestamps": [], "temperature_celsius": [], "humidity_percent": [], "source": "INFLUXDB_OFF"}
    data["source"] = "INFLUXDB_LIVE" if data["timestamps"] else "INFLUXDB_EMPTY"
    return data


@app.get("/api/history/export")
async def api_history_export(depot_id: str = Query(...), hours: int = Query(6, ge=1, le=720)):
    """HACCP export: every reading as measured, not averages."""
    prefs = load_prefs()
    data = await influx_raw(prefs, prefs["tenant_id"], depot_id, hours) or {
        "timestamps": [], "device_ids": [], "temperature_celsius": [], "humidity_percent": []}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["timestamp_utc", "tenant_id", "depot_id", "device_id", "temperature_celsius", "humidity_percent"])
    for ts, dev, t, h in zip(data["timestamps"], data["device_ids"], data["temperature_celsius"], data["humidity_percent"]):
        w.writerow([ts, prefs["tenant_id"], depot_id, dev, t, h])
    return PlainTextResponse(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="haccp_{depot_id}_{hours}h.csv"'},
    )


@app.get("/api/alerts")
def api_alerts():
    prefs = load_prefs()
    acked = acked_ids(prefs)
    rows = read_sqlite_alerts(prefs["db_path"], prefs["tenant_id"])
    return {"alerts": [{**r, "acked": r["id"] in acked} for r in rows]}


@app.post("/api/alerts/ack")
def api_ack_alerts(body: AckRequest):
    prefs = load_prefs()
    acked_map = dict(prefs.get("acked") or {})
    acked_map[prefs["tenant_id"]] = sorted(acked_ids(prefs) | set(body.ids))
    prefs["acked"] = acked_map
    save_prefs(prefs)
    return {"status": "ok"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ColdChain dashboard")
    parser.add_argument("--port", type=int, default=int(os.getenv("UI_PORT", "8090")))
    parser.add_argument("--host", default="127.0.0.1", help="0.0.0.0 inside Docker only")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    parser.add_argument("--live", action="store_true", help="accepted for compatibility; the dashboard is always live")
    args = parser.parse_args()

    url = f"http://localhost:{args.port}"
    if not args.no_browser:
        threading.Timer(0.9, lambda: webbrowser.open(url)).start()
    print(f"ColdChain dashboard -> {url}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
