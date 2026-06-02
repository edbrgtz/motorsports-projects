/* Stage 5C — Health tab.
 *
 *   /ws/health   HealthSnapshot per tick (drives KPIs + fail-safe banner)
 *   /ws/alerts   alert FIRING / RESOLVED events (drives alert feed)
 *   /health/rules, /health/state, /health/alerts/active   polled
 *
 * Plus three manual injection buttons that exercise the brief's
 * camera-latency / sensor-failure rules without needing real
 * autonomy hardware.
 */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const fmt = (n, d = 1) => (n == null || Number.isNaN(n)) ? "—" : n.toFixed(d);

  // ---------- fail-safe banner -------------------------------------------
  const banner = $("failsafe-banner");
  function setBanner(on, reason) {
    if (!banner) return;
    banner.hidden = !on;
    banner.textContent = on
      ? `FAIL-SAFE ACTIVE — ${reason || "see Health tab"}`
      : "";
  }

  // ---------- KPI render -------------------------------------------------
  function renderSnap(s) {
    $("h-cam").innerHTML = (s.camera_latency_ms == null)
      ? "—"
      : `${fmt(s.camera_latency_ms, 0)} <em>ms</em>`;
    $("h-drop").textContent = s.dropped_packets ?? 0;
    $("h-sens").textContent = s.sensor_failures ?? 0;
    $("h-cpu").innerHTML = (s.cpu_pct == null)
      ? "—"
      : `${fmt(s.cpu_pct, 0)}%`;
    $("h-gpu").innerHTML = (s.gpu_temp_c == null)
      ? '<span class="muted">n/a</span>'
      : `${fmt(s.gpu_temp_c, 0)} <em>°C</em>`;
    $("h-hz").innerHTML = (s.stream_hz == null)
      ? "—"
      : `${fmt(s.stream_hz, 0)} <em>Hz</em>`;
    $("h-ws").textContent =
      `${s.ws_telemetry_clients}/${s.ws_can_clients}/${s.ws_alerts_clients}`;

    const fs = $("h-failsafe");
    fs.textContent = s.fail_safe ? "FAIL-SAFE" : "ok";
    fs.style.color = s.fail_safe ? "var(--bad)" : "var(--ok)";
    setBanner(!!s.fail_safe);

    $("health-uptime").textContent = `uptime ${fmt(s.uptime_s, 0)} s`;
    $("health-state").className = "pill pill-on";
    $("health-state").textContent = "supervisor: live";
  }

  // ---------- alert feed -------------------------------------------------
  const feedEl = $("alert-feed");
  function pushAlert(a) {
    if (!feedEl) return;
    if (feedEl.querySelector(".muted")) feedEl.innerHTML = "";
    const li = document.createElement("li");
    const colour = a.severity === "critical" ? "var(--bad)" :
                   a.severity === "warning"  ? "#ffcc00" :
                   "var(--ok)";
    li.style.borderLeft = `3px solid ${colour}`;
    li.style.paddingLeft = "7px";
    const t = new Date((a.timestamp || 0) * 1000).toLocaleTimeString();
    const state = (a.state || "?").toUpperCase();
    li.innerHTML =
      `<span class="muted">${t}</span> ` +
      `<span style="color:${colour}">[${a.severity}/${state}]</span> ` +
      `<span class="dbc-name">${a.rule_id}</span> ` +
      `<span>${a.message}</span>`;
    feedEl.prepend(li);
    while (feedEl.children.length > 60) feedEl.lastChild.remove();
  }

  // ---------- WebSocket: /ws/health --------------------------------------
  function connectHealthWS() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws/health`);
    ws.onmessage = (ev) => {
      let s; try { s = JSON.parse(ev.data); } catch { return; }
      // /ws/health emits TWO payload shapes: full HealthSnapshot
      // (lots of fields) and the watchdog state ({fail_safe, reason, …}).
      if ("camera_latency_ms" in s || "cpu_pct" in s
          || "samples_streamed" in s) {
        renderSnap(s);
      } else if ("fail_safe" in s) {
        setBanner(!!s.fail_safe, s.reason);
      }
    };
    ws.onclose = () => setTimeout(connectHealthWS, 1500);
    ws.onerror = () => ws.close();
  }

  // ---------- WebSocket: /ws/alerts --------------------------------------
  function connectAlertsWS() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws/alerts`);
    ws.onmessage = (ev) => {
      try { pushAlert(JSON.parse(ev.data)); } catch {}
    };
    ws.onclose = () => setTimeout(connectAlertsWS, 1500);
    ws.onerror = () => ws.close();
  }

  // ---------- periodic REST: rules + active alerts + watchdog ------------
  async function poll() {
    try {
      const [rules, active, state] = await Promise.all([
        fetch("/health/rules").then(r => r.json()),
        fetch("/health/alerts/active").then(r => r.json()),
        fetch("/health/state").then(r => r.json()),
      ]);
      renderRules(rules.rules);
      renderActive(active.alerts);
      $("watchdog-render").textContent = JSON.stringify(state, null, 2);
    } catch (_) { /* server not up yet */ }
  }

  function renderRules(rules) {
    if (!rules || !rules.length) return;
    let html = "<thead><tr><th>Rule</th><th>Severity</th><th>Threshold</th>" +
                "<th>Firing?</th></tr></thead><tbody>";
    for (const r of rules) {
      const firingCol = r.firing ? "var(--bad)" : "var(--muted)";
      const sevCol = r.severity === "critical" ? "var(--bad)" :
                      r.severity === "warning"  ? "#ffcc00" : "var(--ok)";
      const cls = r.firing ? "bad" : "";
      html += `<tr class="${cls}"><td>${r.id}` +
              `<div class="muted" style="font-size:10px">${r.description}</div></td>` +
              `<td style="color:${sevCol}">${r.severity}</td>` +
              `<td>${r.threshold == null ? "" : r.threshold}</td>` +
              `<td style="color:${firingCol}">${r.firing ? "YES" : "no"}` +
              `<span class="muted" style="font-size:10px"> ` +
              `(+${r.consecutive_true}/-${r.consecutive_false})</span></td></tr>`;
    }
    html += "</tbody>";
    $("rules-table").innerHTML = html;
  }

  function renderActive(active) {
    if (!active || !active.length) {
      $("active-alerts-table").innerHTML =
        '<tr><td class="muted">No active alerts.</td></tr>';
      return;
    }
    let html = "<thead><tr><th>Rule</th><th>Severity</th>" +
                "<th>Message</th><th>Since</th></tr></thead><tbody>";
    for (const a of active) {
      const colour = a.severity === "critical" ? "var(--bad)" :
                     a.severity === "warning"  ? "#ffcc00" : "var(--ok)";
      const since = new Date((a.timestamp || 0) * 1000).toLocaleTimeString();
      html += `<tr><td>${a.rule_id}</td>` +
              `<td style="color:${colour}">${a.severity}</td>` +
              `<td>${a.message}</td>` +
              `<td class="muted">${since}</td></tr>`;
    }
    html += "</tbody>";
    $("active-alerts-table").innerHTML = html;
  }

  // ---------- injection buttons -----------------------------------------
  async function inject(payload) {
    await fetch("/health/inject", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
  }
  $("health-inject-camlat").addEventListener("click", () =>
    inject({camera_latency_ms: 150.0}));
  $("health-inject-fail").addEventListener("click", () =>
    inject({sensor_failures: 1}));
  $("health-inject-clear").addEventListener("click", () =>
    inject({camera_latency_ms: null, sensor_failures: null,
            dropped_packets: null}));
  $("health-reset").addEventListener("click", async () => {
    await fetch("/health/watchdog/reset", {method: "POST"});
    poll();
  });

  // ---------- boot --------------------------------------------------------
  connectHealthWS();
  connectAlertsWS();
  poll();
  setInterval(poll, 3000);
})();
