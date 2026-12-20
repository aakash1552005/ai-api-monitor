## Summary

Provide a concise summary of the change and the problem it solves.

Closes # (issue number if applicable)

## Type of Change

- [ ] Bug fix (non-breaking change fixing an incident or parser issue)
- [ ] Provider / model rotation (`models.yaml` update + regression cassette)
- [ ] Detector / SQL metrics enhancement
- [ ] Dashboard / Cloudflare Edge security update
- [ ] Documentation update

## Engineering Checklist

- [ ] Code passes `uv run ruff check collector detector tests` and `uv run ruff format --check collector detector tests`
- [ ] Strict typing passes (`uv run mypy collector detector`)
- [ ] All signed cassettes pass `uv run rerunner doctor tests/cassettes/*.json`
- [ ] Python test suite passes with coverage gate (`uv run pytest -v --cov=collector --cov=detector --cov-fail-under=85`)
- [ ] Cloudflare Edge Function & CSP checks pass (`node --test tests/test_edge_function.mjs`)
- [ ] Zero secrets, raw API responses, or key query strings committed
