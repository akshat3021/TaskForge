"""Small, dependency-free benchmark statistics and process-resource samples."""

import math
import os
import statistics
import sys
from collections.abc import Sequence
from typing import Any


def latency_ms(samples: Sequence[float]) -> dict[str, float | int]:
    """Nearest-rank percentiles, using seconds as the input."""
    if not samples or any(not math.isfinite(x) or x < 0 for x in samples):
        raise ValueError("latencies must be finite, nonnegative and nonempty")
    ordered = sorted(samples)

    def percentile(q: float) -> float:
        return round(ordered[math.ceil(q * len(ordered)) - 1] * 1000, 3)

    return {
        "count": len(ordered),
        "mean_ms": round(math.fsum(ordered) * 1000 / len(ordered), 3),
        "p50_ms": percentile(0.50),
        "p95_ms": percentile(0.95),
        "p99_ms": percentile(0.99),
        "max_ms": percentile(1.0),
    }


def peak_process_rss_bytes() -> int | None:
    """Process-lifetime peak RSS/working set, not total machine or database memory."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("page_fault_count", wintypes.DWORD),
                ("peak_working_set", ctypes.c_size_t),
                ("working_set", ctypes.c_size_t),
                ("quota_peak_paged", ctypes.c_size_t),
                ("quota_paged", ctypes.c_size_t),
                ("quota_peak_nonpaged", ctypes.c_size_t),
                ("quota_nonpaged", ctypes.c_size_t),
                ("pagefile", ctypes.c_size_t),
                ("peak_pagefile", ctypes.c_size_t),
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(Counters),
            wintypes.DWORD,
        ]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        if psapi.GetProcessMemoryInfo(
            kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        ):
            return int(counters.peak_working_set)
        return None
    if sys.platform.startswith("linux") or sys.platform == "darwin":
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(peak if sys.platform == "darwin" else peak * 1024)
    return None


def summarize_trials(trials: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Summarize repeated runs without treating pooled latency as a single trial."""
    groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for trial in trials:
        kind = trial["kind"]
        count = trial["clients"] if kind == "submission" else trial["workers"]
        groups.setdefault((kind, count), []).append(trial)
    summary = []
    for (kind, count), runs in groups.items():
        rates = [run["jobs_per_second"] for run in runs]
        row = {
            "kind": kind,
            "clients" if kind == "submission" else "workers": count,
            "runs": len(runs),
            "median_jobs_per_second": round(statistics.median(rates), 3),
            "min_jobs_per_second": round(min(rates), 3),
            "max_jobs_per_second": round(max(rates), 3),
        }
        if kind == "submission":
            row["median_trial_latency_ms"] = {
                key: round(statistics.median(run["latency"][key] for run in runs), 3)
                for key in ("p50_ms", "p95_ms", "p99_ms")
            }
        summary.append(row)
    return summary
