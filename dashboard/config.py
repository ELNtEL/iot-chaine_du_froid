import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv_files() -> None:
    """Read .env from dashboard/ or the project folder, without overriding real environment variables."""
    for env_path in (BASE_DIR / ".env", BASE_DIR.parent / ".env"):
        if not env_path.exists():
            continue
        try:
            for raw in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key, val = key.strip(), val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
        except Exception:
            pass


_load_dotenv_files()

PREFS_FILE = Path(os.getenv("PREFS_FILE", str(BASE_DIR / "ui_prefs.json")))

# Set by docker-compose: these always win over what was saved, so a container never points at "localhost".
ENV_OVERRIDES = {k: os.environ[e] for k, e in (("agent_url", "AGENT_URL"), ("db_path", "AGENT_DB_PATH"),
                                               ("influx_url", "INFLUX_URL")) if os.environ.get(e)}

DEFAULTS = {
    "agent_url": os.getenv("AGENT_URL", "http://localhost:8001").rstrip("/"),
    "tenant_id": os.getenv("TENANT_ID", ""),
    "api_key": os.getenv("AGENT_API_KEY", ""),
    "db_path": os.getenv("AGENT_DB_PATH", "../agent.db"),
    "influx_url": os.getenv("INFLUX_URL", "http://localhost:8086").rstrip("/"),
    "influx_token": os.getenv("INFLUX_TOKEN", ""),
    "influx_org": os.getenv("INFLUX_ORG", "estin_iot"),
    "influx_bucket": os.getenv("INFLUX_BUCKET", "cold_chain_telemetry"),
    "theme": "braun",
    "acked": {},
}

EDITABLE = ("agent_url", "tenant_id", "api_key", "db_path", "influx_url", "influx_token",
            "influx_org", "influx_bucket", "theme")
SECRETS = ("api_key", "influx_token")


def resolve_db_path(db_path: str) -> Path:
    """Find agent.db whether the dashboard is started from dashboard/ or from the project folder."""
    p = Path((db_path or "").strip() or DEFAULTS["db_path"])
    candidates = [p] if p.is_absolute() else [BASE_DIR / p, BASE_DIR.parent / "agent.db", Path.cwd() / p]
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return candidates[0]


def load_prefs() -> dict:
    prefs = dict(DEFAULTS)
    if PREFS_FILE.exists():
        try:
            saved = json.loads(PREFS_FILE.read_text(encoding="utf-8"))
            prefs.update({k: v for k, v in saved.items() if k in DEFAULTS and v not in (None, "")})
        except Exception:
            pass
    prefs.update(ENV_OVERRIDES)
    return prefs


def save_prefs(prefs: dict) -> None:
    clean = {k: prefs[k] for k in DEFAULTS if k in prefs}
    PREFS_FILE.parent.mkdir(parents=True, exist_ok=True)
    PREFS_FILE.write_text(json.dumps(clean, indent=2, ensure_ascii=False), encoding="utf-8")


def public_prefs(prefs: dict) -> dict:
    """Preferences as sent to the browser: secrets are never sent, only whether they are set."""
    out = {k: v for k, v in prefs.items() if k not in SECRETS and k != "acked"}
    for k in SECRETS:
        out[f"{k}_set"] = bool(prefs.get(k))
    return out
