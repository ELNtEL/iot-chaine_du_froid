// ColdChain dashboard: every value shown comes from agent.py, agent.db or InfluxDB. Nothing is invented.

const state = {
  prefs: {},
  snapshot: null,
  selected: null,          // depot_id of the selected node
  view: "nodes",
  histDepot: null,
  histHours: 6,
  alertSev: "ALL",
  alertZone: "ALL",
  lastAlerts: [],
  sparkChart: null,
  histChart: null,
};

const $ = (id) => document.getElementById(id);

// Text coming from devices or the agent is escaped before it is put into HTML.
function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("toast-stack").appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

function fmtAge(ts, now) {
  if (!ts) return "—";
  const d = Math.max(0, (now || Math.floor(Date.now() / 1000)) - ts);
  if (d < 60) return `${d}s`;
  if (d < 3600) return `${Math.floor(d / 60)}m`;
  return `${Math.floor(d / 3600)}h`;
}

const fmtUtc = (ts) => new Date(ts * 1000).toISOString().replace("T", " ").slice(0, 19);
const fmtNum = (v, digits, unit) => (v == null ? "—" : `${Number(v).toFixed(digits)} ${unit}`);
const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

async function apiGet(url) {
  return (await fetch(url)).json();
}

async function apiPost(url, body) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  return r.json();
}

// node_01 -> "Node 01"; the gateway gets its own label
function nodeName(n) {
  if (n.role === "gateway") return "Passerelle";
  const id = n.device_id || n.depot_id;
  return id.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

const statusClass = (s) => (s === "OK" ? "ok" : s === "ALERTE" ? "danger" : "");
const statusColor = (s) => (s === "OK" ? cssVar("--ok") : s === "ALERTE" ? cssVar("--danger") : cssVar("--ink-3"));
const selectedNode = () => (state.snapshot?.nodes || []).find((n) => n.depot_id === state.selected);

// ---------------- THEME & VIEWS ----------------
function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  $("btn-theme-braun").classList.toggle("active", theme === "braun");
  $("btn-theme-cad").classList.toggle("active", theme === "cad");
  if (state.snapshot) {
    renderMap();
    refreshSparkline();
    if (state.view === "history") loadHistory();
  }
}

function switchView(view) {
  state.view = view;
  document.querySelectorAll(".nav-tab").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
  if (view === "nodes") setTimeout(() => { renderMap(); state.sparkChart?.resize(); }, 30);
  if (view === "history") loadHistory();
  if (view === "alerts") loadAlerts();
  if (view === "settings") loadSettings();
}

// ---------------- HEADER ----------------
function renderHeader() {
  const s = state.snapshot;
  const nodes = s.nodes;
  const online = nodes.filter((n) => n.status && n.status !== "OFFLINE").length;
  const alerts = nodes.filter((n) => n.status === "ALERTE" || n.hum_status === "ALERTE").length;
  const temps = nodes.filter((n) => n.status !== "OFFLINE").map((n) => n.temperature).filter((v) => v != null);

  $("hdr-site").textContent = state.prefs.tenant_id ? state.prefs.tenant_id.slice(0, 8) : "—";
  $("m-active").textContent = `${online}/${nodes.length}`;
  $("m-alerts").textContent = `${alerts}`;
  $("m-alerts").className = `m-val ${alerts ? "danger-txt" : "ok-txt"}`;
  $("m-avg").textContent = temps.length ? `${(temps.reduce((a, b) => a + b, 0) / temps.length).toFixed(1)}°C` : "—";
  $("m-limits").textContent = `${s.limits.temp_min}..${s.limits.temp_max}°C`;

  const badge = $("nav-alert-count");
  badge.textContent = s.unacked_alerts;
  badge.classList.toggle("hidden", !s.unacked_alerts);

  const stamp = $("hdr-status");
  if (!s.agent_online) {
    stamp.textContent = "AGENT HORS LIGNE";
    stamp.className = "status-stamp danger";
  } else if (!s.tenant_ok) {
    stamp.textContent = "TENANT REFUSÉ";
    stamp.className = "status-stamp warn";
  } else {
    stamp.textContent = `AGENT EN LIGNE · ${s.uptime}s`;
    stamp.className = "status-stamp ok";
  }
}

