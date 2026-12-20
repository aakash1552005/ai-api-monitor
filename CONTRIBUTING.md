# Contributing to AI API Monitor

Thank you for contributing to **AI API Monitor**. We welcome bug fixes, provider model rotations, reliability detector refinements, regression cassettes from real incidents, and documentation improvements.

All contributors and maintainers are expected to follow our [Code of Conduct](CODE_OF_CONDUCT.md).

---

## Development Setup

Requirements:
- **Python 3.11+** with [`uv`](https://github.com/astral-sh/uv)
- **Node.js 22+** (for Cloudflare Pages Function & CSP tests)

```bash
git clone https://github.com/aakash1552005/ai-api-monitor.git
cd ai-api-monitor

# Install runtime and dev dependencies into .venv
uv sync --all-groups
```

---

## Verification Suite

Run the exact same validation checks enforced by [CI](.github/workflows/ci.yml) before opening a pull request:

```bash
# 1. Lint & formatting (Ruff)
uv run ruff check collector detector tests
uv run ruff format --check collector detector tests

# 2. Strict static typing (Mypy)
uv run mypy collector detector

# 3. Offline cassette integrity & secret scan (Rerunner)
uv run rerunner doctor tests/cassettes/*.json

# 4. Unit + cassette replay tests with coverage gate (>= 85%)
uv run pytest -v --cov=collector --cov=detector --cov-fail-under=85

# 5. Offline snapshot dry-run check
uv run python -m collector.cli --dry-run --out-snapshot /tmp/latest.json

# 6. Cloudflare Pages Function & dashboard security tests
node --test tests/test_edge_function.mjs
```

To preview the dashboard locally with synthetic 14-day + anomaly data:

```bash
uv run python -m http.server 8765 -d dashboard
# Open http://127.0.0.1:8765/?demo=1
```

---

## Rotating Retired Models (`models.yaml`)

Free-tier providers frequently deprecate endpoints (`HTTP 404` -> `MODEL_RETIRED_404`). When updating a model in [`models.yaml`](models.yaml):
1. Update `model_id` and published list prices (`list_price_input_per_1m`, `list_price_output_per_1m`).
2. Keep total probe budget strictly `< 120` tokens per run; add `extra_body` flags (e.g., `reasoning_effort: "none"` or `reasoning.enabled: false`) when probing reasoning-capable models so `max_tokens` is not exhausted by thinking tokens.
3. Add or preserve an offline `rerunner` regression cassette covering any newly observed failure signature.

---

## Cassette Hygiene Rules

- **Never paste real API keys, cookies, or auth headers** into cassettes or test fixtures (`"replay-placeholder-key"` is always used for replay requests).
- Record new failure tapes through `AsyncCassetteTransport(..., mode="record")` and verify immediately with `uv run rerunner doctor tests/cassettes/*.json`.

---

## Pull Request Guidelines

- Follow conventional commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`, `ci:`).
- Keep changes tightly scoped, include tests for every behavioral change, and preserve statistical honesty rules documented in [`docs/methodology.md`](docs/methodology.md).
