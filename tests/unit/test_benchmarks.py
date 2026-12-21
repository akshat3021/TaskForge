"""Benchmark harness contracts that do not need PostgreSQL."""

from pathlib import Path

import pytest

from benchmarks.metrics import latency_ms, peak_process_rss_bytes, summarize_trials
from benchmarks.run import BenchmarkError, parse_args, require_target

URL = "postgresql+psycopg://taskforge:test@127.0.0.1:5432/taskforge_bench"


def test_nearest_rank_percentiles() -> None:
    values = [i / 1000 for i in range(100, 0, -1)]
    assert latency_ms(values) == {
        "count": 100,
        "mean_ms": 50.5,
        "p50_ms": 50.0,
        "p95_ms": 95.0,
        "p99_ms": 99.0,
        "max_ms": 100.0,
    }


def test_single_sample() -> None:
    assert latency_ms([0.25])["p99_ms"] == 250


@pytest.mark.parametrize("values", [[], [-1], [float("inf")], [float("nan")]])
def test_invalid_latency_samples(values: list[float]) -> None:
    with pytest.raises(ValueError):
        latency_ms(values)


@pytest.mark.parametrize(
    "url",
    [
        URL.replace("taskforge_bench", "taskforge"),
        URL.replace("taskforge_bench", "taskforge_test"),
        URL.replace("127.0.0.1", "192.0.2.1"),
        URL.replace("+psycopg", ""),
        URL + "?application_name=bench",
    ],
)
def test_unsafe_benchmark_targets_rejected(url: str) -> None:
    with pytest.raises(BenchmarkError):
        require_target(url, [])


def test_benchmark_target_must_be_distinct_from_configured_databases() -> None:
    require_target(URL, [URL.replace("taskforge_bench", "taskforge")])
    with pytest.raises(BenchmarkError):
        require_target(URL, [URL.replace("127.0.0.1", "localhost")])


@pytest.mark.parametrize(
    "options",
    [
        ["--jobs", "501"],
        ["--jobs", "0"],
        ["--repeats", "0"],
        ["--concurrency", "9"],
        ["--workers", "1", "1"],
        ["--workers", "5"],
    ],
)
def test_cli_caps_run_size(tmp_path: Path, options: list[str]) -> None:
    with pytest.raises(SystemExit):
        parse_args(["--output", str(tmp_path / "report.json"), *options])


def test_no_report_overwrite(tmp_path: Path) -> None:
    output = tmp_path / "report.json"
    output.write_text("existing")
    with pytest.raises(SystemExit):
        parse_args(["--output", str(output)])
    assert output.read_text() == "existing"


def test_defaults_and_small_smoke(tmp_path: Path) -> None:
    args = parse_args(["--output", str(tmp_path / "report.json")])
    assert (args.jobs, args.repeats, args.concurrency, args.workers) == (60, 3, 4, [1, 2, 4])
    assert (
        parse_args(["--output", str(tmp_path / "smoke.json"), "--jobs", "5", "--repeats", "1"]).jobs
        == 5
    )


def test_peak_rss_sample_has_valid_units() -> None:
    peak = peak_process_rss_bytes()
    assert peak is None or peak > 0


def test_summary_keeps_profiles_separate_and_uses_medians() -> None:
    submissions = [
        {
            "kind": "submission",
            "clients": 1,
            "jobs_per_second": speed,
            "latency": {"p50_ms": 10, "p95_ms": 20, "p99_ms": 30},
        }
        for speed in (5, 20, 10)
    ]
    drain = {"kind": "drain", "workers": 1, "jobs_per_second": 15}
    first, second = summarize_trials([*submissions, drain])
    assert first["median_jobs_per_second"] == 10
    assert first["min_jobs_per_second"] == 5
    assert first["max_jobs_per_second"] == 20
    assert first["median_trial_latency_ms"]["p99_ms"] == 30
    assert second["median_jobs_per_second"] == 15
