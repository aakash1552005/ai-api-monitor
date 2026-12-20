"""Offline Postgres storage, DLQ write, and Neon cold-wake retry tests."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest

from collector.models import Outcome, ProbeRunRecord, build_probe_run_id
from collector.storage import (
    connect_neon_with_retry,
    fetch_aggregate_counters,
    fetch_recent_records,
    persist_records,
)


class _FakeCursor:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.executed: list[tuple[str, Any]] = []
        self._rows = rows or []

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, sql: str, params: Any = None) -> None:
        self.executed.append((sql, params))

    def fetchall(self) -> list[dict[str, Any]]:
        return self._rows

    def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class _FakeConn:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.cur = _FakeCursor(rows=rows)
        self.committed = False

    def cursor(self, **_kwargs: Any) -> _FakeCursor:
        return self.cur

    def commit(self) -> None:
        self.committed = True


def test_connect_neon_retries_once_on_cold_start(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0
    fake_conn = _FakeConn()

    def fake_connect(dsn: str, connect_timeout: int = 15) -> Any:
        nonlocal calls
        calls += 1
        assert connect_timeout == 15
        if calls == 1:
            raise psycopg.OperationalError("endpoint waking up")
        return fake_conn

    monkeypatch.setattr(psycopg, "connect", fake_connect)
    conn = connect_neon_with_retry("postgresql://example", connect_timeout=15)
    assert conn is fake_conn
    assert calls == 2


def test_connect_neon_raises_after_exhausting_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    def always_fail(*_args: Any, **_kwargs: Any) -> Any:
        raise psycopg.OperationalError("unreachable")

    monkeypatch.setattr(psycopg, "connect", always_fail)
    with pytest.raises(RuntimeError, match="Failed connecting to Neon Postgres"):
        connect_neon_with_retry("postgresql://example")


def test_persist_records_inserts_dlq_only_for_non_ok() -> None:
    ts = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    ok_rec = ProbeRunRecord(
        probe_run_id=build_probe_run_id(ts, "groq", "llama-3.1-8b-instant"),
        scheduled_for_utc=ts,
        observed_at_utc=ts,
        provider="groq",
        model_id="llama-3.1-8b-instant",
        outcome=Outcome.OK,
        http_status=200,
        edge_ttfb_ms=25.0,
        ttft_ms=180.0,
        total_ms=220.0,
        json_valid=True,
    )
    err_rec = ProbeRunRecord(
        probe_run_id=build_probe_run_id(ts, "openrouter", "nvidia/nemotron-3.5-lightning:free"),
        scheduled_for_utc=ts,
        observed_at_utc=ts,
        provider="openrouter",
        model_id="nvidia/nemotron-3.5-lightning:free",
        outcome=Outcome.RATE_LIMITED_429,
        http_status=429,
        retry_after_sec=60,
        edge_ttfb_ms=40.0,
        ttft_ms=None,
        total_ms=50.0,
        json_valid=False,
        schema_error="HTTP 429",
    )

    conn = _FakeConn()
    persist_records(conn, [ok_rec, err_rec])  # type: ignore[arg-type]

    assert conn.committed is True
    # 2 INSERTs into probe_runs + 1 INSERT into dlq_events (not for ok_rec)
    assert len(conn.cur.executed) == 3
    dlq_sql, dlq_params = conn.cur.executed[2]
    assert "INSERT INTO dlq_events" in dlq_sql
    assert dlq_params["outcome"] == "RATE_LIMITED_429"


def test_fetch_recent_and_counters_parse_rows() -> None:
    ts = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    row = {
        "probe_run_id": "abc123",
        "scheduled_for_utc": ts,
        "observed_at_utc": ts,
        "provider": "gemini",
        "model_id": "gemini-3.5-flash-lite",
        "resolved_model_id": "gemini-3.5-flash-lite",
        "runner_region": "github",
        "outcome": "OK",
        "http_status": 200,
        "retry_after_sec": None,
        "edge_ttfb_ms": 34.0,
        "ttft_ms": 290.0,
        "total_ms": 360.0,
        "json_valid": True,
        "schema_error": None,
        "payload_sha256": None,
    }
    records = fetch_recent_records(_FakeConn(rows=[row]), limit=10)  # type: ignore[arg-type]
    assert len(records) == 1
    assert records[0].outcome == Outcome.OK

    counters_conn = _FakeConn(rows=[{"probes_logged": 48, "days_running": 2, "problem_calls": 3}])
    counters = fetch_aggregate_counters(counters_conn, cassettes_ci_passing=2)  # type: ignore[arg-type]
    assert counters.probes_logged == 48
    assert counters.problem_calls == 3
    assert counters.cassettes_ci_passing == 2

    empty_counters = fetch_aggregate_counters(_FakeConn(rows=[]), cassettes_ci_passing=0)  # type: ignore[arg-type]
    assert empty_counters.probes_logged == 0
