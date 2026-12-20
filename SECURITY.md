# Security Policy

## Reporting a Vulnerability

The **AI API Monitor** maintainers take security and credential hygiene seriously, especially because automated probes communicate hourly with third-party LLM inference APIs and store public telemetry snapshots.

If you discover a security vulnerability or potential credential leak, please **DO NOT** open a public issue or pull request.

Instead, report it confidentially via [GitHub Security Advisories](https://github.com/aakash1552005/ai-api-monitor/security/advisories/new) or email:
**aakash1552005@gmail.com**

Please include:
1. Category of issue (e.g., secret scrubbing bypass in failure artifacts or cassettes, Cloudflare Pages header/proxy misconfiguration, SQL injection, XSS).
2. Minimal reproduction steps.
3. Affected file paths or commit SHA.

We aim to acknowledge reports within 48 hours and coordinate a fix before public disclosure.

---

## Built-In Security Guarantees

| Layer | Enforcement |
| :--- | :--- |
| **API Key Transport** | Keys live strictly in GitHub Actions Encrypted Secrets; Gemini uses `x-goog-api-key` headers rather than URL query parameters. |
| **Failure Artifact Hygiene** | Raw HTTP headers/excerpts from non-`OK` probes are scrubbed (`collector/sanitizer.py`) and uploaded only to private 30-day GitHub Actions artifacts—never written to Postgres or committed to git. |
| **Regression Cassettes** | Offline test tapes in `tests/cassettes/` pass `rerunner doctor` (SHA-256 hash-chain verification + PII/secret scan) and `gitleaks` on every push. |
| **Web Perimeter** | Cloudflare Pages serves strict `Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, and bounded same-origin `/api/latest.json` proxy (`1 MB` max payload, `4s` timeout, zero `Access-Control-Allow-Origin` reflection). |
