"""Reproducible local benchmark; requires a dedicated, explicitly marked PostgreSQL DB."""

import argparse
import asyncio
import hashlib
import json
import multiprocessing as mp
import os
import platform
import subprocess
import sys
import time
from datetime import UTC, datetime
from multiprocessing.connection import Connection as PipeConnection
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, make_url, select, text
from sqlalchemy.orm import sessionmaker

from benchmarks.metrics import latency_ms, peak_process_rss_bytes, summarize_trials
from taskforge.core.api_keys import create_project, issue_key
from taskforge.core.config import Settings
from taskforge.core.logging import configure_logging
from taskforge.db.engine import SCHEMA_REVISION, create_database_engine, current_schema_revision
from taskforge.db.models import Job, JobAttempt, JobEvent, Worker
from taskforge.main import create_app
from taskforge.worker import runner

ROOT = Path(__file__).resolve().parents[1]
DATABASE_NAME = "taskforge_bench"
MARKER = "taskforge:disposable-benchmark"
LOCK_ID = 874930421
HOST = "http://127.0.0.1"
BODY = {"task_type": "math.sum", "payload": {"values": [10, 20, 30, 40]}, "max_attempts": 1}


class BenchmarkError(ValueError):
    """Controlled diagnostic, safe to display."""


def require_target(raw: str, protected: list[str]) -> None:
    """Reject dangerous target names and non-loopback addresses before connecting."""
    url = make_url(raw)
    if (
        url.drivername != "postgresql+psycopg"
        or url.host not in {"127.0.0.1", "localhost", "::1"}
        or url.database != DATABASE_NAME
        or url.query
    ):
        raise BenchmarkError("benchmark requires a loopback taskforge_bench PostgreSQL URL")
    if any(make_url(other).database == DATABASE_NAME for other in protected):
        raise BenchmarkError(
            "benchmark database must differ from configured application and test DBs"
        )


def settings_for_benchmark() -> Settings:
    raw = os.environ.get("TASKFORGE_BENCH_DATABASE_URL")
    if not raw:
        raise BenchmarkError("TASKFORGE_BENCH_DATABASE_URL is required")
    app = Settings(_env_file=ROOT / ".env").database_url
    protected = [
        value
        for value in (
            app.get_secret_value() if app else None,
            os.environ.get("TASKFORGE_TEST_DATABASE_URL"),
        )
        if value
    ]
    require_target(raw, protected)
    return Settings(
        _env_file=None,
        database_url=raw,
        environment="test",
        log_level="WARNING",
        enabled_tasks=frozenset({"math.sum"}),
        api_auth_required=True,
        operator_token=None,
        api_requests_per_minute=100_000,
        api_local_requests_per_minute=100_000,
        api_local_max_in_flight=32,
        api_max_active_jobs=1000,
        api_body_timeout_seconds=10,
        db_pool_size=4,
        db_max_overflow=4,
        db_pool_timeout_seconds=15,
        db_lock_timeout_ms=5000,
        db_statement_timeout_ms=10_000,
        db_connect_timeout_seconds=3,
        worker_lease_seconds=30,
        worker_renew_interval_seconds=5,
        worker_poll_min_seconds=0.5,
        worker_poll_max_seconds=2,
        worker_control_statement_timeout_ms=4000,
        worker_control_join_timeout_seconds=15,
        worker_watchdog_grace_seconds=2,
        worker_recovery_interval_seconds=5,
        worker_recovery_batch_size=10,
        worker_heartbeat_interval_seconds=5,
        worker_offline_threshold_seconds=15,
    )


def require_marker(connection: Connection) -> None:
    name, marker, version = connection.execute(
        text(
            "SELECT datname, shobj_description(oid, 'pg_database'), "
            "current_setting('server_version_num')::int FROM pg_database "
            "WHERE datname = current_database()"
        )
    ).one()
    if name != DATABASE_NAME or marker != MARKER or version // 10_000 != 17:
        raise BenchmarkError("benchmark database name, marker or PostgreSQL 17 check failed")


