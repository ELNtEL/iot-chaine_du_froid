"""Read-only access to the data agent.py produces: its SQLite database and InfluxDB."""
import csv
import io
import json
import sqlite3
from typing import Dict, List, Optional

import httpx

from config import resolve_db_path


def _escape_flux(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


# ---------------------------------------------------------------- SQLite (agent.db)
def read_sqlite_alerts(db_path: str, tenant_id: str, limit: int = 150) -> List[dict]:
    p = resolve_db_path(db_path)
    if not p.exists():
        return []
    try:
        conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, event_type, severity, data_json, created_at, delivered, attempts "
            "FROM alert_log WHERE tenant_id = ? ORDER BY id DESC LIMIT ?",
            (tenant_id, limit),
        ).fetchall()
        conn.close()
    except Exception:
        return []
    out = []
    for r in rows:
        try:
            data = json.loads(r["data_json"])
        except Exception:
            data = {}
        out.append({
            "id": r["id"],
            "event_type": r["event_type"],
            "severity": r["severity"],
            "data": data,
            "created_at": r["created_at"],
            "delivered": r["delivered"],
            "attempts": r["attempts"],
        })
    return out


def devices_from_alerts(alerts: List[dict]) -> Dict[str, str]:
    """Last device_id seen per depot in the agent's alerts (used when InfluxDB is off)."""
    by_depot: Dict[str, str] = {}
    for a in alerts:
        d = a.get("data") or {}
        if d.get("depot_id") and d.get("device_id") and d["depot_id"] not in by_depot:
            by_depot[d["depot_id"]] = d["device_id"]
    return by_depot


# ---------------------------------------------------------------- InfluxDB
def _parse_flux_csv(text: str) -> List[dict]:
    lines = [l for l in text.splitlines() if l.strip() and not l.startswith("#")]
    if len(lines) < 2:
        return []
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    return [row for row in reader if row.get("_time") and row.get("_time") != "_time"]


async def _flux(prefs: dict, query: str, timeout: float = 4.0) -> Optional[List[dict]]:
    """Run a Flux query. None = InfluxDB not configured or not reachable."""
    if not prefs.get("influx_token"):
        return None
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{prefs['influx_url'].rstrip('/')}/api/v2/query",
                params={"org": prefs["influx_org"]},
                headers={
                    "Authorization": f"Token {prefs['influx_token']}",
                    "Accept": "application/csv",
                    "Content-Type": "application/vnd.flux",
                },
                content=query,
            )
        if resp.status_code != 200:
            return None
        return _parse_flux_csv(resp.text)
    except Exception:
        return None


def _base(prefs: dict, tenant_id: str, start: str) -> str:
    return (f'from(bucket: "{_escape_flux(prefs["influx_bucket"])}")\n'
            f"  |> range(start: {start})\n"
            f'  |> filter(fn: (r) => r._measurement == "cold_chain_reading")\n'
            f'  |> filter(fn: (r) => r.tenant_id == "{_escape_flux(tenant_id)}")\n'
            f'  |> filter(fn: (r) => r._field == "temperature_celsius" or r._field == "humidity_percent")\n')


async def influx_latest_devices(prefs: dict, tenant_id: str) -> Dict[str, str]:
    """device_id of the most recent reading per depot."""
    rows = await _flux(prefs, _base(prefs, tenant_id, "-24h") + "  |> last()\n", timeout=2.5)
    out: Dict[str, str] = {}
    for r in sorted(rows or [], key=lambda r: r.get("_time", "")):
        if r.get("depot_id") and r.get("device_id"):
            out[r["depot_id"]] = r["device_id"]
    return out


def _series(rows: List[dict], with_device: bool) -> dict:
    points: Dict[tuple, dict] = {}
    for r in rows:
        key = (r["_time"], r.get("device_id", "")) if with_device else (r["_time"],)
        pt = points.setdefault(key, {"t": r["_time"], "device_id": r.get("device_id", "")})
        try:
            pt[r["_field"]] = round(float(r["_value"]), 2)
        except (KeyError, ValueError):
            pass
    ordered = sorted(points.values(), key=lambda p: p["t"])
    return {
        "timestamps": [p["t"] for p in ordered],
        "device_ids": [p["device_id"] for p in ordered],
        "temperature_celsius": [p.get("temperature_celsius") for p in ordered],
        "humidity_percent": [p.get("humidity_percent") for p in ordered],
    }


async def influx_history(prefs: dict, tenant_id: str, depot_id: str, hours: int) -> Optional[dict]:
    """Averaged series for the charts (one point per window)."""
    every = max(10, hours * 10)
    query = (_base(prefs, tenant_id, f"-{hours}h")
             + f'  |> filter(fn: (r) => r.depot_id == "{_escape_flux(depot_id)}")\n'
             + f"  |> aggregateWindow(every: {every}s, fn: mean, createEmpty: false)\n")
    rows = await _flux(prefs, query)
    return None if rows is None else _series(rows, with_device=False)


async def influx_raw(prefs: dict, tenant_id: str, depot_id: str, hours: int) -> Optional[dict]:
    """Every reading as it was measured, for the HACCP export (no averaging)."""
    query = (_base(prefs, tenant_id, f"-{hours}h")
             + f'  |> filter(fn: (r) => r.depot_id == "{_escape_flux(depot_id)}")\n')
    rows = await _flux(prefs, query, timeout=15.0)
    return None if rows is None else _series(rows, with_device=True)
