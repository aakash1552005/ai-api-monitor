(() => {
  "use strict";

  const POLL_INTERVAL_MS = 5 * 60 * 1000;
  const CLOCK_TICK_MS = 30 * 1000;
  const CHART_MIN_PROBES = 48;

  const COUNTER_SPECS = [
    {
      key: "probes_logged",
      label: "Probes logged",
      tip: "Total hourly probe rows stored in Neon Postgres across all monitored providers.",
    },
    {
      key: "days_running",
      label: "Days running",
      tip: "UTC calendar day span since the first logged probe.",
    },
    {
      key: "problem_calls",
      label: "Problem calls",
      tip: "Total non-OK probes including HTTP 429 throttling, timeouts, 5xx errors, and invalid JSON.",
    },
    {
      key: "cassettes_ci_passing",
      label: "Cassettes CI passing",
      tip: "Sanitized failure cassettes verified continuously via rerunner offline replay tests.",
    },
  ];

  const state = {
    mode: "live",
    range: "24h",
    bandProvider: "groq",
    snapshot: null,
    charts: {},
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function formatMs(val) {
    if (val === null || val === undefined || Number.isNaN(val)) return "n/a";
    return `${Math.round(Number(val))} ms`;
  }

  function formatUtcTime(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "--:--";
    return d.toISOString().slice(11, 16);
  }

  function formatUtcDateShort(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return `${d.toISOString().slice(5, 10)} ${d.toISOString().slice(11, 16)}`;
  }

  function formatAge(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "unknown";
    const diffSec = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
    if (diffSec < 60) return "just now";
    const diffMin = Math.floor(diffSec / 60);
    if (diffMin < 60) return `${diffMin} min ago`;
    const diffHr = Math.floor(diffMin / 60);
    if (diffHr < 48) return `${diffHr} h ago`;
    return `${Math.floor(diffHr / 24)} d ago`;
  }

  function setBanner(msg) {
    const banner = document.getElementById("fallback-banner");
    if (!msg) {
      banner.classList.add("hidden");
      banner.textContent = "";
      return;
    }
    banner.textContent = msg;
    banner.classList.remove("hidden");
  }

  function updateHeaderFreshness() {
    const pill = document.getElementById("live-pill");
    const pillText = document.getElementById("live-pill-text");
    const meta = document.getElementById("snapshot-meta");
    const vantage = document.getElementById("vantage-label");

    if (!state.snapshot) return;
    if (vantage) vantage.textContent = state.snapshot.vantage_point || "GitHub Actions runner";

    if (state.mode === "featured") {
      pill.className = "status-pill tone-grey";
      pillText.textContent = "Frozen 14-day report";
      meta.textContent = `Snapshot timestamp: ${formatUtcDateShort(state.snapshot.generated_at)} UTC`;
      return;
    }

    const gen = new Date(state.snapshot.generated_at);
    const ageHours = (Date.now() - gen.getTime()) / (1000 * 60 * 60);
    meta.textContent = `Last update ${formatAge(state.snapshot.generated_at)}`;

    if (ageHours < 2) {
      pill.className = "status-pill tone-green is-live";
      pillText.textContent = `Live · updated ${formatAge(state.snapshot.generated_at)}`;
    } else if (ageHours <= 24) {
      pill.className = "status-pill tone-amber";
      pillText.textContent = `Data is ${Math.floor(ageHours)} h old. GitHub's scheduler runs late at busy times`;
    } else {
      pill.className = "status-pill tone-red";
      pillText.textContent = "Collector paused, showing last results";
    }
  }

  function renderProviders(providers) {
    const grid = document.getElementById("provider-grid");
    clearNode(grid);

    const list = providers && providers.length ? providers : [
      { provider: "gemini", display_name: "Gemini", model_id: "pending", label: "No data", tone: "grey", strip_24h: [] },
      { provider: "groq", display_name: "Groq", model_id: "pending", label: "No data", tone: "grey", strip_24h: [] },
      { provider: "openrouter", display_name: "OpenRouter", model_id: "pending", label: "No data", tone: "grey", strip_24h: [] },
    ];

    for (const p of list) {
      const card = el("article", "card");
      const top = el("div", "provider-top");
      top.appendChild(el("div", "provider-name", p.display_name));

      const badge = el("span", `status-pill tone-${p.tone || "grey"}`);
      badge.appendChild(el("span", "pill-dot"));
      badge.appendChild(el("span", null, p.label || "No data"));
      top.appendChild(badge);
      card.appendChild(top);

      card.appendChild(el("div", "provider-model", p.model_id || "--"));

      const metrics = el("div", "metrics-row");
      const addMetric = (labelText, valueText, tooltip) => {
        const box = el("div");
        const lbl = el("div", "metric-label", labelText);
        if (tooltip) lbl.title = tooltip;
        box.appendChild(lbl);
        box.appendChild(el("div", "metric-val", valueText));
        metrics.appendChild(box);
      };

      addMetric("Network", formatMs(p.edge_ttfb_ms), "edge_ttfb_ms until HTTP response headers arrive");
      addMetric("First token", formatMs(p.ttft_ms), "ttft_ms until first visible output token delta");
      const okRatio = p.total_24h_eligible > 0 ? `${p.ok_24h_count}/${p.total_24h_eligible}` : "--";
      addMetric(
        "24 h OK",
        okRatio,
        "Probe success among eligible calls in last 24h (404 retired models excluded)",
      );
      card.appendChild(metrics);

      const strip = el("div", "strip-row");
      strip.setAttribute("role", "img");
      strip.setAttribute(
        "aria-label",
        `${p.display_name} 24-hour probe history: ${okRatio} OK`,
      );
      const points = Array.isArray(p.strip_24h) ? p.strip_24h : [];
      const padCount = Math.max(0, 24 - points.length);
      for (let i = 0; i < padCount; i += 1) {
        const emptySq = el("span", "strip-box tone-grey");
        emptySq.setAttribute("aria-hidden", "true");
        emptySq.title = "No probe recorded";
        strip.appendChild(emptySq);
      }
      for (const pt of points.slice(-24)) {
        const sq = el("span", `strip-box tone-${pt.tone || "grey"}`);
        sq.setAttribute("aria-hidden", "true");
        sq.title = `${formatUtcDateShort(pt.observed_at_utc)} UTC — ${pt.label}`;
        strip.appendChild(sq);
      }
      card.appendChild(strip);
      grid.appendChild(card);
    }
  }

  function renderCounters(counters) {
    const grid = document.getElementById("counters-grid");
    clearNode(grid);
    const data = counters || { probes_logged: 0, days_running: 0, problem_calls: 0, cassettes_ci_passing: 0 };

    for (const spec of COUNTER_SPECS) {
      const card = el("div", "counter-card");
      card.title = spec.tip;
      const head = el("div", "counter-label");
      head.appendChild(el("span", null, spec.label));
      card.appendChild(head);
      const val = Number(data[spec.key] || 0).toLocaleString("en-US");
      card.appendChild(el("div", "counter-value", val));
      grid.appendChild(card);
    }
  }

  function renderProbesTable(rows) {
    const tbody = document.getElementById("probes-tbody");
    clearNode(tbody);

    if (!rows || rows.length === 0) {
      const tr = el("tr");
      const td = el("td", "empty-cell", "No probes logged yet.");
      td.colSpan = 5;
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }

    rows.slice(0, 10).forEach((row, idx) => {
      const tr = el("tr", "probe-row");
      tr.tabIndex = 0;
      tr.setAttribute("aria-expanded", "false");

      const detailId = `probe-detail-${idx}`;
      tr.setAttribute("aria-controls", detailId);

      const tdTime = el("td", null, formatUtcTime(row.observed_at_utc));
      tdTime.dataset.col = "time";
      tdTime.title = row.observed_at_utc;

      const tdProv = el("td", null, row.display_name);
      tdProv.dataset.col = "provider";

      const tdRes = el("td");
      tdRes.dataset.col = "result";
      const badge = el("span", `status-pill tone-${row.tone || "grey"}`, row.label);
      tdRes.appendChild(badge);

      const tdNet = el("td", "num", formatMs(row.edge_ttfb_ms));
      tdNet.dataset.col = "network";

      const tdTtft = el("td", "num", formatMs(row.ttft_ms));
      tdTtft.dataset.col = "ttft";

      tr.append(tdTime, tdProv, tdRes, tdNet, tdTtft);

      const detailTr = el("tr", "probe-detail-row hidden");
      detailTr.id = detailId;
      const detailTd = el("td");
      detailTd.colSpan = 5;
      const retryStr = row.retry_after_sec !== null && row.retry_after_sec !== undefined
        ? ` | retry_after=${row.retry_after_sec}s`
        : "";
      detailTd.textContent = `http_status=${row.http_status ?? "n/a"}${retryStr} | model_id=${row.model_id}`;
      detailTr.appendChild(detailTd);

      const toggleRow = () => {
        const isHidden = detailTr.classList.toggle("hidden");
        tr.setAttribute("aria-expanded", String(!isHidden));
      };
      tr.addEventListener("click", toggleRow);
      tr.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          toggleRow();
        }
      });

      tbody.append(tr, detailTr);
    });
  }

  function renderIncidents(incidents) {
    const container = document.getElementById("incidents-list");
    clearNode(container);

    if (!incidents || incidents.length === 0) {
      container.appendChild(el("div", "card empty-state", "No non-OK calls or latency spikes caught yet."));
      return;
    }

    for (const item of incidents.slice(0, 5)) {
      const card = el("article", "card");
      const head = el("div", "incident-head");
      const pill = el("span", `status-pill tone-${item.tone || "red"}`, `${item.badge_text} · ${item.display_name}`);
      head.appendChild(pill);
      head.appendChild(el("span", "meta-note", `${formatUtcDateShort(item.observed_at_utc)} UTC`));
      card.appendChild(head);

      card.appendChild(el("div", "incident-title", item.headline));
      card.appendChild(el("p", "incident-action", item.system_action));

      const proof = el("div", "incident-proof");
      if (item.outcome === "LATENCY_SPIKE") {
        proof.appendChild(el("span", null, "Verified via numeric Median/MAD tests (tests/test_detector.py)"));
      } else if (item.cassette_test_path) {
        proof.appendChild(el("span", null, `Cassette: ${item.cassette_test_path}`));
        if (item.ci_replay_passing === true) {
          proof.appendChild(el("span", null, "CI replay passing"));
        }
      } else {
        proof.appendChild(el("span", null, "Logged to dead-letter table & GHA failure artifact"));
      }
      card.appendChild(proof);
      container.appendChild(card);
    }
  }

  function filterRowsByRange(rows, range) {
    if (!rows || rows.length === 0 || range === "all") return rows || [];
    const latestMs = new Date(rows[rows.length - 1].observed_at_utc).getTime();
    const hours = range === "24h" ? 24 : 168;
    const cutoff = latestMs - hours * 60 * 60 * 1000;
    return rows.filter((r) => new Date(r.observed_at_utc).getTime() >= cutoff);
  }

  function destroyCharts() {
    for (const key of Object.keys(state.charts)) {
      if (state.charts[key]) {
        state.charts[key].destroy();
        delete state.charts[key];
      }
    }
  }

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function renderChartsIfReady() {
    const details = document.getElementById("engineers-panel");
    const gate = document.getElementById("charts-gate");
    const grid = document.getElementById("charts-grid");
    if (!details || !details.open || !state.snapshot) return;

    const allRows = state.snapshot.series_rows || [];
    const countsByProv = { gemini: 0, groq: 0, openrouter: 0 };
    for (const row of allRows) {
      if (Object.hasOwn(countsByProv, row.provider)) countsByProv[row.provider] += 1;
    }
    const minCount = Math.min(...Object.values(countsByProv));

    if (minCount < CHART_MIN_PROBES) {
      destroyCharts();
      grid.classList.add("hidden");
      gate.textContent = `Collecting data — charts appear after ${CHART_MIN_PROBES} probes per provider (currently min ${minCount}/${CHART_MIN_PROBES}).`;
      gate.classList.remove("hidden");
      return;
    }

    if (typeof window.Chart === "undefined") {
      grid.classList.add("hidden");
      gate.textContent = "Chart library failed to load cleanly.";
      gate.classList.remove("hidden");
      return;
    }

    gate.classList.add("hidden");
    grid.classList.remove("hidden");
    destroyCharts();

    const filtered = filterRowsByRange(allRows, state.range);
    const mutedColor = cssVar("--text-muted");
    const gridColor = cssVar("--border");

    // Group rows by rounded UTC hour bucket so Chart 1 plots distinct per-provider curves
    // without sawtooth interleaving across unrelated models.
    const slotMap = new Map();
    for (const r of filtered) {
      const slot = String(r.observed_at_utc).slice(0, 13);
      if (!slotMap.has(slot)) {
        slotMap.set(slot, {
          label: `${slot.slice(5, 10)} ${slot.slice(11, 13)}:00`,
          gemini: null,
          groq: null,
          openrouter: null,
          edgeVals: [],
          lagSec: 0,
        });
      }
      const bucket = slotMap.get(slot);
      if (r.ttft_ms !== null && r.ttft_ms !== undefined && Object.hasOwn(bucket, r.provider)) {
        bucket[r.provider] = r.ttft_ms;
      }
      if (r.edge_ttfb_ms !== null && r.edge_ttfb_ms !== undefined) {
        bucket.edgeVals.push(r.edge_ttfb_ms);
      }
      if (r.cron_lag_sec !== null && r.cron_lag_sec !== undefined) {
        bucket.lagSec = Math.max(bucket.lagSec, r.cron_lag_sec);
      }
    }
    const slots = Array.from(slotMap.values());
    const slotLabels = slots.map((s) => s.label);

    const baseOptions = {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      scales: {
        x: { ticks: { maxTicksLimit: 6, color: mutedColor }, grid: { color: gridColor } },
        y: { beginAtZero: true, ticks: { color: mutedColor }, grid: { color: gridColor } },
      },
      plugins: { legend: { labels: { color: mutedColor } } },
    };

    state.charts.split = new window.Chart(document.getElementById("chart-split"), {
      type: "line",
      data: {
        labels: slotLabels,
        datasets: [
          {
            label: "Gemini TTFT",
            data: slots.map((s) => s.gemini),
            borderColor: cssVar("--accent"),
            pointRadius: 2,
            spanGaps: true,
            tension: 0.2,
          },
          {
            label: "Groq TTFT",
            data: slots.map((s) => s.groq),
            borderColor: cssVar("--green"),
            pointRadius: 2,
            spanGaps: true,
            tension: 0.2,
          },
          {
            label: "OpenRouter TTFT",
            data: slots.map((s) => s.openrouter),
            borderColor: cssVar("--amber"),
            borderDash: [5, 3],
            pointRadius: 2,
            spanGaps: true,
            tension: 0.2,
          },
          {
            label: "Mean edge TTFB",
            data: slots.map((s) => (
              s.edgeVals.length
                ? Math.round(s.edgeVals.reduce((a, b) => a + b, 0) / s.edgeVals.length)
                : null
            )),
            borderColor: cssVar("--grey"),
            borderDash: [2, 3],
            pointRadius: 1,
            spanGaps: true,
          },
        ],
      },
      options: baseOptions,
    });

    const minTs = filtered.length > 0 ? new Date(filtered[0].observed_at_utc).getTime() : 0;
    const bands = (state.snapshot.latency_bands || []).filter((b) => (
      b.provider === state.bandProvider
      && (state.range === "all" || new Date(b.observed_at_utc).getTime() >= minTs)
    ));
    state.charts.bands = new window.Chart(document.getElementById("chart-bands"), {
      type: "line",
      data: {
        labels: bands.map((b) => formatUtcDateShort(b.observed_at_utc)),
        datasets: [
          {
            label: `${state.bandProvider} OK TTFT`,
            data: bands.map((b) => b.observed_ms),
            borderColor: cssVar("--accent"),
            pointRadius: bands.map((b) => (b.is_anomaly ? 6 : 2)),
            pointBackgroundColor: bands.map((b) => (b.is_anomaly ? cssVar("--red") : cssVar("--accent"))),
          },
          {
            label: "Rolling Median",
            data: bands.map((b) => b.baseline_median_ms),
            borderColor: cssVar("--green"),
            borderDash: [4, 3],
            pointRadius: 0,
            spanGaps: true,
          },
          {
            label: "Upper MAD threshold",
            data: bands.map((b) => b.upper_band_ms),
            borderColor: cssVar("--amber"),
            borderDash: [6, 4],
            pointRadius: 0,
            spanGaps: true,
          },
        ],
      },
      options: baseOptions,
    });

    const dailyMap = new Map();
    for (const r of filtered) {
      const day = String(r.observed_at_utc).slice(0, 10);
      if (!dailyMap.has(day)) dailyMap.set(day, { ok: 0, rate: 0, fail: 0 });
      const entry = dailyMap.get(day);
      if (r.outcome === "OK") entry.ok += 1;
      else if (r.outcome === "RATE_LIMITED_429") entry.rate += 1;
      else entry.fail += 1;
    }
    const dayKeys = Array.from(dailyMap.keys());
    state.charts.outcomes = new window.Chart(document.getElementById("chart-outcomes"), {
      type: "bar",
      data: {
        labels: dayKeys,
        datasets: [
          { label: "OK", data: dayKeys.map((k) => dailyMap.get(k).ok), backgroundColor: cssVar("--green"), maxBarThickness: 56 },
          { label: "Rate-limited 429", data: dayKeys.map((k) => dailyMap.get(k).rate), backgroundColor: cssVar("--amber"), maxBarThickness: 56 },
          { label: "Failing / Retired", data: dayKeys.map((k) => dailyMap.get(k).fail), backgroundColor: cssVar("--red"), maxBarThickness: 56 },
        ],
      },
      options: {
        ...baseOptions,
        scales: {
          x: { stacked: true, ticks: { color: mutedColor }, grid: { color: gridColor } },
          y: { stacked: true, beginAtZero: true, ticks: { color: mutedColor }, grid: { color: gridColor } },
        },
      },
    });

    state.charts.lag = new window.Chart(document.getElementById("chart-lag"), {
      type: "bar",
      data: {
        labels: slotLabels,
        datasets: [
          {
            label: "Cron lag per hourly run (sec)",
            data: slots.map((s) => s.lagSec),
            backgroundColor: cssVar("--grey"),
            maxBarThickness: 24,
          },
        ],
      },
      options: baseOptions,
    });
  }

  function applySnapshot(snapshot) {
    state.snapshot = snapshot;
    const featuredBtn = document.getElementById("tab-featured");
    if (featuredBtn) {
      featuredBtn.disabled = !snapshot.featured_ready;
    }

    updateHeaderFreshness();
    renderProviders(snapshot.providers);
    renderCounters(snapshot.counters);
    renderProbesTable(snapshot.last_10_probes);
    renderIncidents(snapshot.what_it_caught);
    renderChartsIfReady();
  }

  async function fetchSnapshot(mode) {
    const params = new URLSearchParams(window.location.search);
    if (params.get("demo") === "1") {
      const res = await fetch("/data/latest.sample.json", { cache: "no-store" });
      if (!res.ok) throw new Error(`Sample HTTP ${res.status}`);
      setBanner("Previewing synthetic sample telemetry (?demo=1) — not live API responses.");
      return await res.json();
    }

    const primaryUrl = mode === "featured" ? "/data/featured.json" : "/api/latest.json";
    try {
      const res = await fetch(primaryUrl, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setBanner("");
      return await res.json();
    } catch {
      if (mode !== "featured") {
        try {
          const fallbackRes = await fetch("/data/featured.json", { cache: "no-store" });
          if (fallbackRes.ok) {
            setBanner("Live snapshot unavailable — showing frozen 14-day report.");
            return await fallbackRes.json();
          }
        } catch {
          // Handled below
        }
      }
      setBanner("Waiting for first live hourly snapshot on GitHub data branch (append ?demo=1 locally to preview UI layout).");
      return {
        schema_version: "3.0",
        generated_at: new Date().toISOString(),
        vantage_point: "pending first GHA run",
        featured_ready: false,
        counters: { probes_logged: 0, days_running: 0, problem_calls: 0, cassettes_ci_passing: 0 },
        providers: [],
        last_10_probes: [],
        what_it_caught: [],
        series_rows: [],
        latency_bands: [],
      };
    }
  }

  async function refreshData() {
    const snap = await fetchSnapshot(state.mode);
    applySnapshot(snap);
  }

  function wireControls() {
    const tabLive = document.getElementById("tab-live");
    const tabFeat = document.getElementById("tab-featured");
    tabLive.addEventListener("click", () => {
      state.mode = "live";
      tabLive.classList.add("active");
      tabLive.setAttribute("aria-selected", "true");
      tabFeat.classList.remove("active");
      tabFeat.setAttribute("aria-selected", "false");
      refreshData();
    });
    tabFeat.addEventListener("click", () => {
      if (tabFeat.disabled) return;
      state.mode = "featured";
      tabFeat.classList.add("active");
      tabFeat.setAttribute("aria-selected", "true");
      tabLive.classList.remove("active");
      tabLive.setAttribute("aria-selected", "false");
      refreshData();
    });

    document.getElementById("engineers-panel").addEventListener("toggle", renderChartsIfReady);
    document.getElementById("jump-methodology").addEventListener("click", () => {
      const panel = document.getElementById("engineers-panel");
      if (!panel.open) panel.open = true;
    });

    document.querySelectorAll(".range-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.range = btn.dataset.range || "24h";
        document.querySelectorAll(".range-btn").forEach((other) => {
          const active = other === btn;
          other.classList.toggle("active", active);
          other.setAttribute("aria-pressed", String(active));
        });
        renderChartsIfReady();
      });
    });

    document.querySelectorAll(".band-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.bandProvider = btn.dataset.provider || "groq";
        document.querySelectorAll(".band-btn").forEach((other) => {
          const active = other === btn;
          other.classList.toggle("active", active);
          other.setAttribute("aria-pressed", String(active));
        });
        renderChartsIfReady();
      });
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    wireControls();
    refreshData();
    window.setInterval(updateHeaderFreshness, CLOCK_TICK_MS);
    window.setInterval(refreshData, POLL_INTERVAL_MS);
  });
})();