def prepare(connection: Connection) -> str:
    require_marker(connection)
    locked = connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_ID})
    if not locked:
        raise BenchmarkError("another benchmark holds the database lock")
    others = connection.scalar(
        text(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            "AND pid <> pg_backend_pid() AND backend_type = 'client backend'"
        )
    )
    if others:
        raise BenchmarkError("benchmark database has other connected clients; close them first")
    version = connection.scalar(text("SHOW server_version"))
    connection.commit()  # Release the transaction, keep the session advisory lock.
    config = Config(ROOT / "alembic.ini")
    config.attributes["connection"] = connection
    command.upgrade(config, "head")
    connection.commit()
    return version


def reset(connection: Connection) -> None:
    """Only called with the exclusive benchmark session lock held."""
    with connection.begin():
        require_marker(connection)
        connection.execute(
            text(
                "TRUNCATE job_events, job_attempts, jobs, api_keys, workers, projects "
                "RESTART IDENTITY"
            )
        )


async def submit_jobs(
    settings: Settings, token: str, jobs: int, concurrency: int
) -> tuple[list[UUID], list[float], float, float]:
    app = create_app(settings)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
            base_url=HOST,
            headers={"Authorization": f"Bearer {token}"},
        ) as client:
            # Warm authentication, the thread pool and database connection outside timing.
            warm = await client.get("/api/v1/jobs", params={"limit": 1})
            if warm.status_code != 200:
                raise BenchmarkError(f"warmup failed: HTTP {warm.status_code}")
            queue = iter(range(jobs))

            async def lane() -> list[tuple[UUID, float]]:
                records = []
                for number in queue:
                    started = time.perf_counter()
                    response = await client.post(
                        "/api/v1/jobs", json=BODY, headers={"Idempotency-Key": f"bench-{number}"}
                    )
                    elapsed = time.perf_counter() - started
                    if response.status_code != 202:
                        raise BenchmarkError(f"submission failed: HTTP {response.status_code}")
                    records.append((UUID(response.json()["id"]), elapsed))
                return records

            started, cpu = time.perf_counter(), time.process_time()
            # TaskGroup cancels and awaits all concurrent lanes if one fails.
            async with asyncio.timeout(180):
                async with asyncio.TaskGroup() as group:
                    tasks = [group.create_task(lane()) for _ in range(concurrency)]
            elapsed, cpu_seconds = time.perf_counter() - started, time.process_time() - cpu
            records = [record for task in tasks for record in task.result()]
            return [r[0] for r in records], [r[1] for r in records], elapsed, cpu_seconds
    finally:
        app.state.engine.dispose()


def verify_submission(engine: Engine, ids: list[UUID], expected: int) -> None:
    with sessionmaker(engine)() as session:
        rows = session.execute(select(Job.id, Job.status, Job.attempt_count)).all()
        events = session.execute(select(JobEvent.job_id, JobEvent.event_type)).all()
    if (
        len(ids) != expected
        or len(set(ids)) != expected
        or set(rows) != {(job_id, "QUEUED", 0) for job_id in ids}
        or len(events) != expected
        or set(events) != {(job_id, "SUBMITTED") for job_id in ids}
    ):
        raise BenchmarkError("submission integrity check failed")


def worker_process(settings: Settings, name: str, start: Any, pipe: PipeConnection) -> None:
    """Spawned worker uses the real worker loop, not a simulated executor."""
    configure_logging("WARNING")
    ctx = runner.open_worker(settings, name)
    try:
        if not runner.start(ctx):
            raise BenchmarkError("registration failed")
        pipe.send({"ready": True})
        if not start.wait(90):
            raise BenchmarkError("worker start barrier timed out")
        cpu = time.process_time()
        runner.run_loop(ctx, exit_when_idle=True)
        runner.shutdown(ctx)
        pipe.send(
            {
                "name": name,
                "cpu_seconds": time.process_time() - cpu,
                "peak_rss_bytes": peak_process_rss_bytes(),
            }
        )
    except Exception as error:
        # Never serialize exception messages, URLs or PostgreSQL row details.
        pipe.send({"error": type(error).__name__})
        raise SystemExit(1) from None
    finally:
        runner.close_worker(ctx)
        pipe.close()


def receive(pipe: PipeConnection, deadline: float) -> dict[str, Any]:
    if not pipe.poll(max(0, deadline - time.monotonic())):
        raise BenchmarkError("worker deadline exceeded")
    result = pipe.recv()
    if "error" in result:
        raise BenchmarkError(f"worker failed: {result['error']}")
    return result


