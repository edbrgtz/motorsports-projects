/* Stage 5B — Strategy tab (predictions + pit + energy plan).
 *
 * Pulls from:
 *   GET /sessions/{sid}/predict/all
 *   GET /sessions/{sid}/strategy/pit?horizon=…&pit_loss_s=…
 *   POST /predictive/train?session_id=…
 *
 * Each row in the predict-all response is `{value, unit, confidence,
 * method, inputs, notes}`. We render the value + a small "method"
 * pill so the user can tell at-a-glance whether they're looking at
 * the trained Ridge model or the small-data fallback.
 */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const fmt = (n, d = 2) => (n == null || Number.isNaN(n) ? "—" : n.toFixed(d));

  // ---------- session selector + tab activation -------------------------
  async function refreshSessions() {
    try {
      const sel = $("strat-sess");
      const cur = sel.value;
      const r = await fetch("/sessions");
      const sessions = await r.json();
      sel.innerHTML = "";
      for (const s of sessions) {
        const opt = document.createElement("option");
        opt.value = s.session_id;
        opt.textContent = `${s.session_id} (${s.sample_count} samples)`;
        sel.appendChild(opt);
      }
      if (cur && [...sel.options].some(o => o.value === cur)) sel.value = cur;
    } catch (_) { /* server not up yet */ }
  }

  // Hook the existing tab system so we lazy-load on activation.
  document.querySelectorAll(".tab[data-tab='strategy']").forEach((b) => {
    b.addEventListener("click", () => { refreshSessions(); run(); });
  });

  $("strat-go").addEventListener("click", () => run());
  $("strat-train").addEventListener("click", () => trainAndSave());

  // ---------- runners ---------------------------------------------------
  async function run() {
    const sid = $("strat-sess").value;
    if (!sid) return;
    setStatus("running predictions…");
    try {
      const horizon = parseInt($("strat-horizon").value, 10) || 10;
      const pitLoss = parseFloat($("strat-pitloss").value) || 22.0;
      const [pred, strat] = await Promise.all([
        fetch(`/sessions/${sid}/predict/all`).then(r => r.ok ? r.json() : null),
        fetch(`/sessions/${sid}/strategy/pit?horizon=${horizon}&pit_loss_s=${pitLoss}`)
            .then(r => r.ok ? r.json() : null),
      ]);
      if (!pred || !strat) {
        setStatus("not enough complete laps yet — run a session first.", false);
        return;
      }
      renderPredictions(pred);
      renderStrategy(strat);
      setStatus(`updated ${new Date().toLocaleTimeString()}`);
    } catch (e) {
      setStatus("error: " + e.message, false);
    }
  }

  async function trainAndSave() {
    const sid = $("strat-sess").value;
    if (!sid) return;
    setStatus("training…");
    try {
      const r = await fetch(`/predictive/train?session_id=${sid}`,
                            { method: "POST" });
      if (!r.ok) { setStatus("train failed", false); return; }
      const j = await r.json();
      setStatus(`models saved to ${j.saved_to}`);
    } catch (e) {
      setStatus("train error: " + e.message, false);
    }
  }

  // ---------- rendering -------------------------------------------------
  function setStatus(msg, ok = true) {
    const el = $("strat-status");
    el.textContent = msg;
    el.style.color = ok ? "var(--muted)" : "var(--bad)";
  }

  function methodBadge(p) {
    const m = p.method || "—";
    const colour = (m === "ridge" || m === "linfit") ? "var(--ok)" : "var(--muted)";
    return `<span class="muted" style="color:${colour}">${m}` +
            ` · conf ${fmt(p.confidence * 100, 0)}%</span>`;
  }

  function renderPredictions(p) {
    $("pred-lap").innerHTML =
      `${fmt(p.lap_time.value, 3)} <span class="muted" style="font-size:11px">s</span><br>${methodBadge(p.lap_time)}`;
    $("pred-tire").innerHTML =
      `${fmt(p.tire_life.value, 1)} <span class="muted" style="font-size:11px">laps</span><br>${methodBadge(p.tire_life)}`;
    $("pred-batt").innerHTML =
      `${fmt(p.battery.value, 1)} <span class="muted" style="font-size:11px">laps</span><br>${methodBadge(p.battery)}`;
    const oh = p.overheating;
    const risk = oh.inputs && oh.inputs.risk;
    const riskCol = risk === "high" ? "ahead" : "";
    const riskColStyle = risk === "high" ? "var(--bad)" : "var(--ok)";
    $("pred-heat").innerHTML =
      `${fmt(oh.value, 1)} <span class="muted" style="font-size:11px">°C</span>` +
      `<br><span class="muted" style="color:${riskColStyle}">risk ${risk || "—"} · </span>` +
      methodBadge(oh);

    const tracePieces = [];
    for (const [k, v] of Object.entries(p)) {
      if (k === "session_id") continue;
      tracePieces.push(`${k.padEnd(12)} value=${(v.value || 0).toFixed(3)} ` +
                        `method=${v.method} conf=${(v.confidence||0).toFixed(2)} ` +
                        `${v.notes ? "[" + v.notes + "]" : ""}`);
    }
    $("pred-meta").textContent = tracePieces.join("\n");
  }

  function renderStrategy(s) {
    // KPI summary
    const best = s.best_pit;
    $("strat-bestpit").innerHTML = (best.pit_lap == null)
      ? `no stop`
      : `lap ${best.pit_lap}`;
    $("strat-bestenergy").innerHTML =
      `${s.best_energy.mode}<br><span class="muted" style="font-size:11px">${fmt(s.best_energy.total_time_s, 1)}s</span>`;

    // Pit candidates table (sorted by total_time_s already)
    let html = "<thead><tr><th>Pit lap</th><th>Total (s)</th>" +
                "<th>Δ vs best</th></tr></thead><tbody>";
    const sorted = [...s.pit_options].sort((a, b) => a.total_time_s - b.total_time_s);
    const refTime = sorted[0].total_time_s;
    for (const opt of sorted.slice(0, 12)) {
      const isBest = opt.pit_lap === best.pit_lap;
      const lapLabel = opt.pit_lap == null ? "no stop" : `L${opt.pit_lap}`;
      const delta = opt.total_time_s - refTime;
      const sign = delta >= 0 ? "+" : "";
      html += `<tr${isBest ? ' class="best"' : ""}>` +
              `<td>${lapLabel}${isBest ? " ★" : ""}</td>` +
              `<td>${fmt(opt.total_time_s, 2)}</td>` +
              `<td>${sign}${fmt(delta, 2)}</td></tr>`;
    }
    html += "</tbody>";
    $("pit-table").innerHTML = html;

    // Energy mode comparison
    html = "<thead><tr><th>Mode</th><th>Total (s)</th><th>Final SoC</th>" +
            "<th>Battery</th></tr></thead><tbody>";
    for (const e of s.energy_options) {
      const isBest = e.mode === s.best_energy.mode;
      const bustCol = e.battery_busted ? "var(--bad)" : "var(--ok)";
      html += `<tr${isBest ? ' class="best"' : ""}>` +
              `<td>${e.mode}${isBest ? " ★" : ""}</td>` +
              `<td>${fmt(e.total_time_s, 2)}</td>` +
              `<td>${fmt(e.final_soc * 100, 1)}%</td>` +
              `<td style="color:${bustCol}">` +
              `${e.battery_busted ? "BUSTED" : "OK"}</td></tr>`;
    }
    html += "</tbody>";
    $("energy-table").innerHTML = html;

    // Per-lap detail of the BEST pit plan
    html = "<thead><tr><th>Lap</th><th>Predicted (s)</th>" +
            "<th>Pit</th><th>Method</th></tr></thead><tbody>";
    for (const lp of best.laps) {
      html += `<tr><td>${lp.lap}</td>` +
              `<td>${fmt(lp.lap_time_s, 3)}</td>` +
              `<td>${lp.pit ? "★ pit" : ""}</td>` +
              `<td class="muted">${lp.method}</td></tr>`;
    }
    html += "</tbody>";
    $("pit-laps-table").innerHTML = html;
  }

  // initial populate so the tab isn't empty
  refreshSessions();
})();
