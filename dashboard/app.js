(() => {
  "use strict";

  const POLL_INTERVAL_MS = 5 * 60 * 1000;
  const CLOCK_TICK_MS = 30 * 1000;
  const CHART_MIN_PROBES = 12;
  const THEME_STORAGE_KEY = "ai_api_monitor_theme";
  const SVG_NS = "http://www.w3.org/2000/svg";

  const COUNTER_SPECS = [
    {
      key: "probes_logged",
      label: "Probes Logged",
      tip: "Total hourly probe rows stored in Neon Postgres across all monitored providers.",
    },
    {
      key: "days_running",
      label: "Days Running",
      tip: "UTC calendar day span since the first logged probe.",
    },
    {
      key: "problem_calls",
      label: "Problem Calls",
      tip: "Total non-OK probes including HTTP 429 throttling, timeouts, 5xx errors, and invalid JSON.",
    },
    {
      key: "cassettes_ci_passing",
      label: "Cassettes",
      tip: "Committed sanitized failure cassettes replayed in CI via rerunner.",
    },
  ];

  const state = {
    mode: "live",
    range: "24h",
    providerFilter: "all",
    bandProvider: "groq",
    theme: "dark",
    hoveredSlotIdx: null,
    snapshot: null,
    charts: {},
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgEl(tag, attrs) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        node.setAttribute(k, String(v));
      }
    }
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function applyTheme(nextTheme, shouldRedraw = true) {
    const resolved = nextTheme === "light" ? "light" : "dark";
    state.theme = resolved;
    document.documentElement.dataset.theme = resolved;
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, resolved);
    } catch {
      // Ignore storage failures in restricted modes
    }
    const labelEl = document.getElementById("theme-toggle-label");
    if (labelEl) {
      labelEl.textContent = resolved === "dark" ? "Nordic Light" : "Obsidian Dark";
    }
    if (shouldRedraw && state.snapshot) {
      renderHeroSpline();
      renderChartsIfReady();
    }
  }

  function initTheme() {
    let saved = "dark";
    try {
      const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
      if (stored === "light" || stored === "dark") saved = stored;
    } catch {
      saved = "dark";
    }
    applyTheme(saved, false);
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
      pillText.textContent = "Frozen baseline report";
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
      pillText.textContent = `Data is ${Math.floor(ageHours)} h old · GitHub scheduler lag`;
    } else {
      pill.className = "status-pill tone-red";
      pillText.textContent = "Collector paused, showing last results";
    }
  }

  function renderProviders(providers) {
    const grid = document.getElementById("provider-grid");
    const healthStat = document.getElementById("sidebar-health-value");
    clearNode(grid);

    const list = providers && providers.length ? providers : [
      { provider: "gemini", display_name: "Gemini", model_id: "pending", label: "No data", tone: "grey", strip_24h: [] },
      { provider: "groq", display_name: "Groq", model_id: "pending", label: "No data", tone: "grey", strip_24h: [] },
      { provider: "openrouter", display_name: "OpenRouter", model_id: "pending", label: "No data", tone: "grey", strip_24h: [] },
    ];

    const healthyCount = list.filter((p) => p.tone === "green").length;
    if (healthStat) {
      healthStat.textContent = `${healthyCount} / ${list.length} Providers OK`;
    }

    const validLatencies = list
      .map((p) => Number(p.ttft_ms))
      .filter((v) => Number.isFinite(v) && v > 0);
    const maxTtft = Math.max(1, ...validLatencies);

    for (const p of list) {
      const card = el("article", "provider-item");
      const top = el("div", "provider-top");

      const nameWrap = el("div", "provider-name-wrap");
      nameWrap.appendChild(el("div", "provider-name", p.display_name));
      nameWrap.appendChild(el("div", "provider-model", p.model_id || "--"));
      top.appendChild(nameWrap);

      const okRatio = p.total_24h_eligible > 0 ? `${p.ok_24h_count}/${p.total_24h_eligible}` : "--";
      const badge = el("span", `status-pill tone-${p.tone || "grey"}`);
      badge.appendChild(el("span", "pill-dot"));
      badge.appendChild(el("span", null, `${p.label || "No data"} · ${okRatio}`));
      top.appendChild(badge);
      card.appendChild(top);

      const metrics = el("div", "metrics-row");
      const addMetric = (labelText, valueText, tooltip) => {
        const box = el("div");
        const lbl = el("div", "metric-label", labelText);
        if (tooltip) lbl.title = tooltip;
        box.appendChild(lbl);
        box.appendChild(el("div", "metric-val", valueText));
        metrics.appendChild(box);
      };

      addMetric("Headers", formatMs(p.edge_ttfb_ms), "edge_ttfb_ms until HTTP response headers arrive");
      addMetric("First token", formatMs(p.ttft_ms), "ttft_ms until first visible output token delta");
      addMetric("24h eligible OK", okRatio, "Probe success among eligible calls in last 24h");
      card.appendChild(metrics);

      const track = el("div", "latency-track");
      const fill = el("div", `latency-fill is-${p.provider || "groq"}`);
      const ttftVal = Number(p.ttft_ms);
      const pct = Number.isFinite(ttftVal) && ttftVal > 0
        ? Math.max(4, Math.min(100, (ttftVal / maxTtft) * 100))
        : 0;
      fill.style.width = `${pct.toFixed(1)}%`;
      track.appendChild(fill);
      card.appendChild(track);

      const strip = el("div", "strip-row");
      strip.setAttribute("role", "img");
      strip.setAttribute("aria-label", `${p.display_name} 24-hour probe history: ${okRatio} OK`);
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
      const card = el("div", "kpi-item");
      card.title = spec.tip;
      const valNum = Number(data[spec.key] || 0);
      const valClass = spec.key === "problem_calls" && valNum > 0 ? "kpi-value is-alert" : "kpi-value";
      card.appendChild(el("div", valClass, valNum.toLocaleString("en-US")));
      card.appendChild(el("div", "kpi-label", spec.label));
      grid.appendChild(card);
    }
  }

  function renderCaughtSummary(incidents) {
    const container = document.getElementById("caught-summary-list");
    clearNode(container);
    if (!incidents || incidents.length === 0) {
      container.appendChild(el("div", "meta-note", "All recent probes completed without anomalies."));
      return;
    }
    for (const item of incidents.slice(0, 3)) {
      const row = el("div", "caught-mini-row");
      const msg = el("span", "caught-mini-msg", `${item.display_name}: ${item.headline}`);
      const badge = el("span", `status-pill tone-${item.tone || "red"}`, item.badge_text);
      row.append(msg, badge);
      container.appendChild(row);
    }
  }

  function renderProbesTable(rows) {
    const tbody = document.getElementById("probes-tbody");
    clearNode(tbody);

    const visibleRows = (rows || []).filter(
      (r) => state.providerFilter === "all" || r.provider === state.providerFilter
    );

    if (visibleRows.length === 0) {
      const tr = el("tr");
      const td = el("td", "empty-cell", "No probes logged for current filter.");
      td.colSpan = 5;
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }

    visibleRows.slice(0, 10).forEach((row, idx) => {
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
      tdRes.appendChild(el("span", `status-pill tone-${row.tone || "grey"}`, row.label));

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
      container.appendChild(el("div", "panel-card empty-state", "No non-OK calls or latency spikes caught yet."));
      return;
    }

    for (const item of incidents.slice(0, 5)) {
      const card = el("article", "incident-card");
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

  function buildCatmullRomCommands(coords) {
    if (coords.length < 2) return "";
    let d = "";
    for (let i = 0; i < coords.length - 1; i += 1) {
      const p0 = coords[Math.max(0, i - 1)];
      const p1 = coords[i];
      const p2 = coords[i + 1];
      const p3 = coords[Math.min(coords.length - 1, i + 2)];
      const cp1x = p1.x + (p2.x - p0.x) / 6;
      const cp1y = p1.y + (p2.y - p0.y) / 6;
      const cp2x = p2.x - (p3.x - p1.x) / 6;
      const cp2y = p2.y - (p3.y - p1.y) / 6;
      d += ` C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
    }
    return d;
  }

  function buildSmoothLinePath(coords) {
    if (!coords || coords.length === 0) return "";
    if (coords.length === 1) return `M ${coords[0].x.toFixed(1)} ${coords[0].y.toFixed(1)}`;
    return `M ${coords[0].x.toFixed(1)} ${coords[0].y.toFixed(1)}${buildCatmullRomCommands(coords)}`;
  }

  function buildSmoothBandPath(upperCoords, lowerCoords) {
    if (!upperCoords.length || !lowerCoords.length) return "";
    const uCmds = buildCatmullRomCommands(upperCoords);
    const lRev = [...lowerCoords].reverse();
    const lCmds = buildCatmullRomCommands(lRev);
    return `M ${upperCoords[0].x.toFixed(1)} ${upperCoords[0].y.toFixed(1)}${uCmds} L ${lRev[0].x.toFixed(1)} ${lRev[0].y.toFixed(1)}${lCmds} Z`;
  }

  function renderHeroSpline() {
    const mount = document.getElementById("hero-spline-mount");
    const legend = document.getElementById("hero-spline-legend");
    const note = document.getElementById("hero-latency-note");
    if (!mount || !legend || !state.snapshot) return;

    clearNode(mount);
    clearNode(legend);

    const allRows = state.snapshot.series_rows || [];
    const ranged = filterRowsByRange(allRows, state.range);

    const activeProviders = state.providerFilter === "all"
      ? ["gemini", "openrouter", "groq"]
      : [state.providerFilter];

    const slotMap = new Map();
    for (const r of ranged) {
      const slot = String(r.observed_at_utc).slice(0, 13);
      if (!slotMap.has(slot)) {
        slotMap.set(slot, {
          slot,
          shortLabel: `${slot.slice(11, 13)}:00`,
          fullLabel: `${slot.slice(5, 10)} ${slot.slice(11, 13)}:00`,
          gemini: null,
          groq: null,
          openrouter: null,
        });
      }
      const bucket = slotMap.get(slot);
      if (r.ttft_ms !== null && r.ttft_ms !== undefined && Object.hasOwn(bucket, r.provider)) {
        bucket[r.provider] = Number(r.ttft_ms);
      }
    }

    const slots = Array.from(slotMap.values()).filter((s) =>
      activeProviders.some((p) => s[p] !== null)
    );

    if (slots.length === 0) {
      mount.appendChild(el("div", "empty-state", "No eligible OK latency readings in this window."));
      return;
    }

    const latestValues = {};
    for (const prov of activeProviders) {
      for (let i = slots.length - 1; i >= 0; i -= 1) {
        if (slots[i][prov] !== null) {
          latestValues[prov] = slots[i][prov];
          break;
        }
      }
    }

    const seriesMeta = [
      { key: "gemini", label: "Gemini", color: cssVar("--series-gemini"), dashed: false, swatchClass: "legend-swatch" },
      { key: "openrouter", label: "OpenRouter", color: cssVar("--series-openrouter"), dashed: true, swatchClass: "legend-swatch-dashed" },
      { key: "groq", label: "Groq", color: cssVar("--series-groq"), dashed: false, swatchClass: "legend-swatch" },
    ];

    for (const s of seriesMeta) {
      if (!activeProviders.includes(s.key)) continue;
      const item = el("span", "legend-item");
      const sw = el("span", s.swatchClass);
      if (s.swatchClass === "legend-swatch") sw.style.backgroundColor = s.color;
      item.appendChild(sw);
      const valText = latestValues[s.key] !== undefined ? ` (${formatMs(latestValues[s.key])})` : "";
      item.appendChild(el("span", null, `${s.label}${valText}`));
      legend.appendChild(item);
    }

    const bandLegend = el("span", "legend-item");
    bandLegend.appendChild(el("span", "legend-swatch-band"));
    bandLegend.appendChild(el("span", null, "Latency Spread Band"));
    legend.appendChild(bandLegend);

    if (note) {
      note.textContent = `${slots.length} UTC hourly buckets · real TTFT trajectories (hovered point shows exact reading).`;
    }

    const allVals = [];
    for (const s of slots) {
      for (const prov of activeProviders) {
        if (s[prov] !== null) allVals.push(s[prov]);
      }
    }
    const rawMax = Math.max(200, ...allVals);
    const step = rawMax <= 500 ? 100 : rawMax <= 1200 ? 250 : 500;
    const yMax = Math.ceil((rawMax * 1.12) / step) * step;

    const W = 680;
    const H = 286;
    const padL = 52;
    const padR = 20;
    const padT = 36;
    const padB = 32;
    const innerW = W - padL - padR;
    const innerH = H - padT - padB;

    const toX = (idx) => padL + (slots.length === 1 ? innerW / 2 : (idx / (slots.length - 1)) * innerW);
    const toY = (val) => padT + ((yMax - val) / Math.max(1, yMax)) * innerH;

    const gridColor = cssVar("--grid-line");
    const mutedColor = cssVar("--text-muted");
    const tooltipBg = cssVar("--tooltip-bg");
    const tooltipFg = cssVar("--tooltip-fg");
    const bandFill = cssVar("--band-fill");
    const accentColor = cssVar("--accent");

    const svg = svgEl("svg", {
      viewBox: `0 0 ${W} ${H}`,
      class: "spline-svg",
      role: "img",
      "aria-label": "Smooth Bezier curve comparing first-token latency across monitored AI APIs",
    });

    for (let v = 0; v <= yMax; v += step) {
      const y = toY(v);
      svg.appendChild(svgEl("line", {
        x1: padL,
        x2: W - padR,
        y1: y,
        y2: y,
        stroke: gridColor,
        "stroke-width": "1",
      }));
      const t = svgEl("text", {
        x: padL - 8,
        y: y + 4,
        "text-anchor": "end",
        fill: mutedColor,
        "font-size": "11",
      });
      t.textContent = `${v} ms`;
      svg.appendChild(t);
    }

    // Spread Envelope (actual min to max across active curves per timestamp, or +-mad if single provider)
    const upperBand = [];
    const lowerBand = [];
    for (let i = 0; i < slots.length; i += 1) {
      const vals = activeProviders.map((p) => slots[i][p]).filter((x) => x !== null);
      if (vals.length > 0) {
        const hi = Math.max(...vals);
        const lo = Math.min(...vals);
        const padVal = activeProviders.length === 1 ? Math.max(25, hi * 0.14) : 0;
        upperBand.push({ x: toX(i), y: toY(Math.min(yMax, hi + padVal)) });
        lowerBand.push({ x: toX(i), y: toY(Math.max(0, lo - padVal)) });
      }
    }
    if (upperBand.length >= 2) {
      svg.appendChild(svgEl("path", {
        d: buildSmoothBandPath(upperBand, lowerBand),
        fill: bandFill,
      }));
    }

    for (const s of seriesMeta) {
      if (!activeProviders.includes(s.key)) continue;
      const pts = [];
      for (let i = 0; i < slots.length; i += 1) {
        if (slots[i][s.key] !== null) {
          pts.push({ x: toX(i), y: toY(slots[i][s.key]) });
        }
      }
      if (pts.length >= 2) {
        const attrs = {
          d: buildSmoothLinePath(pts),
          fill: "none",
          stroke: s.color,
          "stroke-width": "2.4",
          "stroke-linecap": "round",
        };
        if (s.dashed) attrs["stroke-dasharray"] = "5 4";
        svg.appendChild(svgEl("path", attrs));
      } else if (pts.length === 1) {
        svg.appendChild(svgEl("circle", {
          cx: pts[0].x,
          cy: pts[0].y,
          r: "4",
          fill: s.color,
        }));
      }
    }

    const activeIdx = state.hoveredSlotIdx !== null && state.hoveredSlotIdx < slots.length
      ? state.hoveredSlotIdx
      : slots.length - 1;
    const activeSlot = slots[activeIdx];
    const activeX = toX(activeIdx);

    svg.appendChild(svgEl("line", {
      x1: activeX,
      x2: activeX,
      y1: padT,
      y2: H - padB,
      stroke: accentColor,
      "stroke-width": "1.2",
      "stroke-dasharray": "3 3",
      opacity: "0.6",
    }));

    const focusProv = activeProviders.find((p) => p === "groq" && activeSlot.groq !== null)
      || activeProviders.find((p) => activeSlot[p] !== null)
      || activeProviders[0];
    const focusVal = activeSlot[focusProv];

    for (const s of seriesMeta) {
      if (!activeProviders.includes(s.key) || activeSlot[s.key] === null) continue;
      svg.appendChild(svgEl("circle", {
        cx: activeX,
        cy: toY(activeSlot[s.key]),
        r: "5",
        fill: s.color,
        stroke: cssVar("--surface"),
        "stroke-width": "2",
      }));
    }

    if (focusVal !== null && focusVal !== undefined) {
      const tipText = activeProviders.length === 1
        ? `${activeSlot.fullLabel} UTC · ${formatMs(focusVal)}`
        : `${activeSlot.shortLabel} UTC · ${seriesMeta.find((x) => x.key === focusProv)?.label}: ${formatMs(focusVal)}`;
      const boxW = Math.max(170, Math.round(tipText.length * 6.5 + 22));
      const boxX = Math.min(W - boxW - 4, Math.max(padL + 4, activeX - boxW / 2));
      const boxY = 6;
      const g = svgEl("g", { transform: `translate(${boxX}, ${boxY})` });
      g.appendChild(svgEl("rect", {
        width: boxW,
        height: "24",
        rx: "6",
        fill: tooltipBg,
      }));
      const txt = svgEl("text", {
        x: boxW / 2,
        y: "16",
        "text-anchor": "middle",
        fill: tooltipFg,
        "font-size": "11",
        "font-weight": "600",
      });
      txt.textContent = tipText;
      g.appendChild(txt);
      svg.appendChild(g);
    }

    const tickEvery = Math.max(1, Math.ceil(slots.length / 6));
    const hitW = innerW / Math.max(1, slots.length);
    slots.forEach((slot, idx) => {
      if (idx % tickEvery === 0 || idx === slots.length - 1) {
        const xl = svgEl("text", {
          x: toX(idx),
          y: H - 8,
          "text-anchor": "middle",
          fill: idx === activeIdx ? cssVar("--text") : mutedColor,
          "font-size": "11",
          "font-weight": idx === activeIdx ? "600" : "400",
        });
        xl.textContent = slot.shortLabel;
        svg.appendChild(xl);
      }

      const hit = svgEl("rect", {
        x: toX(idx) - hitW / 2,
        y: padT,
        width: hitW,
        height: innerH,
        fill: "transparent",
        class: "spline-hit",
      });
      hit.addEventListener("mouseenter", () => {
        if (state.hoveredSlotIdx !== idx) {
          state.hoveredSlotIdx = idx;
          renderHeroSpline();
        }
      });
      svg.appendChild(hit);
    });

    svg.addEventListener("mouseleave", () => {
      if (state.hoveredSlotIdx !== null) {
        state.hoveredSlotIdx = null;
        renderHeroSpline();
      }
    });

    mount.appendChild(svg);
  }

  function destroyCharts() {
    for (const key of Object.keys(state.charts)) {
      if (state.charts[key]) {
        state.charts[key].destroy();
        delete state.charts[key];
      }
    }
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
    const gridColor = cssVar("--grid-line");

    const slotMap = new Map();
    for (const r of filtered) {
      const slot = String(r.observed_at_utc).slice(0, 13);
      if (!slotMap.has(slot)) {
        slotMap.set(slot, {
          label: `${slot.slice(5, 10)} ${slot.slice(11, 13)}:00`,
          gemini: null,
          groq: null,
          openrouter: null,
        });
      }
      const bucket = slotMap.get(slot);
      if (r.ttft_ms !== null && r.ttft_ms !== undefined && Object.hasOwn(bucket, r.provider)) {
        bucket[r.provider] = r.ttft_ms;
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
            borderColor: cssVar("--series-gemini"),
            pointRadius: 2,
            spanGaps: true,
            tension: 0.4,
          },
          {
            label: "Groq TTFT",
            data: slots.map((s) => s.groq),
            borderColor: cssVar("--series-groq"),
            backgroundColor: cssVar("--green-bg"),
            fill: true,
            pointRadius: 2,
            spanGaps: true,
            tension: 0.4,
          },
          {
            label: "OpenRouter TTFT",
            data: slots.map((s) => s.openrouter),
            borderColor: cssVar("--series-openrouter"),
            borderDash: [5, 3],
            pointRadius: 2,
            spanGaps: true,
            tension: 0.4,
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
            backgroundColor: cssVar("--band-fill"),
            fill: true,
            tension: 0.4,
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
          { label: "OK", data: dayKeys.map((k) => dailyMap.get(k).ok), backgroundColor: cssVar("--green"), maxBarThickness: 32, borderRadius: 6 },
          { label: "Rate-limited 429", data: dayKeys.map((k) => dailyMap.get(k).rate), backgroundColor: cssVar("--amber"), maxBarThickness: 32, borderRadius: 6 },
          { label: "Failing / Retired", data: dayKeys.map((k) => dailyMap.get(k).fail), backgroundColor: cssVar("--red"), maxBarThickness: 32, borderRadius: 6 },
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
  }

  function applySnapshot(snapshot) {
    state.snapshot = snapshot;
    const featuredBtn = document.getElementById("tab-featured");
    if (featuredBtn) {
      featuredBtn.disabled = !snapshot.featured_ready;
    }

    updateHeaderFreshness();
    renderCounters(snapshot.counters);
    renderHeroSpline();
    renderProviders(snapshot.providers);
    renderCaughtSummary(snapshot.what_it_caught);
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
    const themeToggle = document.getElementById("theme-toggle");
    if (themeToggle) {
      themeToggle.addEventListener("click", () => {
        applyTheme(state.theme === "dark" ? "light" : "dark", true);
      });
    }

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

    document.querySelectorAll("#provider-filter-group .filter-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.providerFilter = btn.dataset.provider || "all";
        state.hoveredSlotIdx = null;
        document.querySelectorAll("#provider-filter-group .filter-pill").forEach((other) => {
          const active = other === btn;
          other.classList.toggle("is-active", active);
          other.setAttribute("aria-pressed", String(active));
        });
        if (state.snapshot) {
          renderHeroSpline();
          renderProbesTable(state.snapshot.last_10_probes);
        }
      });
    });

    document.getElementById("engineers-panel").addEventListener("toggle", renderChartsIfReady);
    const openEngineers = () => {
      const panel = document.getElementById("engineers-panel");
      if (!panel.open) panel.open = true;
    };
    document.getElementById("jump-methodology").addEventListener("click", openEngineers);
    const railCharts = document.getElementById("rail-charts");
    if (railCharts) railCharts.addEventListener("click", openEngineers);

    document.querySelectorAll(".range-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.range = btn.dataset.range || "24h";
        state.hoveredSlotIdx = null;
        document.querySelectorAll(".range-btn").forEach((other) => {
          const active = other === btn;
          other.classList.toggle("active", active);
          other.setAttribute("aria-pressed", String(active));
        });
        renderHeroSpline();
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
    initTheme();
    wireControls();
    refreshData();
    window.setInterval(updateHeaderFreshness, CLOCK_TICK_MS);
    window.setInterval(refreshData, POLL_INTERVAL_MS);
  });
})();