// ---------------- NODE MAP ----------------
function renderMap() {
  const box = $("node-map");
  const s = state.snapshot;
  if (!s) return;
  const nodes = s.nodes;
  if (!nodes.length) {
    box.innerHTML = `<div class="map-empty mono">${s.agent_online ? "AUCUNE MESURE REÇUE POUR CE TENANT" : "AGENT INJOIGNABLE"}</div>`;
    return;
  }

  const w = box.clientWidth || 800;
  const h = Math.max(260, box.clientHeight || 500);
  const cx = w / 2, cy = h / 2;
  const hub = nodes.find((n) => n.role === "gateway");
  const ring = nodes.filter((n) => n !== hub);
  const radius = Math.min(w, h) * 0.32;

  const pos = new Map();
  if (hub) pos.set(hub.depot_id, [cx, cy]);
  ring.forEach((n, i) => {
    const a = -Math.PI / 2 + (2 * Math.PI * i) / Math.max(1, ring.length);
    pos.set(n.depot_id, hub || ring.length > 1 ? [cx + radius * Math.cos(a), cy + radius * Math.sin(a)] : [cx, cy]);
  });

  const ink = cssVar("--ink"), ink3 = cssVar("--ink-3"), line = cssVar("--hairline-strong"), accent = cssVar("--accent");
  const parts = [`<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" xmlns="http://www.w3.org/2000/svg">`];

  if (hub) {
    ring.forEach((n) => {
      const [x, y] = pos.get(n.depot_id);
      const dash = n.status === "OFFLINE" ? ' stroke-dasharray="4 4"' : "";
      parts.push(`<line x1="${cx}" y1="${cy}" x2="${x}" y2="${y}" stroke="${line}" stroke-width="1"${dash}/>`);
    });
  }

  nodes.forEach((n) => {
    const [x, y] = pos.get(n.depot_id);
    const col = statusColor(n.status === "ALERTE" || n.hum_status === "ALERTE" ? "ALERTE" : n.status);
    const alert = n.status === "ALERTE" || n.hum_status === "ALERTE";
    const r = n.role === "gateway" ? 10 : 7;
    const reading = n.status === "OFFLINE"
      ? "HORS LIGNE"
      : `${fmtNum(n.temperature, 1, "°C")} · ${fmtNum(n.humidity, 0, "%")}`;
    parts.push(`<g class="node-pt${alert ? " alert" : ""}" data-did="${esc(n.depot_id)}" style="cursor:pointer">`);
    if (n.depot_id === state.selected) parts.push(`<circle cx="${x}" cy="${y}" r="${r + 7}" fill="none" stroke="${accent}" stroke-width="1.5"/>`);
    parts.push(`<circle class="dot" cx="${x}" cy="${y}" r="${r}" fill="${col}"/>`);
    parts.push(`<text x="${x}" y="${y + r + 18}" text-anchor="middle" fill="${ink}" font-size="12" font-weight="600" font-family="IBM Plex Sans, sans-serif">${esc(nodeName(n))}</text>`);
    parts.push(`<text x="${x}" y="${y + r + 33}" text-anchor="middle" fill="${col}" font-size="11" font-family="IBM Plex Mono, monospace">${esc(reading)}</text>`);
    parts.push(`<text x="${x}" y="${y + r + 47}" text-anchor="middle" fill="${ink3}" font-size="9.5" font-family="IBM Plex Mono, monospace">${esc(n.depot_id)}</text>`);
    parts.push(`</g>`);
  });
  parts.push(`</svg>`);
  box.innerHTML = parts.join("");
  box.querySelectorAll(".node-pt").forEach((g) => g.addEventListener("click", () => select(g.dataset.did)));
}

