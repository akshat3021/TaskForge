"""Command line: `python -m taskforge.worker --name worker-1 [--once | --exit-when-idle]`."""

import argparse
import logging
import os
import re
import signal
import sys
import threading
from types import FrameType

from pydantic import ValidationError

from taskforge.core.config import Settings
from taskforge.core.logging import configure_logging
from taskforge.jobs.registry import TASKS
from taskforge.worker import runner

logger = logging.getLogger("taskforge.worker")
_NAME = re.compile(r"[A-Za-z0-9._-]{1,100}")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m taskforge.worker", description=__doc__)
    parser.add_argument(
        "--name", default=f"worker-{os.getpid()}", help="label shown in the database"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--once", action="store_true", help="run one claim-and-execute cycle, then exit"
    )
    mode.add_argument(
        "--exit-when-idle", action="store_true", help="exit when no job is eligible right now"
    )
    args = parser.parse_args(argv)
    if not _NAME.fullmatch(args.name):
        parser.error("--name must be 1-100 characters of letters, digits, '.', '_' or '-'")
    return args


def configuration_problem(settings: Settings) -> str | None:
    """Why this process must not run, or None. Fails closed."""
    if settings.environment not in ("local", "test"):
        return "workers run only when TASKFORGE_ENVIRONMENT is 'local' or 'test'"
    if settings.database_url is None:
        return "TASKFORGE_DATABASE_URL is not set"
    if not settings.enabled_tasks:
        return "TASKFORGE_ENABLED_TASKS lists no task types"
    if unknown := settings.enabled_tasks - TASKS.keys():
        return f"TASKFORGE_ENABLED_TASKS names unknown tasks: {sorted(unknown)}"
    return None


def install_signal_handlers(ctx: runner.WorkerContext) -> None:
    """First signal: stop claiming and drain. Second: ask the running handler to stop."""

    def handle(signum: int, frame: FrameType | None) -> None:
        if ctx.stop.is_set():
            ctx.force_cancel.set()
        ctx.stop.set()

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):  # SIGBREAK exists on Windows only.
        if (number := getattr(signal, name, None)) is not None:
            signal.signal(number, handle)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        settings = Settings()
    except ValidationError as error:
        names = sorted({str(item["loc"][0]) for item in error.errors() if item["loc"]})
        print(f"Invalid configuration for: {', '.join(names) or 'settings'}", file=sys.stderr)
        return 2
    configure_logging(settings.log_level)
    if problem := configuration_problem(settings):
        logger.error("worker not started", extra={"reason": problem})
        return 2

    ctx = runner.open_worker(settings, args.name, threading.Event(), threading.Event())
    try:
        install_signal_handlers(ctx)
        if not runner.start(ctx):
            return 0
        if args.once:
            processed = runner.process_one(ctx)
            logger.info("single cycle finished", extra={"job_claimed": processed})
        else:
            runner.run_loop(ctx, exit_when_idle=args.exit_when_idle)
        runner.shutdown(ctx)
        return 0
    except runner.StartupError as error:
        logger.error("worker not started", extra={"reason": str(error)})
        return 2
    except Exception as error:  # Not a clean stop: the worker row is left ACTIVE.
        logger.error("worker failed", extra={"error_class": type(error).__name__})
        return 1
    finally:
        runner.close_worker(ctx)