def drain(settings: Settings, workers: int) -> tuple[float, list[dict[str, Any]]]:
    context = mp.get_context("spawn")
    start = context.Event()
    children = []
    try:
        registration_deadline = time.monotonic() + 90
        for index in range(workers):
            parent, child = context.Pipe(duplex=False)
            process = context.Process(
                target=worker_process, args=(settings, f"bench-{index + 1}", start, child)
            )
            try:
                process.start()
            except BaseException:
                parent.close()
                raise
            finally:
                child.close()
            children.append((process, parent))
        for _, pipe in children:
            if receive(pipe, registration_deadline) != {"ready": True}:
                raise BenchmarkError("unexpected worker registration message")
        began = time.perf_counter()
        deadline = time.monotonic() + 180
        start.set()
        results = [receive(pipe, deadline) for _, pipe in children]
        for process, _ in children:
            process.join(max(0, deadline - time.monotonic()))
            if process.exitcode != 0:
                raise BenchmarkError("worker did not exit cleanly")
        return time.perf_counter() - began, results
    finally:
        for process, pipe in children:
            if process.is_alive():
                process.kill()
            process.join(10)
            pipe.close()
            process.close()


def verify_drain(
    engine: Engine, ids: list[UUID], workers: int
) -> tuple[dict[str, int], dict[str, float | int], dict[str, float | int]]:
    with sessionmaker(engine)() as session:
        jobs = list(session.scalars(select(Job)))
        attempts = list(session.scalars(select(JobAttempt)))
        events = session.execute(select(JobEvent.job_id, JobEvent.event_type)).all()
        fleet = list(session.scalars(select(Worker)))
    if (
        len(jobs) != len(ids)
        or {job.id for job in jobs} != set(ids)
        or any(
            job.status != "SUCCEEDED"
            or job.attempt_count != 1
            or job.result != {"sum": 100}
            or job.completed_at is None
            or any((job.worker_id, job.lease_token, job.lease_expires_at, job.attempt_deadline_at))
            for job in jobs
        )
        or len(attempts) != len(ids)
        or {a.job_id for a in attempts} != set(ids)
        or any(
            a.outcome != "SUCCEEDED" or a.finished_at is None or a.attempt_number != 1
            for a in attempts
        )
        or len(events) != 3 * len(ids)
        or set(events)
        != {(job_id, event) for job_id in ids for event in ("SUBMITTED", "CLAIMED", "SUCCEEDED")}
        or len(fleet) != workers
        or any(worker.shutdown_state != "STOPPED" for worker in fleet)
    ):
        raise BenchmarkError("drain integrity check failed")
    counts = {worker.name: 0 for worker in fleet}
    names = {worker.id: worker.name for worker in fleet}
    for attempt in attempts:
        counts[names[attempt.worker_id]] += 1
    durations = [(a.finished_at - a.started_at).total_seconds() for a in attempts]
    available = {job.id: job.available_at for job in jobs}
    waits = [(a.started_at - available[a.job_id]).total_seconds() for a in attempts]
    return counts, latency_ms(durations), latency_ms(waits)


def trial(
    engine: Engine,
    connection: Connection,
    settings: Settings,
    jobs: int,
    concurrency: int,
    workers: int | None,
) -> dict[str, Any]:
    reset(connection)
    sessions = sessionmaker(engine)
    token = issue_key(sessions, create_project(sessions, "benchmark"))
    ids, samples, elapsed, cpu = asyncio.run(submit_jobs(settings, token, jobs, concurrency))
    verify_submission(engine, ids, jobs)
    if workers is None:
        return {
            "kind": "submission",
            "clients": concurrency,
            "jobs": jobs,
            "wall_seconds": elapsed,
            "jobs_per_second": jobs / elapsed,
            "latency": latency_ms(samples),
            "samples_ms": [round(s * 1000, 3) for s in samples],
            "process_cpu_seconds": cpu,
            "process_peak_rss_bytes": peak_process_rss_bytes(),
            "verified_jobs": jobs,
        }
    elapsed, processes = drain(settings, workers)
    counts, durations, waits = verify_drain(engine, ids, workers)
    return {
        "kind": "drain",
        "workers": workers,
        "jobs": jobs,
        "wall_seconds": elapsed,
        "jobs_per_second": jobs / elapsed,
        "attempt_duration": durations,
        "preloaded_queue_wait": waits,
        "worker_jobs": counts,
        "worker_resources": processes,
        "verified_jobs": jobs,
    }