// ---------------- TABLE & INSPECTOR ----------------
function renderTable() {
  const s = state.snapshot;
  $("drawer-meta").textContent = `${s.nodes.length} NŒUD${s.nodes.length > 1 ? "S" : ""} · CLIC LIGNE POUR SÉLECTIONNER`;
  $("live-tbody").innerHTML = s.nodes.map((n) => {
    const tCls = n.status === "ALERTE" ? "danger-txt" : n.status === "OK" ? "ok-txt" : "muted-txt";
    const hCls = n.hum_status === "ALERTE" ? "danger-txt" : "";
    return `
      <tr class="${n.depot_id === state.selected ? "selected" : ""}" data-did="${esc(n.depot_id)}">
        <td><strong>${esc(nodeName(n))}</strong> <span class="muted-txt mono">${esc(n.device_id || "")}</span></td>
        <td class="mono">${esc(n.depot_id)}</td>
        <td class="mono ${tCls}"><strong>${fmtNum(n.temperature, 1, "°C")}</strong></td>
        <td class="mono ${hCls}">${fmtNum(n.humidity, 1, "%")}</td>
        <td class="mono muted-txt">${fmtAge(n.ts, s.server_ts)}</td>
        <td class="align-right"><span class="status-stamp ${statusClass(n.status)}">${esc(n.status || "—")}</span></td>
      </tr>`;
  }).join("");
  $("live-tbody").querySelectorAll("tr").forEach((tr) => tr.addEventListener("click", () => select(tr.dataset.did)));
}

function renderInspector() {
  const s = state.snapshot;
  const n = selectedNode();
  if (!n) return;
  const { temp_min: tmin, temp_max: tmax, humidity_max: hmax } = s.limits;
  const t = n.temperature;

  $("insp-code").textContent = n.device_id || "capteur inconnu";
  $("insp-name").textContent = nodeName(n);
  $("insp-profile").textContent = n.role === "gateway" ? "Passerelle Wi-Fi / MQTT" : n.role === "node" ? "Nœud ESP-NOW" : "—";
  $("insp-status").textContent = n.status || "—";
  $("insp-status").className = `status-stamp ${statusClass(n.status)}`;

  const tempEl = $("insp-temp");
  tempEl.textContent = n.status === "OFFLINE" ? "HORS LIGNE" : fmtNum(t, 1, "°C");
  tempEl.className = `hero-temp ${n.status === "OK" ? "ok-txt" : n.status === "ALERTE" ? "danger-txt" : "muted-txt"}`;

  const delta = $("insp-delta");
  let txt = "CONFORME", cls = "ok-txt";
  if (n.status === "OFFLINE" || t == null) { txt = "CAPTEUR SILENCIEUX"; cls = "muted-txt"; }
  else if (t > tmax) { txt = `+${(t - tmax).toFixed(1)}°C > MAX`; cls = "danger-txt"; }
  else if (t < tmin) { txt = `${(t - tmin).toFixed(1)}°C < MIN`; cls = "danger-txt"; }
  else if (n.hum_status === "ALERTE") { txt = `HUM > ${hmax}%`; cls = "danger-txt"; }
  delta.textContent = txt;
  delta.className = `temp-delta ${cls}`;

  const span = Math.max(2, tmax - tmin);
  const lo = tmin - span * 0.55, hi = tmax + span * 0.55;
  const safeLeft = ((tmin - lo) / (hi - lo)) * 100, safeW = ((tmax - tmin) / (hi - lo)) * 100;
  const needle = t != null && n.status !== "OFFLINE"
    ? `<div class="scale-needle ${n.status === "ALERTE" ? "alerte" : ""}" style="left:${Math.max(1, Math.min(99, ((t - lo) / (hi - lo)) * 100)).toFixed(1)}%"></div>`
    : "";
  $("insp-scale").innerHTML = `
    <div class="scale-track"><div class="scale-safe" style="left:${safeLeft.toFixed(1)}%; width:${safeW.toFixed(1)}%"></div>${needle}</div>
    <div class="scale-labels"><span>${lo.toFixed(0)}°C</span><span>SEUILS ${tmin}°C .. ${tmax}°C</span><span>${hi.toFixed(0)}°C</span></div>`;

  $("insp-hum").textContent = fmtNum(n.humidity, 1, "%");
  $("insp-hum").className = `cell-val ${n.hum_status === "ALERTE" ? "danger-txt" : ""}`;
  $("insp-hummax").textContent = `${hmax} %`;
  $("insp-depot").textContent = n.depot_id;
  $("insp-age").textContent = n.ts ? `il y a ${fmtAge(n.ts, s.server_ts)}` : "—";
}

