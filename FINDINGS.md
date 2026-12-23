# Findings Note (AI API Monitor)

> Status: **Collecting live data (Day 4, 45 probes as of `2026-12-23T08:43Z`).** Final frozen SQL-backed findings will be locked after **14+ days**.

## Early Operational Findings Observed (Days 1–4)

1. **GitHub Actions Free-Tier Cron Throttling (~3–4 runs/day instead of 24/day):**
   - Although `.github/workflows/probe.yml` requests hourly runs (`11 * * * *`), observed gaps between scheduled runs averaged **5–10 hours** (`Dec 21`: 3 runs, `Dec 22`: 4 runs, `Dec 23`: 2 runs by `08:43Z`).
   - Implication: public repo `schedule` triggers should not be treated as strict hourly SLAs; an external cron trigger (e.g., Cloudflare Worker Cron calling `workflow_dispatch`) is recommended for true hourly cadence.
2. **Real Free-Tier Model Churn & Reasoning Token Traps (Run #1–#2, `2026-12-20`):**
   - **Groq:** Both `llama-3.1-8b-instant` and `llama-3.3-70b-versatile` returned `HTTP 404` (`model_not_found`, retired for free/developer tiers on Aug 16, 2026). Captured in `tests/cassettes/groq_404_model_retired.json` and migrated to `qwen/qwen3.8-27b` (`reasoning_effort: "none"`).
   - **OpenRouter:** `nvidia/nemotron-3.5-lightning:free` returned `HTTP 200 text/event-stream` with empty `delta.content` because default `delta.reasoning` consumed the `max_tokens: 48` budget. Captured in `tests/cassettes/openrouter_200_reasoning_cutoff.json` and fixed via `reasoning: {enabled: false, exclude: true}`.
3. **Reliability Streak Since Day-1 Fixes:**
   - All subsequent scheduled runs (`100%` of Runs #3–#15) returned `OK` across all three providers (`problem_calls` remained `4`, strictly from Day 1).

## Planned Day-14 Final Metrics (Locked After Day 14)

Three numbers that will be published here with their exact SQL queries after Day 14:
1. **Free-tier throttling (`429`) breakdown** by provider and UTC hour window.
2. **Structured-output validity failures (`HTTP 200` malformed JSON)** per provider.
3. **Edge network (`edge_ttfb_ms`) vs. model first-token inference (`ttft_ms`)** median split measured from GitHub's runners.
