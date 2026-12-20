# Dashboard Page Design Override (`dashboard.md`)

Inherits all tokens, contrast ratios (`>= 4.5:1`), `prefers-color-scheme` variables, and CSP `'self'` constraints from `../MASTER.md`, tuned specifically for Parts 1-7 of the **AI API Monitor** console.

## Viewport & Above-the-Fold Budget
- **Mobile (`375px`):** Header + Live Pill + Tab Switcher (`Live` | `Featured 14-day`) + 3 compact Provider Cards + 4 Headline Counters occupy top fold cleanly with zero horizontal scroll.
- **Desktop (`1024px - 1440px`):** `max-width: 1120px` centered container, 3-column grid for Provider Cards (`Part 2`), 4-column grid for Headline Counters (`Part 3`), balanced 2-column split (`Last 10 Probes` | `What It Caught`) on `>= 900px`.

## Component Layout Rules (No AI-Slop Aesthetics)
1. **Part 1 (Header & Live Status Pill):**
   - Left: Title `AI API Monitor`, 1-line subtitle (`A mystery shopper for AI APIs. Checks Gemini, Groq, and OpenRouter every hour.`), nav tabs (`Live`, `Featured 14-day report` disabled when `!featured_ready`), links (`GitHub`, `Findings`, `Methodology`).
   - Right: Live freshness pill (`role="status"` updated smoothly on load — green `< 2h`, amber `2-24h` explaining GitHub scheduler lag, red `> 24h` warning collector paused). Pulse animation only on live dot, disabled cleanly via `prefers-reduced-motion: reduce`.
2. **Part 2 (Provider Status Cards x3):**
   - Top row: Provider Name + always-visible text+dot status badge (`OK`, `Rate-limited`, `Model retired`, `Failing`, `No data`).
   - Metrics row (`tabular-nums`): `Network` (`edge_ttfb_ms`), `First token` (`ttft_ms`, or `n/a`), `24 h OK` (`ok / eligible` with explicit tooltip: *"Probe success rate among active probes; 404 retired models excluded"*).
   - Bottom row: 24-hour status strip (`24` compact `<span>` squares ordered oldest -> newest with accessible `title` / screen-reader summary).
3. **Part 3 (Headline Counters x4):**
   - `Probes logged`, `Days running`, `Problem calls`, `Cassettes passing CI` — crisp large tabular digits + 1-sentence hover/focus tooltips matching SQL definitions identically.
4. **Part 4 (Last 10 Probes Table):**
   - Desktop table: `Time (UTC)`, `Provider`, `Result`, `Network`, `First token`. Clicking/activating row toggles an inline expandable detail row (`http_status`, `retry_after_sec`, `model_id`).
   - Mobile (`< 680px`): CSS converts each `<tr>` into a clean bordered card (Line 1: Time + Provider + Result badge; Line 2: Network ms + First token ms).
5. **Part 5 (What It Caught — Top 5 Non-OK Events):**
   - Deterministic template-driven cards (never free-written prose): status pill + provider + UTC timestamp, template headline, system action line, and verified CI replay badge (`rerunner`) or numeric baseline link (for latency spikes).
6. **Part 6 (What I Found):**
   - Static hand-written card stamped `As of <date>` linking directly to `FINDINGS.md` and SQL queries once 14 days of live data exist (clean "Collecting initial 14-day baseline" state during Days 1-13).
7. **Part 7 (`<details>` For Engineers Accordion — Collapsed by Default):**
   - Holds `24 h / 7 d / all` segmented filter buttons (`aria-pressed`), 4 lazy-loaded Chart.js canvases (`Network vs Model Time`, `Latency + Median/MAD Bands with 429/404 Strip`, `Daily Outcome Mix`, `Cron Scheduler Lag`), a `Method & Limits` disclosure box, and raw Snapshot / Parquet / CI links.
   - Displays `"Collecting data — charts appear after 48 probes per provider"` until `min_provider_probes >= 48`.
