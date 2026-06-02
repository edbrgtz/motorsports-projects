/* Stage 3 — analysis tab + live anomaly feed + markdown report.
 *
 * The "Live" tab is owned by app.js (Stage 2).
 * This file owns the "Analysis" + "Report" tabs and the on-page anomaly
 * stream that sits under the live charts.
 *
 * No build step — vanilla JS + uPlot + marked, loaded from CDN.
 */
(() => {
  "use strict";

  // ---------- tab switching -----------------------------------------------
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const want = btn.dataset.tab;
      document.querySelectorAll(".tab").forEach((b) =>
        b.classList.toggle("tab-active", b.dataset.tab === want));
      document.querySelectorAll(".tab-pane").forEach((p) =>
        p.classList.toggle("tab-pane-active", p.dataset.tab === want));
      if (want === "analysis") loadAnalysis();
      if (want === "report")   loadReport();
    });
  });

  // ---------- live anomaly feed (sits on the Live tab) --------------------
  const feed = document.getElementById("anomaly-list");
  function pushAnomaly(a) {
    if (feed.querySelector(".muted")) feed.innerHTML = "";
    const li = document.createElement("li");
    li.className = "kind-" + a.kind;
    li.innerHTML = `
      <span class="muted">t=${a.timestamp.toFixed(2)} L${a.lap}</span>
      <span class="ch">${a.channel}</span>
      <span>${a.reason}</span>`;
    feed.prepend(li);
    while (feed.children.length > 30) feed.lastChild.remove();
  }
  (function connectAnomalyWS() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws/anomalies`);
    ws.onmessage = (ev) => { try { pushAnomaly(JSON.parse(ev.data)); } catch {} };
    ws.onclose = () => setTimeout(connectAnomalyWS, 1500);
    ws.onerror = () => ws.close();
  })();

  // ---------- session selector --------------------------------------------
  const sessSelect = document.getElementById("sess-select");
  async function refreshSessions() {
    try {
      const r = await fetch("/sessions");
      const sessions = await r.json();
      sessSelect.innerHTML = "";
      for (const s of sessions) {
        const opt = document.createElement("option");
        opt.value = s.session_id;
        opt.textContent = `${s.session_id} (${s.sample_count} samples)`;
        sessSelect.appendChild(opt);
      }
    } catch (e) { /* server not up yet */ }
  }
  refreshSessions();
  setInterval(refreshSessions, 5000);

  document.getElementById("reload-analysis").addEventListener("click", loadAnalysis);
  document.getElementById("reload-report").addEventListener("click", loadReport);
  document.getElementById("cmp-go").addEventListener("click", runCompare);
  sessSelect.addEventListener("change", loadAnalysis);

  // ---------- analysis tab ------------------------------------------------
  let chartLaps = null;
  let chartTireDeg = null;
  let cachedAnalysis = null;

  function setStatus(elId, msg, ok = true) {
    const el = document.getElementById(elId);
    el.textContent = msg;
    el.style.color = ok ? "var(--muted)" : "var(--bad)";
  }

  async function loadAnalysis() {
    const sid = sessSelect.value;
    if (!sid) return;
    setStatus("analysis-status", "loading…");
    try {
      const [laps, consistency, tire, anomalies] = await Promise.all([
        fetch(`/sessions/${sid}/analytics/laps`).then(r => r.json()),
        fetch(`/sessions/${sid}/analytics/consistency`).then(r =>
              r.ok ? r.json() : null),
        fetch(`/sessions/${sid}/analytics/tire`).then(r => r.json()),
        fetch(`/sessions/${sid}/analytics/anomalies`).then(r => r.json()),
      ]);
      cachedAnalysis = laps;
      renderKpis(laps, consistency, tire, anomalies);
      renderLapChart(laps, tire);
      renderSectors(laps);
      renderTireDeg(tire);
      renderAnomalies(anomalies.anomalies);
      populateCompareSelectors(laps);
      setStatus("analysis-status", `updated ${new Date().toLocaleTimeString()}`);
    } catch (e) {
      setStatus("analysis-status", "load failed: " + e.message, false);
    }
  }

  function fmt(n, d = 3, suffix = "") {
    return (n == null || Number.isNaN(n)) ? "—" : n.toFixed(d) + suffix;
  }

  function renderKpis(laps, cons, tire, anomalies) {
    const best = laps.fastest_lap;
    document.getElementById("an-best").textContent =
      best ? `${best.lap_time.toFixed(3)} s (L${best.lap})` : "—";
    document.getElementById("an-opt").textContent =
      laps.optimal_lap_time != null ? `${laps.optimal_lap_time.toFixed(3)} s` : "—";
    const gap = laps.gap_to_optimal_s;
    const gapEl = document.getElementById("an-gap");
    gapEl.textContent = gap != null ? `${gap >= 0 ? "+" : ""}${gap.toFixed(3)} s` : "—";
    gapEl.style.color = gap == null ? "" : (gap < 0.3 ? "var(--ok)" : "var(--bad)");

    document.getElementById("an-score").textContent =
      cons ? `${cons.score} / 100` : "—";
    document.getElementById("an-sigma").textContent =
      cons ? `${cons.lap_times.std_dev.toFixed(3)} s` : "—";

    const tEl = document.getElementById("an-tire");
    tEl.textContent = tire.verdict;
    tEl.style.color = (
      tire.verdict === "fresh" || tire.verdict === "in-window" ? "var(--ok)" :
      tire.verdict === "degrading" ? "var(--accent)" :
      tire.verdict === "cliff" ? "var(--bad)" : "var(--muted)"
    );
    document.getElementById("an-anom").textContent = anomalies.count;
  }

  function makeChart(rootSel, opts) {
    const el = document.querySelector(rootSel + " .plot");
    el.innerHTML = "";
    const w = el.clientWidth || 600, h = el.clientHeight || 240;
    const u = new uPlot(Object.assign({
      width: w, height: h, padding: [10, 10, 0, 0],
      axes: [
        { stroke: "#8b95a1", grid: { stroke: "#2a3038" } },
        { stroke: "#8b95a1", grid: { stroke: "#2a3038" } },
      ],
      cursor: { drag: { x: false, y: false } },
      legend: { show: true },
    }, opts), opts.data, el);
    new ResizeObserver(() => {
      const ww = el.clientWidth, hh = el.clientHeight;
      if (ww > 0 && hh > 0) u.setSize({ width: ww, height: hh });
    }).observe(el);
    return u;
  }

  function renderLapChart(laps, tire) {
    const xs = laps.laps.filter(lp => lp.is_complete).map(lp => lp.lap);
    const ys = laps.laps.filter(lp => lp.is_complete).map(lp => lp.lap_time);
    if (chartLaps) chartLaps.destroy();
    if (!xs.length) return;
    // optional drop-off fit line
    const fit = tire.lap_time_trend;
    const fitLine = fit ? xs.map(x => fit.slope * x + fit.intercept) : null;

    const data = [xs, ys];
    const series = [
      { label: "lap" },
      { label: "lap time", stroke: "#ffcc00", width: 2, points: { show: true, size: 6, fill: "#ffcc00" } },
    ];
    if (fitLine) {
      data.push(fitLine);
      series.push({
        label: `fit (${fit.slope.toFixed(3)} s/lap)`,
        stroke: "#4dc0ff", width: 1, dash: [4, 3],
      });
    }
    chartLaps = makeChart("#chart-laptimes", {
      data, series,
      scales: {
        x: { time: false, range: (u, dMin, dMax) => [dMin - 0.5, dMax + 0.5] },
      },
    });
  }

  function renderSectors(laps) {
    const t = document.getElementById("sectors-table");
    if (!laps.laps.length) { t.innerHTML = "<tr><td>No complete laps</td></tr>"; return; }
    const n = laps.n_sectors;
    const sectorBests = laps.sector_bests || [];
    let html = "<thead><tr><th>Lap</th>";
    for (let i = 1; i <= n; i++) html += `<th>S${i}</th>`;
    html += "<th>Total</th></tr></thead><tbody>";
    for (const lp of laps.laps) {
      const rowCls = lp.is_best ? "best" : "";
      html += `<tr class="${rowCls}"><td>${lp.lap}${lp.is_best ? " ★" : ""}</td>`;
      for (let i = 0; i < n; i++) {
        const s = lp.sectors[i];
        const t = s ? s.time : null;
        const best = sectorBests[i];
        const isBest = best != null && t != null && Math.abs(t - best) < 1e-9;
        html += `<td${isBest ? ' class="sec-best-cell" style="color:var(--ok)"' : ""}>` +
                (t != null ? t.toFixed(3) : "—") + `</td>`;
      }
      html += `<td>${lp.lap_time.toFixed(3)}</td></tr>`;
    }
    html += "</tbody>";
    t.innerHTML = html;
  }

  function renderTireDeg(tire) {
    const rows = tire.per_lap.filter(r => r.max_tire_temp != null);
    if (chartTireDeg) chartTireDeg.destroy();
    if (rows.length < 2) {
      const el = document.querySelector("#chart-tire-deg .plot");
      el.innerHTML = '<div class="muted" style="padding:40px;text-align:center">need ≥ 2 laps with tire data</div>';
      return;
    }
    const xs = rows.map(r => r.lap);
    const ys = rows.map(r => r.max_tire_temp);
    const data = [xs, ys];
    const series = [
      { label: "lap" },
      { label: "peak tire °C", stroke: "#e3342f", width: 2, points: { show: true, size: 6, fill: "#e3342f" } },
    ];
    if (tire.temp_trend) {
      const fit = tire.temp_trend;
      data.push(xs.map(x => fit.slope * x + fit.intercept));
      series.push({
        label: `fit (${fit.slope.toFixed(2)} °C/lap)`,
        stroke: "#ffcc00", width: 1, dash: [4, 3],
      });
    }
    chartTireDeg = makeChart("#chart-tire-deg", {
      data, series,
      scales: {
        x: { time: false, range: (u, dMin, dMax) => [dMin - 0.5, dMax + 0.5] },
      },
    });
  }

  function renderAnomalies(anomalies) {
    const t = document.getElementById("anomaly-table");
    if (!anomalies.length) { t.innerHTML = "<tr><td>No anomalies detected</td></tr>"; return; }
    let html = `<thead><tr>
      <th>t (s)</th><th>Lap</th><th>Channel</th><th>Kind</th>
      <th>Value</th><th>|z|</th><th>Reason</th></tr></thead><tbody>`;
    for (const a of anomalies.slice(0, 200)) {
      html += `<tr><td>${a.timestamp.toFixed(2)}</td>
        <td>${a.lap}</td>
        <td>${a.channel}</td>
        <td>${a.kind}</td>
        <td>${a.value.toFixed(2)}</td>
        <td>${a.z_score == null ? "—" : Math.abs(a.z_score).toFixed(1)}</td>
        <td style="text-align:left">${a.reason}</td></tr>`;
    }
    html += "</tbody>";
    t.innerHTML = html;
  }

  function populateCompareSelectors(laps) {
    const a = document.getElementById("cmp-a");
    const b = document.getElementById("cmp-b");
    a.innerHTML = b.innerHTML = "";
    for (const lp of laps.laps) {
      for (const sel of [a, b]) {
        const opt = document.createElement("option");
        opt.value = lp.lap;
        opt.textContent = `L${lp.lap} (${lp.lap_time.toFixed(3)}s)${lp.is_best ? " ★" : ""}`;
        sel.appendChild(opt);
      }
    }
    if (laps.laps.length >= 2) {
      a.value = laps.laps[0].lap;
      b.value = laps.laps[laps.laps.length - 1].lap;
    }
  }

  async function runCompare() {
    const sid = sessSelect.value;
    const a = document.getElementById("cmp-a").value;
    const b = document.getElementById("cmp-b").value;
    if (!sid || !a || !b) return;
    const out = document.getElementById("cmp-result");
    out.textContent = "comparing…";
    try {
      const r = await fetch(`/sessions/${sid}/analytics/compare?a=${a}&b=${b}`);
      if (!r.ok) { out.textContent = "compare failed"; return; }
      const j = await r.json();
      const td = j.time_delta;
      const sign = td >= 0 ? "+" : "";
      const color = td < 0 ? "var(--ok)" : "var(--bad)";
      let html = `<div style="font-size:20px;color:${color};margin-bottom:6px">
        Lap ${j.lap_b} vs Lap ${j.lap_a}: ${sign}${td.toFixed(3)} s
        ${td < 0 ? "(B faster)" : "(B slower)"}</div>`;
      html += '<table class="data"><thead><tr><th>Sector</th><th>Δ (s)</th></tr></thead><tbody>';
      j.sector_deltas.forEach((d, i) => {
        const c = d < 0 ? "var(--ok)" : (d > 0 ? "var(--bad)" : "var(--muted)");
        html += `<tr><td>S${i+1}</td><td style="color:${c}">${d >= 0 ? "+" : ""}${d.toFixed(3)}</td></tr>`;
      });
      html += "</tbody></table>";
      out.innerHTML = html;
    } catch (e) {
      out.textContent = "error: " + e.message;
    }
  }

  // ---------- report tab --------------------------------------------------
  async function loadReport() {
    const sid = sessSelect.value;
    if (!sid) return;
    setStatus("report-status", "loading…");
    try {
      const r = await fetch(`/sessions/${sid}/report.md`);
      const md = await r.text();
      const el = document.getElementById("report-render");
      el.innerHTML = window.marked ? window.marked.parse(md) : `<pre>${md}</pre>`;
      const dl = document.getElementById("report-download");
      dl.href = `data:text/markdown;charset=utf-8,${encodeURIComponent(md)}`;
      dl.download = `${sid}-report.md`;
      setStatus("report-status", `updated ${new Date().toLocaleTimeString()}`);
    } catch (e) {
      setStatus("report-status", "load failed: " + e.message, false);
    }
  }
})();
