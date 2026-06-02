/* Live telemetry dashboard.
 *
 * Two WebSocket subscriptions:
 *   /ws/telemetry  → speed, RPM, pedals, tires, KPIs
 *   /ws/lap-delta  → live delta vs reference lap
 *
 * Five uPlot charts share a rolling X-window of the last `WINDOW_S` seconds.
 * uPlot was picked over Chart.js because it can sustain 100k+ points
 * at 60 FPS — the right tool for a 50 Hz race telemetry stream.
 */

(() => {
  "use strict";
  const WINDOW_S = 30;     // rolling time window per chart
  const MAX_PTS  = 5000;   // safety cap before downsample

  const wsBase = (() => {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    // Static dashboard mounted at /dashboard on the API host → relative.
    return `${proto}//${location.host}`;
  })();

  // ---- rolling buffer helpers ------------------------------------------
  function emptyBuffer(nSeries) {
    return Array.from({ length: nSeries + 1 }, () => []);
  }
  function pushBuffer(buf, t, ...ys) {
    buf[0].push(t);
    for (let i = 0; i < ys.length; i++) buf[i + 1].push(ys[i]);
    // Drop anything older than WINDOW_S seconds.
    const cutoff = t - WINDOW_S;
    let drop = 0;
    while (drop < buf[0].length && buf[0][drop] < cutoff) drop++;
    if (drop > 0) for (const col of buf) col.splice(0, drop);
    // Hard cap
    if (buf[0].length > MAX_PTS) {
      const over = buf[0].length - MAX_PTS;
      for (const col of buf) col.splice(0, over);
    }
  }

  // ---- chart factory ---------------------------------------------------
  function makeChart(rootSel, opts) {
    const el = document.querySelector(rootSel + " .plot");
    const w  = el.clientWidth || 600;
    // Reserve ~32 px below the canvas for the legend pill row.
    const LEGEND_RESERVE = 32;
    const h  = Math.max(80, (el.clientHeight || 280) - LEGEND_RESERVE);
    const chart = new uPlot({
      width: w, height: h,
      padding: [10, 10, 0, 0],
      cursor: { drag: { x: false, y: false } },
      legend: { show: true, live: true },
      scales: {
        x: { time: false, range: (u, dMin, dMax) => {
          if (dMax == null) return [0, 1];
          return [Math.max(0, dMax - WINDOW_S), dMax];
        }},
        y: opts.yScale || {},
      },
      axes: [
        { stroke: "#8b95a1", grid: { stroke: "#2a3038" } },
        { stroke: "#8b95a1", grid: { stroke: "#2a3038" } },
      ],
      series: opts.series,
    }, opts.data, el);

    // Each legend row gets a CSS variable matching the series stroke
    // colour, so the pill can render with that colour on its border and
    // a shaded version on its background. uPlot writes
    // `style="background: <stroke>"` on .u-marker, which we read once.
    requestAnimationFrame(() => {
      el.querySelectorAll("tr.u-series").forEach((row) => {
        const marker = row.querySelector(".u-marker");
        if (!marker) return;
        const c = marker.style.background || marker.style.backgroundColor;
        if (c) row.style.setProperty("--series-color", c);
      });
    });

    // Responsive resize — keep the legend's reserved space.
    new ResizeObserver(() => {
      const ww = el.clientWidth;
      const hh = Math.max(80, el.clientHeight - LEGEND_RESERVE);
      if (ww > 0 && hh > 0) chart.setSize({ width: ww, height: hh });
    }).observe(el);
    return chart;
  }

  // ---- 1. Speed --------------------------------------------------------
  const bufSpeed = emptyBuffer(1);
  const chartSpeed = makeChart("#chart-speed", {
    data: bufSpeed,
    series: [
      { label: "t (s)" },
      { label: "speed", stroke: "#ffcc00", width: 1.6, fill: "rgba(255,204,0,0.08)" },
    ],
  });

  // ---- 2. RPM ----------------------------------------------------------
  const bufRpm = emptyBuffer(1);
  const chartRpm = makeChart("#chart-rpm", {
    data: bufRpm,
    series: [
      { label: "t (s)" },
      { label: "rpm", stroke: "#4dc0ff", width: 1.6 },
    ],
  });

  // ---- 3. Throttle / Brake overlay -------------------------------------
  const bufPed = emptyBuffer(2);
  const chartPed = makeChart("#chart-pedals", {
    data: bufPed,
    yScale: { range: [0, 1.05] },
    series: [
      { label: "t (s)" },
      { label: "throttle", stroke: "#38c172", width: 1.4, fill: "rgba(56,193,114,0.18)" },
      { label: "brake",    stroke: "#e3342f", width: 1.4, fill: "rgba(227,52,47,0.18)" },
    ],
  });

  // ---- 4. Tire temperatures --------------------------------------------
  const bufTire = emptyBuffer(4);
  const chartTire = makeChart("#chart-tires", {
    data: bufTire,
    series: [
      { label: "t (s)" },
      { label: "FL", stroke: "#4dc0ff", width: 1.2 },
      { label: "FR", stroke: "#ffcc00", width: 1.2 },
      { label: "RL", stroke: "#38c172", width: 1.2 },
      { label: "RR", stroke: "#e3342f", width: 1.2 },
    ],
  });

  // ---- 5. Lap delta ----------------------------------------------------
  const bufDelta = emptyBuffer(1);
  const chartDelta = makeChart("#chart-delta", {
    data: bufDelta,
    series: [
      { label: "t (s)" },
      { label: "Δ vs ref (s)", stroke: "#ffcc00", width: 1.8,
        // uPlot calls `fill` before u.data is populated on first render;
        // guard against undefined / empty series before indexing.
        fill: (u) => {
          const ys = u.data && u.data[1];
          const last = ys && ys.length ? ys[ys.length - 1] : null;
          return (last != null && last >= 0)
            ? "rgba(227,52,47,0.15)"
            : "rgba(56,193,114,0.15)";
        } },
    ],
  });

  // ---- DOM helpers -----------------------------------------------------
  const $ = (id) => document.getElementById(id);
  const fmt = (v, d=1) => (v == null || Number.isNaN(v)) ? "—" : v.toFixed(d);
  function setConn(on, label) {
    const el = $("conn");
    el.className = "pill " + (on ? "pill-on" : "pill-off");
    el.textContent = label;
  }

  // ---- WebSocket: telemetry -------------------------------------------
  let lastSampleTs = 0;
  function connectTelemetry() {
    const url = `${wsBase}/ws/telemetry`;
    setConn(false, "connecting");
    const ws = new WebSocket(url);
    ws.onopen = () => setConn(true, "live");
    ws.onclose = () => {
      setConn(false, "reconnecting");
      setTimeout(connectTelemetry, 1000);
    };
    ws.onerror = () => ws.close();
    ws.onmessage = (ev) => {
      let s; try { s = JSON.parse(ev.data); } catch { return; }
      const t = s.timestamp ?? 0;
      lastSampleTs = t;

      // KPIs
      $("kpi-speed").innerHTML  = `${fmt(s.speed_kmh, 0)} <em>km/h</em>`;
      $("kpi-rpm").textContent   = fmt(s.rpm, 0);
      $("kpi-gear").textContent  = (s.gear ?? "—").toString();
      $("kpi-thr").textContent   = fmt((s.throttle ?? 0) * 100, 0) + "%";
      $("kpi-brk").textContent   = fmt((s.brake    ?? 0) * 100, 0) + "%";
      $("kpi-bat").textContent   = s.battery_soc != null ? fmt(s.battery_soc * 100, 0) + "%" : "—";
      $("kpi-lap").textContent   = (s.lap ?? "—").toString();
      $("session").textContent   = s.session_id ?? "";

      // Charts
      pushBuffer(bufSpeed, t, s.speed_kmh ?? null);
      pushBuffer(bufRpm,   t, s.rpm       ?? null);
      pushBuffer(bufPed,   t, s.throttle  ?? null, s.brake ?? null);
      pushBuffer(bufTire,  t,
        s.tire_temp_fl ?? null, s.tire_temp_fr ?? null,
        s.tire_temp_rl ?? null, s.tire_temp_rr ?? null);

      chartSpeed.setData(bufSpeed);
      chartRpm.setData(bufRpm);
      chartPed.setData(bufPed);
      chartTire.setData(bufTire);
    };
  }

  // ---- WebSocket: lap-delta -------------------------------------------
  function connectDelta() {
    const url = `${wsBase}/ws/lap-delta`;
    const ws = new WebSocket(url);
    ws.onclose = () => setTimeout(connectDelta, 1000);
    ws.onerror = () => ws.close();
    ws.onmessage = (ev) => {
      let d; try { d = JSON.parse(ev.data); } catch { return; }
      const kEl = $("kpi-delta");
      if (d.delta == null) {
        kEl.textContent = "—";
        kEl.className = "value";
      } else {
        const sign = d.delta >= 0 ? "+" : "";
        kEl.textContent = `${sign}${d.delta.toFixed(3)}s`;
        kEl.className = "value " + (d.delta < 0 ? "ahead" : "behind");
        pushBuffer(bufDelta, d.timestamp ?? lastSampleTs, d.delta);
        chartDelta.setData(bufDelta);
      }
      if (d.lap_completed && d.completed_lap_time != null) {
        const meta = $("meta");
        const tag = d.new_best ? "🏁 NEW BEST" : "lap done";
        meta.textContent =
          `${tag} — lap ${d.lap - 1}: ${d.completed_lap_time.toFixed(3)}s` +
          (d.reference_lap_time != null
              ? ` (ref ${d.reference_lap_time.toFixed(3)}s)` : "");
      }
    };
  }

  // ---- bootstrap -------------------------------------------------------
  connectTelemetry();
  connectDelta();

  // Show effective sample rate after we have ~2s of data.
  setInterval(() => {
    const n = bufSpeed[0].length;
    if (n > 5) {
      const dt = bufSpeed[0][n-1] - bufSpeed[0][0];
      const hz = dt > 0 ? n / dt : 0;
      $("hz").textContent = hz.toFixed(0) + " Hz";
    }
  }, 1000);
})();