async function refreshSparkline() {
  const n = selectedNode();
  if (!n) return;
  const data = await apiGet(`/api/history?depot_id=${encodeURIComponent(n.depot_id)}&hours=6`);
  $("insp-spark-src").textContent = { INFLUXDB_LIVE: "INFLUXDB", INFLUXDB_EMPTY: "INFLUXDB VIDE", INFLUXDB_OFF: "INFLUXDB HORS LIGNE" }[data.source] || "—";
  if (typeof echarts === "undefined") {
    $("insp-spark").innerHTML = `<div class="mono muted-txt" style="padding:18px 0;font-size:10px;">Graphique indisponible hors connexion</div>`;
    return;
  }
  state.sparkChart = state.sparkChart || echarts.init($("insp-spark"));
  const { temp_min: tmin, temp_max: tmax } = state.snapshot.limits;
  const grid = cssVar("--chart-grid"), lbl = cssVar("--ink-3");
  state.sparkChart.setOption({
    animation: false,
    grid: { left: 32, right: 8, top: 8, bottom: 20 },
    xAxis: { type: "category", data: data.timestamps.map((t) => t.slice(11, 16)), axisLine: { lineStyle: { color: grid } }, axisLabel: { color: lbl, fontSize: 9, fontFamily: "IBM Plex Mono" } },
    yAxis: { type: "value", scale: true, splitLine: { lineStyle: { color: grid } }, axisLabel: { color: lbl, fontSize: 9, fontFamily: "IBM Plex Mono" } },
    series: [{
      type: "line", data: data.temperature_celsius, showSymbol: false,
      lineStyle: { width: 1.7, color: n.status === "ALERTE" ? cssVar("--danger") : cssVar("--chart-line") },
      markArea: { silent: true, itemStyle: { color: "rgba(37, 111, 69, 0.11)" }, data: [[{ yAxis: tmin }, { yAxis: tmax }]] },
    }],
  }, true);
}

function select(depotId) {
  if (!depotId) return;
  state.selected = depotId;
  renderMap();
  renderTable();
  renderInspector();
  refreshSparkline();
}

// ---------------- HISTORY & HACCP ----------------
function fillNodeSelect(sel, current, withAll) {
  const nodes = state.snapshot?.nodes || [];
  sel.innerHTML = (withAll ? `<option value="ALL">Tous</option>` : "")
    + nodes.map((n) => `<option value="${esc(n.depot_id)}">${esc(nodeName(n))} — ${esc(n.depot_id)}</option>`).join("");
  const values = [...sel.options].map((o) => o.value);
  sel.value = values.includes(current) ? current : (values[0] || "");
  return sel.value;
}

