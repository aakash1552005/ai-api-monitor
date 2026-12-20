# Findings Note (AI API Monitor)

> Status: **Collecting initial data.** Real findings will be added manually once **14+ days** (~1,000+ hourly probes) have accumulated in Neon Postgres.

Three numbers that will be published here with their exact SQL queries after Day 14:
1. **Free-tier throttling (`429`) breakdown** by provider and UTC hour window.
2. **Structured-output validity failures (`HTTP 200` malformed JSON)** per provider.
3. **Edge network (`edge_ttfb_ms`) vs. model first-token inference (`ttft_ms`)** median split measured from GitHub's runners.
