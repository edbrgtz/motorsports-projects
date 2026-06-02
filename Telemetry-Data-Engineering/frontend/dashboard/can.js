/* Stage 5A — CAN tab.
 *
 * Talks to:
 *   GET /can/status   poll for counters
 *   GET /can/dbc      one-shot DBC dump
 *   WS  /ws/can       live decoded frame stream
 *
 * If the feature is disabled (router == None on the backend), every
 * REST endpoint returns 503 and we render an "idle" state.
 */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const fmt = (n) => (n == null ? "—" : n.toLocaleString());
  let lastFrameCount = 0;
  let lastPollTs = performance.now();

  // ---------- per-ID rate table -----------------------------------------
  function renderRates(perIdCounts) {
    const t = $("can-rate-table");
    const entries = Object.entries(perIdCounts || {}).sort();
    if (entries.length === 0) {
      t.innerHTML = `<tr><td class="muted">No frames yet</td></tr>`;
      return;
    }
    let html = "<thead><tr><th>ID</th><th>Frames</th></tr></thead><tbody>";
    for (const [id, n] of entries) {
      html += `<tr><td>${id}</td><td>${fmt(n)}</td></tr>`;
    }
    html += "</tbody>";
    t.innerHTML = html;
  }

  // ---------- last-seen signal table ------------------------------------
  function renderSignals(lastSignals) {
    const t = $("can-signal-table");
    const entries = Object.entries(lastSignals || {}).sort();
    if (entries.length === 0) {
      t.innerHTML = `<tr><td class="muted">No signals decoded yet</td></tr>`;
      return;
    }
    let html = "<thead><tr><th>Signal</th><th>Value</th></tr></thead><tbody>";
    for (const [sig, v] of entries) {
      const pretty = (typeof v === "number") ? v.toFixed(3) : String(v);
      html += `<tr><td>${sig}</td><td>${pretty}</td></tr>`;
    }
    html += "</tbody>";
    t.innerHTML = html;
  }

  // ---------- DBC schema render ------------------------------------------
  function renderDbc(messages) {
    const root = $("can-dbc-render");
    if (!messages || !messages.length) {
      root.innerHTML = '<div class="muted">No DBC loaded.</div>';
      return;
    }
    let html = "";
    for (const m of messages) {
      html += `<div class="dbc-msg"><div class="dbc-head">`;
      html += `<span class="dbc-id">${m.frame_id_hex}</span>`;
      html += `<span class="dbc-name">${m.name}</span>`;
      html += `<span class="muted"> · ${m.length} B · ${m.signals.length} sig</span>`;
      if (m.comment) html += `<span class="muted"> · ${m.comment}</span>`;
      html += "</div>";
      html += '<table class="data"><thead><tr>'
            + "<th>Signal</th><th>Start</th><th>Len</th>"
            + "<th>Scale</th><th>Offset</th><th>Unit</th></tr></thead><tbody>";
      for (const s of m.signals) {
        html += `<tr><td>${s.name}</td><td>${s.start}</td>`
              + `<td>${s.length}</td><td>${s.scale}</td>`
              + `<td>${s.offset}</td><td>${s.unit || ""}</td></tr>`;
      }
      html += "</tbody></table></div>";
    }
    root.innerHTML = html;
  }

  // ---------- status poll -----------------------------------------------
  async function pollStatus() {
    try {
      const r = await fetch("/can/status");
      if (r.status === 503) {
        $("can-state").className = "pill pill-off";
        $("can-state").textContent = "CAN: disabled";
        return;
      }
      if (!r.ok) return;
      const s = await r.json();
      $("can-state").className = "pill " + (s.running ? "pill-on" : "pill-off");
      $("can-state").textContent = s.running ? "CAN: live" : "CAN: stopped";
      $("can-spec").textContent = s.bus_spec + " · " + s.session_id;
      $("can-frames").textContent  = fmt(s.frames_in);
      $("can-samples").textContent = fmt(s.samples_emitted);
      $("can-snap").textContent    = s.snapshot_hz + " Hz";

      // Effective FPS over the poll interval.
      const now = performance.now();
      const dtMs = now - lastPollTs;
      const dFrames = s.frames_in - lastFrameCount;
      if (dtMs > 0 && lastFrameCount > 0) {
        $("can-fps").textContent = (dFrames / (dtMs / 1000)).toFixed(0);
      }
      lastFrameCount = s.frames_in;
      lastPollTs = now;
    } catch { /* server not up */ }

    // Pull DBC stats while we're at it (decoded / unknown / per-ID).
    try {
      const r = await fetch("/can/dbc");
      if (!r.ok) return;
      const d = await r.json();
      const st = d.stats || {};
      $("can-decoded").textContent = fmt(st.frames_decoded);
      $("can-unknown").textContent = fmt(st.frames_unknown_id);
      renderRates(st.per_id_counts);
      renderSignals(st.last_signal_value);
      renderDbc(d.messages);
    } catch { /* idem */ }
  }

  // ---------- live decoded frame feed ------------------------------------
  function connectFeed() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${location.host}/ws/can`;
    const ws = new WebSocket(url);
    ws.onmessage = (ev) => {
      let f; try { f = JSON.parse(ev.data); } catch { return; }
      const feed = $("can-feed");
      if (feed.querySelector(".muted")) feed.innerHTML = "";
      const li = document.createElement("li");
      const sig = Object.entries(f.signals || {})
        .map(([k, v]) => `${k}=${typeof v === "number" ? v.toFixed(3) : v}`)
        .join("  ");
      li.innerHTML =
        `<span class="muted">t=${(f.ts || 0).toFixed(3)}</span> ` +
        `<span class="dbc-id">${f.frame_id_hex}</span> ` +
        `<span class="muted">[${f.dlc}B ${f.data_hex}]</span> ` +
        `<span>${sig}</span>`;
      feed.prepend(li);
      while (feed.children.length > 50) feed.lastChild.remove();
    };
    ws.onclose = () => setTimeout(connectFeed, 1500);
    ws.onerror = () => ws.close();
  }

  // ---------- wire up ----------------------------------------------------
  $("can-refresh").addEventListener("click", pollStatus);
  // Poll once on load + every 2s while the CAN tab is visible.
  // (We poll regardless of visibility — cheap.)
  pollStatus();
  setInterval(pollStatus, 2000);
  connectFeed();
})();