async function loadHistory() {
  const did = fillNodeSelect($("hist-depot"), state.histDepot || state.selected, false);
  state.histDepot = did;
  if (!did) return;
  const data = await apiGet(`/api/history?depot_id=${encodeURIComponent(did)}&hours=${state.histHours}`);
  $("hist-source").textContent = {
    INFLUXDB_LIVE: "SOURCE : INFLUXDB",
    INFLUXDB_EMPTY: "SOURCE : INFLUXDB (aucune mesure sur la période)",
    INFLUXDB_OFF: "INFLUXDB INJOIGNABLE (docker compose up -d)",
  }[data.source] || data.source;

  const { temp_min: tmin, temp_max: tmax } = state.snapshot.limits;
  const valid = data.temperature_celsius.filter((v) => v != null);
  if (valid.length) {
    const comp = ((100 * valid.filter((v) => v >= tmin && v <= tmax).length) / valid.length).toFixed(1);
    $("h-min").textContent = `${Math.min(...valid).toFixed(2)} °C`;
    $("h-max").textContent = `${Math.max(...valid).toFixed(2)} °C`;
    $("h-avg").textContent = `${(valid.reduce((a, b) => a + b, 0) / valid.length).toFixed(2)} °C`;
    $("h-comp").textContent = `${comp} %`;
    $("h-comp").className = `stat-big ${Number(comp) >= 95 ? "ok-txt" : "warn-txt"}`;
  } else {
    ["h-min", "h-max", "h-avg", "h-comp"].forEach((id) => { $(id).textContent = "—"; });
    $("h-comp").className = "stat-big";
  }

  if (typeof echarts === "undefined") {
    $("hist-chart").innerHTML = `<div class="mono muted-txt" style="padding:32px;text-align:center;">Graphique indisponible hors connexion. Utilisez EXPORTER CSV HACCP.</div>`;
    return;
  }
  if (!state.histChart) {
    state.histChart = echarts.init($("hist-chart"));
    window.addEventListener("resize", () => state.histChart?.resize());
  }
  const ink = cssVar("--ink"), ink2 = cssVar("--ink-2"), ink3 = cssVar("--ink-3"), grid = cssVar("--chart-grid");
  const danger = cssVar("--danger"), surf = cssVar("--bg-surface");
  const labels = data.timestamps.map((t) => (state.histHours > 24 ? `${t.slice(8, 10)}/${t.slice(5, 7)} ${t.slice(11, 16)}` : t.slice(11, 19)));
  const axis = { color: ink3, fontFamily: "IBM Plex Mono", fontSize: 10 };
  state.histChart.setOption({
    backgroundColor: "transparent",
    tooltip: { trigger: "axis", backgroundColor: surf, borderColor: grid, textStyle: { color: ink, fontFamily: "IBM Plex Mono", fontSize: 11 } },
    legend: { data: ["Température (°C)", "Humidité (%)"], textStyle: { color: ink2, fontFamily: "IBM Plex Mono", fontSize: 11 } },
    grid: { left: 48, right: 48, top: 40, bottom: 56 },
    dataZoom: [{ type: "inside" }, { type: "slider", height: 18, bottom: 10, borderColor: grid }],
    xAxis: { type: "category", data: labels, axisLine: { lineStyle: { color: grid } }, axisLabel: axis },
    yAxis: [
      { type: "value", name: "°C", scale: true, nameTextStyle: { color: ink2, fontFamily: "IBM Plex Mono" }, splitLine: { lineStyle: { color: grid } }, axisLabel: axis },
      { type: "value", name: "%", min: 0, max: 100, nameTextStyle: { color: ink3, fontFamily: "IBM Plex Mono" }, splitLine: { show: false }, axisLabel: axis },
    ],
    series: [
      {
        name: "Température (°C)", type: "line", data: data.temperature_celsius, showSymbol: false,
        lineStyle: { width: 2.1, color: ink },
        markArea: { silent: true, itemStyle: { color: "rgba(37, 111, 69, 0.09)" }, data: [[{ yAxis: tmin }, { yAxis: tmax }]] },
        markLine: {
          silent: true, symbol: "none", lineStyle: { type: "dashed", color: danger, width: 1.2 },
          label: { color: danger, fontFamily: "IBM Plex Mono", fontSize: 10 },
          data: [{ yAxis: tmax, name: "MAX" }, { yAxis: tmin, name: "MIN" }],
        },
      },
      { name: "Humidité (%)", type: "line", yAxisIndex: 1, data: data.humidity_percent, showSymbol: false, lineStyle: { width: 1.1, color: ink3 } },
    ],
  }, true);
  state.histChart.resize();
}

