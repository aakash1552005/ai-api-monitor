# AI API Monitor — Ordered Implementation Checklist

- **Target Coverage:** `>= 85%` overall (`>= 90%` on `collector/` + `detector/`)
- **Workflow Rule:** Strict TDD (`RED -> GREEN -> REFACTOR`) for all logic & edge functions

## Phase 1: DB Indexes & Collector Coverage Hardening
- [x] **Task 1.1 (S):** Update `migrations/001_init.sql` & add `migrations/002_views_and_indexes.sql` (`postgres-patterns` partial/covering indexes + SQL views)
  - Verification: SQL syntax validation & migration review against queries in `storage.py`
- [x] **Task 1.2 (S):** Write tests in `tests/test_storage.py` & `tests/test_probe_edge_cases.py` covering `5xx`, `4xx`, post-header timeout, Neon reconnect retry, DLQ insert, missing env key
  - Verification: `uv run pytest -v --cov=collector --cov-report=term-missing`

### Checkpoint 1 (Phase 1 Done)
- [x] Collector coverage `>= 90%`, `ruff check`, `mypy --strict`, and `pip-audit` all clean (93.32% achieved)

## Phase 2: Rolling Median/MAD Anomaly Detector (`detector/`)
- [x] **Task 2.1 (S — RED):** Write `tests/test_detector.py` (tight cluster `MAD == 0` floor, Day-1 `N < 24` cold-start guard, injected `429`/`404` immunity, step-spike precision/recall)
  - Verification: Confirm new tests fail cleanly (`RED`)
- [x] **Task 2.2 (M — GREEN):** Implement `detector/__init__.py` & `detector/latency.py` and integrate precomputed anomaly bands/incidents cleanly into `collector/models.py` & `collector/storage.py`
  - Verification: `uv run pytest -v --cov=collector --cov=detector --cov-fail-under=85` + `uv run mypy collector detector`

### Checkpoint 2 (Phase 2 Done)
- [x] Zero Python-vs-JS statistical divergence (`PublicSnapshot` emits validated bands & anomaly cards; 93.94% total coverage)

## Phase 3: Offline Failure Replay Cassettes (`rerunner==0.3.15`)
- [x] **Task 3.1 (S):** Inspect installed `rerunner==0.3.15` API & add 3 scrubbed cassettes under `tests/cassettes/` (`429`, `404`, `200 malformed JSON`)
- [x] **Task 3.2 (S):** Write `tests/test_cassettes_replay.py` and update `.github/workflows/ci.yml` (`rerunner doctor`, `pytest --cov`, `pip-audit`)
  - Verification: `uv run pytest -v`, `uv run rerunner doctor tests/cassettes`

### Checkpoint 3 (Phase 3 Done)
- [x] Offline CI tests replay failure bodies cleanly with zero raw API keys anywhere in `tests/` (`3 passed` + `rerunner doctor` verified SHA-256 chain & zero leaks)

## Phase 4: Cloudflare Pages Function & Perimeter Security
- [x] **Task 4.1 (S — RED):** Write `tests/test_edge_function.mjs` using `node --test` (mocks `fetch`: valid passthrough, HTML upstream rejection `502`, timeout abort, no Origin reflection, security headers)
  - Verification: `node --test tests/test_edge_function.mjs` fails (`RED`)
- [x] **Task 4.2 (S — GREEN):** Implement `functions/api/latest.json.js`, `dashboard/_headers`, `dashboard/_routes.json`, `dashboard/robots.txt`, `dashboard/.well-known/security.txt`
  - Verification: `node --test tests/test_edge_function.mjs` passes (`GREEN`)

### Checkpoint 4 (Phase 4 Done)
- [x] OWASP perimeter rules enforced: `_routes.json` isolates static assets, zero external origins in CSP (`5 passed`)

## Phase 5: Clean Linear-Style 7-Part Dashboard (`dashboard/`)
- [x] **Task 5.1 (S):** Generate `dashboard/data/latest.sample.json` + author `dashboard/index.html` semantic Parts 1–7 markup
- [x] **Task 5.2 (M):** Author `dashboard/style.css` (`MASTER.md` tokens, dark/light system theme, 44px targets, mobile stacked probe cards, reduced motion)
- [x] **Task 5.3 (M):** Author `dashboard/app.js` (safe DOM building, 30s relative clock, 5m polling, expandable Last 10 rows, lazy Part 7 Chart.js behind `>= 48` probe gate, `24h/7d/all` toggle, offline fallback banner)

### Checkpoint 5 (Phase 5 Done)
- [x] Zero inline scripts/styles, zero `innerHTML` on untrusted strings, Chart.js vendored cleanly (`222,343` bytes)

## Phase 6: Final Verification & Production Launch Prep
- [x] **Task 6.1 (S):** Update `README.md` with Cloudflare Pages steps + run full offline QA (`ruff`, `mypy`, `pytest --cov`, `pip-audit`, `node --test` incl. CSP/DOM-ID checks; Chrome remote debugging skipped because `DevToolsActivePort` not active)
- [x] **Task 6.2 (S):** Final git status, ECC doctor, and rerunner doctor secret scan check before push & Neon/Cloudflare wiring
