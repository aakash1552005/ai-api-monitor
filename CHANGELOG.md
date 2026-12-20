# Changelog

All notable changes to **AI API Monitor** are documented in this file.

## [0.1.0] - 2026-12-20

### Added
- **Hourly Collector (`collector/`)**: Async HTTP/2 probe runner measuring Edge TTFB vs. first non-empty content-delta TTFT across Google Gemini, Groq, and OpenRouter, with 0 retries on `HTTP 429` and max 1 pre-header transport retry.
- **System of Record (`migrations/`)**: Neon Postgres `probe_runs` (idempotent SHA-256 primary key), `dlq_events`, covering/partial indexes, and analytical SQL views.
- **Latency Anomaly Detector (`detector/`)**: Causal 168-hour rolling Median / MAD detector (`baseline_n >= 24`, `effective_mad >= 25.0 ms`) excluding `429` throttling and `404` retired models.
- **Cloudflare Pages Frontend & Edge Proxy (`dashboard/`, `functions/`)**: Zero-build responsive dashboard with strict CSP (`_headers`), `_routes.json` asset isolation, vendored Chart.js (`>= 48` probe gate), and bounded `/api/latest.json` proxy.
- **Signed Offline Regression Cassettes (`tests/cassettes/`)**: Five SHA-256 hash-chained `rerunner==0.3.15` cassettes, including two real failure signatures captured in production Run #2 (`groq_404_model_retired.json` and `openrouter_200_reasoning_cutoff.json`).
- **Governance & Documentation**: Apache-2.0 `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `.gitattributes`, Dependabot config, PR/Issue templates, and architecture/methodology guides under `docs/`.

### Fixed
- Migrated Groq probe target in `models.yaml` from retired Llama endpoints (`llama-3.1-8b-instant` / `llama-3.3-70b-versatile`, HTTP `404`) to `qwen/qwen3.8-27b` (`reasoning_effort: "none"`).
- Added per-provider `extra_body` support and disabled default reasoning token overhead on OpenRouter (`nvidia/nemotron-3.5-lightning:free`), resolving `max_tokens: 48` truncation in `delta.reasoning`.