// ---------------- ALERTS ----------------
async function loadAlerts() {
  state.alertZone = fillNodeSelect($("alert-zone-filter"), state.alertZone, true);
  const all = (await apiGet("/api/alerts")).alerts;

  $("a-crit").textContent = all.filter((r) => r.severity === "critical").length;
  $("a-high").textContent = all.filter((r) => r.severity === "high" || r.severity === "medium").length;
  $("a-unack").textContent = all.filter((r) => !r.acked).length;

  const rows = all.filter((r) =>
    (state.alertSev === "ALL" || r.severity === state.alertSev) &&
    (state.alertZone === "ALL" || r.data?.depot_id === state.alertZone));
  state.lastAlerts = rows;

  const tbody = $("alerts-tbody");
  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="6" style="text-align:center; padding:42px; color:var(--ink-3);" class="mono">AUCUNE ALERTE POUR CE FILTRE</td></tr>`;
    return;
  }
  const deliv = { 0: ["EN ATTENTE", "warn-txt"], 1: ["CONFIRMÉ", "ok-txt"], 2: ["REFUSÉ", "danger-txt"] };
  tbody.innerHTML = rows.map((r) => {
    const [dTxt, dCls] = deliv[r.delivered] || ["INCONNU", "muted-txt"];
    const sevCls = r.severity === "critical" ? "danger" : (r.severity === "high" || r.severity === "medium") ? "warn" : "";
    const where = [r.data?.device_id, r.data?.depot_id].filter(Boolean).join(" · ") || "—";
    return `
      <tr class="sev-${esc(r.severity)} ${r.acked ? "acked" : ""}">
        <td class="mono muted-txt">${fmtUtc(r.created_at)}</td>
        <td><span class="status-stamp ${sevCls}">${esc(r.severity.toUpperCase())}</span></td>
        <td class="mono">${esc(where)}</td>
        <td><div>${esc(r.data?.message || r.event_type)}</div><div class="mono muted-txt" style="font-size:10px;">${esc(r.event_type)}</div></td>
        <td class="mono ${dCls}">${dTxt} (${Number(r.attempts) || 0}x)</td>
        <td class="align-right">${r.acked ? `<span class="mono muted-txt">ACQUITTÉE</span>` : `<button class="mech-btn" data-ack="${Number(r.id)}">ACQUITTER</button>`}</td>
      </tr>`;
  }).join("");
  tbody.querySelectorAll("[data-ack]").forEach((btn) => btn.addEventListener("click", async () => {
    await apiPost("/api/alerts/ack", { ids: [Number(btn.dataset.ack)] });
    await loadAlerts();
    await poll();
  }));
}

// ---------------- CONNECTION SETTINGS ----------------
async function loadSettings() {
  state.prefs = (await apiGet("/api/bootstrap")).prefs;
  const p = state.prefs;
  $("cfg-url").value = p.agent_url || "";
  $("cfg-db").value = p.db_path || "";
  $("cfg-tenant").value = p.tenant_id || "";
  $("cfg-influx-url").value = p.influx_url || "";
  $("cfg-influx-org").value = p.influx_org || "";
  $("cfg-influx-bucket").value = p.influx_bucket || "";
  $("cfg-key").value = "";
  $("cfg-influx-token").value = "";
  $("cfg-key").placeholder = p.api_key_set ? "définie (laisser vide pour conserver)" : "non définie";
  $("cfg-influx-token").placeholder = p.influx_token_set ? "défini (laisser vide pour conserver)" : "non défini";

  const s = state.snapshot;
  const parts = [];
  if (s) {
    parts.push(s.agent_online ? "AGENT OK" : "AGENT INJOIGNABLE");
    if (s.agent_online) parts.push(s.tenant_ok ? "TENANT OK" : `TENANT REFUSÉ (${s.tenant_error || "?"})`);
  }
  $("conn-status").textContent = parts.join(" · ") || "—";
}

async function saveSettings() {
  const res = await apiPost("/api/prefs", {
    agent_url: $("cfg-url").value,
    db_path: $("cfg-db").value,
    tenant_id: $("cfg-tenant").value,
    api_key: $("cfg-key").value,
    influx_url: $("cfg-influx-url").value,
    influx_org: $("cfg-influx-org").value,
    influx_bucket: $("cfg-influx-bucket").value,
    influx_token: $("cfg-influx-token").value,
  });
  state.prefs = res.prefs;
  toast("Connexions enregistrées.", "ok");
  await poll();
  await loadSettings();
}

// ---------------- POLLING & START ----------------
async function poll() {
  try {
    state.snapshot = await apiGet("/api/snapshot");
  } catch {
    $("hdr-status").textContent = "TABLEAU DE BORD HORS LIGNE";
    $("hdr-status").className = "status-stamp danger";
    return;
  }
  const nodes = state.snapshot.nodes;
  if (!nodes.some((n) => n.depot_id === state.selected)) state.selected = nodes[0]?.depot_id || null;
  renderHeader();
  renderMap();
  renderTable();
  renderInspector();
}

async function init() {
  state.prefs = (await apiGet("/api/bootstrap")).prefs;
  applyTheme(state.prefs.theme || "braun");

  document.querySelectorAll(".nav-tab").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));
  for (const theme of ["braun", "cad"]) {
    $(`btn-theme-${theme}`).addEventListener("click", async () => {
      await apiPost("/api/prefs", { theme });
      applyTheme(theme);
    });
  }

  $("btn-toggle-drawer").addEventListener("click", () => {
    const dr = $("scada-drawer");
    dr.classList.toggle("collapsed");
    $("drawer-chevron").textContent = dr.classList.contains("collapsed") ? "▴" : "▾";
    setTimeout(renderMap, 40);
  });
  window.addEventListener("resize", () => { renderMap(); state.sparkChart?.resize(); });

  $("hist-depot").addEventListener("change", (e) => { state.histDepot = e.target.value; loadHistory(); });
  document.querySelectorAll("#hist-hours .seg-btn").forEach((btn) => btn.addEventListener("click", () => {
    document.querySelectorAll("#hist-hours .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
    state.histHours = Number(btn.dataset.h);
    loadHistory();
  }));
  $("btn-export-csv").addEventListener("click", () => {
    if (!state.histDepot) return;
    window.location.href = `/api/history/export?depot_id=${encodeURIComponent(state.histDepot)}&hours=${state.histHours}`;
  });

  document.querySelectorAll("#alert-sev-filter .seg-btn").forEach((btn) => btn.addEventListener("click", () => {
    document.querySelectorAll("#alert-sev-filter .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
    state.alertSev = btn.dataset.sev;
    loadAlerts();
  }));
  $("alert-zone-filter").addEventListener("change", (e) => { state.alertZone = e.target.value; loadAlerts(); });
  $("btn-ack-all").addEventListener("click", async () => {
    const ids = state.lastAlerts.filter((r) => !r.acked).map((r) => r.id);
    if (!ids.length) return;
    await apiPost("/api/alerts/ack", { ids });
    await loadAlerts();
    await poll();
  });
  $("btn-refresh-alerts").addEventListener("click", loadAlerts);
  $("btn-save").addEventListener("click", saveSettings);

  await poll();
  await refreshSparkline();
  setInterval(poll, 3000);
  setInterval(() => { if (state.view === "nodes") refreshSparkline(); }, 30000);
}

init();
