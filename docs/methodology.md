# Methodology & Statistical Rules

AI API Monitor is built around strict **honesty constraints**: telemetry only claims what hourly synthetic micro-probes can observe, and every exclusion rule is surfaced transparently in the dashboard UI.

---

## 1. Strict 7-State Outcome Classification

Every hourly probe resolves to exactly one state defined in [`collector/models.py`](../collector/models.py):

| Outcome | Condition | Dashboard Card | Included in 24h OK %? | Retried? |
| :--- | :--- | :--- | :--- | :--- |
| `OK` | HTTP `200`, valid single-line JSON matching `ProbePayload` | Green (`OK`) | Yes (numerator & denominator) | No |
| `RATE_LIMITED_429` | HTTP `429` or mid-stream `429` SSE error | Amber (`Rate-limited`) | Yes (denominator only) | **0 retries** |
| `MODEL_RETIRED_404` | HTTP `404` endpoint/model removal | Grey (`Model retired`) | **Excluded** | No |
| `TIMEOUT` | Pre/post-header read or connect timeout | Red (`Failing`) | Yes (denominator only) | 1x pre-header only |
| `PROVIDER_5XX` | Upstream HTTP `5xx` | Red (`Failing`) | Yes (denominator only) | No |
| `NETWORK_ERR` | DNS/TLS/connection failure or unhandled `4xx` | Red (`Failing`) | Yes (denominator only) | 1x pre-header only |
| `SCHEMA_INVALID` | HTTP `200` with empty text, fenced markdown, or invalid JSON | Red (`Failing`) | Yes (denominator only) | No |

Key invariants:
- **Throttling is never conflated with outages:** `429`s trigger zero retries so monitors do not amplify quota exhaustion during busy windows.
- **Model deprecations are separated cleanly:** When free tiers sunset a model (`HTTP 404`), 24-hour probe success excludes `MODEL_RETIRED_404` rather than fabricating availability drops while `models.yaml` awaits rotation.
- **Reasoning vs. content tokens:** Models that exhaust `max_tokens` inside hidden chain-of-thought (`delta.reasoning` or `thought: true`) without emitting `delta.content` record `ttft_ms = null` and classify as `SCHEMA_INVALID`.

---

## 2. Two-Stage Latency Separation

Because network edge routing and upstream token generation fail independently:
- **`edge_ttfb_ms`**: Monotonic delta from `POST` dispatch to HTTP response header arrival (measures DNS, TLS handshake, CDN edge proxy, and upstream gateway routing).
- **`ttft_ms`**: Monotonic delta from `POST` dispatch to the **first non-empty answer delta chunk** (excludes empty keepalives, SSE comments, role-only headers, and internal thinking deltas).

---

## 3. Causal Rolling Median / MAD Anomaly Detection

Latency distributions on hosted inference endpoints are heavily right-skewed. Parametric mean/standard-deviation rules break on heavy tails, so [`detector/latency.py`](../detector/latency.py) uses a robust non-parametric baseline:

1. **Strict Causal Window:** Each `OK` point $x_t$ is scored strictly against prior `OK` points in $[t - 168\text{h}, t)$ for the same provider.
2. **Cold-Start Guard:** Requires `baseline_n >= 24` valid samples before flagging anomalies (suppressing false alarms during Days 1–2).
3. **Zero-MAD Dispersion Floor:**
   $$\text{MAD}_{\text{eff}} = \max(\text{median}(|x_i - \text{median}(x)|),\ 25.0\text{ ms})$$
   Prevents tightly clustered fast intervals (`raw_mad ≈ 0`) from triggering on benign millisecond jitter.
4. **Modified Z-Score + Practical Magnitude Gate:** Flags `is_anomaly = True` only when **both** conditions hold:
   $$z_{\text{mod}} = \frac{x_t - \text{median}}{1.4826 \times \text{MAD}_{\text{eff}}} > 3.5 \quad \text{AND} \quad (x_t - \text{median}) > \max(150\text{ ms},\ 0.5 \times \text{median})$$

---

## 4. Scope Boundaries (Stated Openly)

- **Vantage Point:** Latency reflects GitHub Actions runner regions (defaulting to GitHub's hosted US runners), not global end-user POPs.
- **Cadence & Power:** Three providers × 24 probes/day (~72 rows/day, ~2,200/month) detects gross outages, endpoint retirements, throttling patterns, and structural validity breaks — not subtle quality degradation.
- **Chart Gate:** Dashboard time-series charts remain gated behind `>= 48` probes per provider (~48 hours) to prevent misleading sparse plots.
- **Pricing Labels:** Token pricing references (`list_price_*_per_1m`) reflect published standard rates ("at list price"); probes run within `$0` free-tier quotas.
- **Cassette Replay Claims:** Offline cassettes deterministically replay captured error bodies and streams for parser/classifier verification — never timing spikes or network latency.
