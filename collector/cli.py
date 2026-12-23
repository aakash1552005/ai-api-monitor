"""CLI entrypoint for running hourly AI API probes and rebuilding latest.json."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx

from collector.config import load_config
from collector.models import Outcome, ProbeRunRecord, build_probe_run_id
from collector.probe import probe_provider, resolve_runner_region
from collector.storage import (
    build_snapshot_from_records,
    connect_neon_with_retry,
    fetch_aggregate_counters,
    fetch_recent_records,
    persist_records,
)

ProviderName = Literal["gemini", "groq", "openrouter"]


def _count_cassettes(cassettes_dir: Path) -> int:
    if not cassettes_dir.exists():
        return 0
    return sum(1 for p in cassettes_dir.glob("*.json"))


async def run_collection(
    config_path: Path,
    out_snapshot: Path,
    artifacts_dir: Path | None,
    cassettes_dir: Path,
    skip_db: bool,
    dry_run: bool,
) -> int:
    """Execute one probe round across configured providers and write latest.json."""
    cfg = load_config(config_path)
    scheduled_for = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    region = resolve_runner_region()
    records: list[ProbeRunRecord] = []

    if dry_run:
        now = datetime.now(UTC)
        for prov_key, prov_cfg in cfg.providers.items():
            records.append(
                ProbeRunRecord(
                    probe_run_id=build_probe_run_id(scheduled_for, prov_key, prov_cfg.model_id),
                    scheduled_for_utc=scheduled_for,
                    observed_at_utc=now,
                    provider=prov_key,
                    model_id=prov_cfg.model_id,
                    resolved_model_id=prov_cfg.model_id,
                    runner_region=region,
                    outcome=Outcome.OK,
                    http_status=200,
                    edge_ttfb_ms=32.0,
                    ttft_ms=195.0,
                    total_ms=260.0,
                    json_valid=True,
                )
            )
    else:
        async with httpx.AsyncClient(http2=True) as client:
            tasks = []
            for prov_key, prov_cfg in cfg.providers.items():
                api_key = os.getenv(prov_cfg.env_key, "")
                if not api_key:
                    raise RuntimeError(
                        f"Missing required environment variable {prov_cfg.env_key} for {prov_key}"
                    )
                tasks.append(
                    probe_provider(
                        client=client,
                        provider=prov_key,
                        cfg=prov_cfg,
                        settings=cfg.probe,
                        api_key=api_key,
                        scheduled_for_utc=scheduled_for,
                        runner_region=region,
                        artifact_dir=artifacts_dir,
                    )
                )
            records = list(await asyncio.gather(*tasks))

    cassettes_count = _count_cassettes(cassettes_dir)
    dsn = os.getenv("DATABASE_URL", "")
    if not skip_db and not dry_run:
        if not dsn:
            raise RuntimeError(
                "Missing required environment variable DATABASE_URL "
                "(pass --skip-db to run without Postgres)."
            )
        with connect_neon_with_retry(dsn, connect_timeout=15) as conn:
            persist_records(conn, records)
            recent = fetch_recent_records(conn, limit=720)
            counters = fetch_aggregate_counters(conn, cassettes_ci_passing=cassettes_count)
    else:
        recent = records
        counters = None

    snapshot = build_snapshot_from_records(
        records_desc=recent,
        providers_cfg=cfg.providers,
        generated_at=datetime.now(UTC),
        counters_override=counters,
        cassettes_ci_passing=cassettes_count,
        featured_ready=Path("dashboard/data/featured.json").exists(),
        vantage_point=f"GitHub Actions runner ({region})",
        cassettes_dir=cassettes_dir,
    )

    out_snapshot.parent.mkdir(parents=True, exist_ok=True)
    out_snapshot.write_text(
        json.dumps(snapshot.model_dump(mode="json"), indent=2),
        encoding="utf-8",
    )
    print(
        f"Collected {len(records)} probes; wrote snapshot -> {out_snapshot} "
        f"(outcomes: {[r.outcome.value for r in records]})"
    )
    return 0


def main() -> int:
    """Parse CLI arguments and run collector."""
    parser = argparse.ArgumentParser(description="AI API Monitor hourly probe runner")
    parser.add_argument("--config", type=Path, default=Path("models.yaml"))
    parser.add_argument("--out-snapshot", type=Path, default=Path("data/latest.json"))
    parser.add_argument("--artifacts-dir", type=Path, default=Path("failure_artifacts"))
    parser.add_argument("--cassettes-dir", type=Path, default=Path("tests/cassettes"))
    parser.add_argument("--skip-db", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    return asyncio.run(
        run_collection(
            config_path=args.config,
            out_snapshot=args.out_snapshot,
            artifacts_dir=args.artifacts_dir,
            cassettes_dir=args.cassettes_dir,
            skip_db=args.skip_db,
            dry_run=args.dry_run,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