def revision() -> dict[str, Any]:
    try:
        head = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
        dirty = bool(
            subprocess.check_output(
                ["git", "status", "--porcelain"], cwd=ROOT, stderr=subprocess.DEVNULL
            )
        )
    except (OSError, subprocess.CalledProcessError):
        head, dirty = None, None
    return {"git_head": head, "git_dirty": dirty}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=60)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--workers", type=int, nargs="+", default=[1, 2, 4])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if (
        not 5 <= args.jobs <= 500
        or not 1 <= args.repeats <= 5
        or not 2 <= args.concurrency <= 8
        or not args.workers
        or len(set(args.workers)) != len(args.workers)
        or any(not 1 <= w <= 4 for w in args.workers)
    ):
        parser.error("jobs 5-500, repeats 1-5, concurrency 2-8, distinct workers 1-4 required")
    if args.output.suffix.lower() != ".json" or args.output.exists():
        parser.error("output must be a new .json file")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    engine = None
    try:
        settings = settings_for_benchmark()
        engine = create_database_engine(settings)
        with engine.connect() as connection:
            version = prepare(connection)
            if current_schema_revision(engine) != SCHEMA_REVISION:
                raise BenchmarkError("schema revision mismatch")
            report = {
                "format_version": 1,
                "started_at_utc": datetime.now(UTC).isoformat(),
                "hardware": {
                    "platform": platform.platform(),
                    "processor": platform.processor(),
                    "logical_cpus": os.cpu_count(),
                    "python": platform.python_version(),
                    "postgresql": version,
                },
                "source": revision()
                | {"harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()},
                "workload": BODY,
                "settings": {
                    "jobs_per_trial": args.jobs,
                    "repeats": args.repeats,
                    "submission_clients": [1, args.concurrency],
                    "worker_counts": args.workers,
                    "transport": "in-process ASGI, authenticated, PostgreSQL loopback",
                    "pool_size": settings.db_pool_size,
                    "max_overflow": settings.db_max_overflow,
                    "project_and_local_rate_limits_per_minute": 100_000,
                    "api_max_active_jobs": settings.api_max_active_jobs,
                    "api_local_max_in_flight": settings.api_local_max_in_flight,
                    "db_lock_timeout_ms": settings.db_lock_timeout_ms,
                    "db_statement_timeout_ms": settings.db_statement_timeout_ms,
                    "worker_lease_seconds": settings.worker_lease_seconds,
                    "worker_renew_interval_seconds": settings.worker_renew_interval_seconds,
                    "worker_poll_seconds": [
                        settings.worker_poll_min_seconds,
                        settings.worker_poll_max_seconds,
                    ],
                    "worker_recovery_interval_seconds": settings.worker_recovery_interval_seconds,
                },
                "trials": [],
            }
            for repeat in range(1, args.repeats + 1):
                for clients, worker_count in [
                    (1, None),
                    (args.concurrency, None),
                    *((args.concurrency, count) for count in args.workers),
                ]:
                    result = trial(engine, connection, settings, args.jobs, clients, worker_count)
                    result["repeat"] = repeat
                    report["trials"].append(result)
                    label = (
                        f"drain workers={worker_count}"
                        if worker_count is not None
                        else f"submit clients={clients}"
                    )
                    print(
                        f"repeat={repeat} {label}: {result['jobs_per_second']:.2f} jobs/s "
                        f"({result['verified_jobs']} verified)",
                        flush=True,
                    )
            report["summary"] = summarize_trials(report["trials"])
            report["finished_at_utc"] = datetime.now(UTC).isoformat()
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as stream:
                json.dump(report, stream, indent=2, allow_nan=False)
                stream.write("\n")
        print(f"Report written: {args.output}")
        return 0
    except (Exception, KeyboardInterrupt) as error:
        # No raw database errors or credentials in output. A failure writes no result report.
        print(
            f"Benchmark failed ({type(error).__name__}); no complete report produced",
            file=sys.stderr,
        )
        if isinstance(error, BenchmarkError):
            print(str(error), file=sys.stderr)
        elif isinstance(error, ExceptionGroup):
            for item in error.exceptions:
                if isinstance(item, BenchmarkError):
                    print(str(item), file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            # Closing the physical connection releases the session advisory lock.
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
