"""
Performance Harness for IR Pipeline.

Targets:
  - Single provision compilation: < 10ms
  - 10-provision ordinance: < 100ms
  - Full pipeline (compile + verify + bridge): < 200ms
  - 100 provisions/sec throughput
  - Pipeline total: < 500ms

Usage:
  from src.ir.passes.performance import benchmark_pipeline

  results = benchmark_pipeline(legal_ir_dict)
  print(results["summary"])
"""

from __future__ import annotations

import time
import statistics
from dataclasses import dataclass, field
from typing import Any


@dataclass
class BenchmarkResult:
    """Result of a single benchmark run."""
    name: str
    iterations: int
    mean_ms: float
    median_ms: float
    min_ms: float
    max_ms: float
    p95_ms: float
    p99_ms: float
    target_ms: float
    passed: bool
    raw_samples_ms: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "iterations": self.iterations,
            "mean_ms": round(self.mean_ms, 3),
            "median_ms": round(self.median_ms, 3),
            "min_ms": round(self.min_ms, 3),
            "max_ms": round(self.max_ms, 3),
            "p95_ms": round(self.p95_ms, 3),
            "p99_ms": round(self.p99_ms, 3),
            "target_ms": self.target_ms,
            "passed": self.passed,
        }


def _percentile(data: list[float], pct: float) -> float:
    """Calculate percentile without numpy."""
    sorted_data = sorted(data)
    idx = (len(sorted_data) - 1) * pct / 100.0
    lo = int(idx)
    hi = min(lo + 1, len(sorted_data) - 1)
    frac = idx - lo
    return sorted_data[lo] + frac * (sorted_data[hi] - sorted_data[lo])


def _run_benchmark(
    name: str,
    fn,
    iterations: int = 100,
    target_ms: float = 10.0,
    warmup: int = 5,
) -> BenchmarkResult:
    """Run a function repeatedly and measure timing."""
    # Warmup
    for _ in range(warmup):
        fn()

    samples = []
    for _ in range(iterations):
        start = time.monotonic()
        fn()
        elapsed_ms = (time.monotonic() - start) * 1000
        samples.append(elapsed_ms)

    return BenchmarkResult(
        name=name,
        iterations=iterations,
        mean_ms=statistics.mean(samples),
        median_ms=statistics.median(samples),
        min_ms=min(samples),
        max_ms=max(samples),
        p95_ms=_percentile(samples, 95),
        p99_ms=_percentile(samples, 99),
        target_ms=target_ms,
        passed=statistics.mean(samples) <= target_ms,
        raw_samples_ms=samples,
    )


def benchmark_pipeline(legal_ir_dict: dict, iterations: int = 50) -> dict:
    """Run full pipeline benchmarks on a Legal IR input.

    Returns dict with individual benchmark results + summary.
    """
    import sys
    from pathlib import Path
    repo_root = Path(__file__).resolve().parents[4]
    sys.path.insert(0, str(repo_root / "src"))

    from src.ir.schemas.legal_ir_schema import LegalIRDocument
    from src.ir.passes.legal_to_rule import LegalToRuleTransform
    from src.ir.passes.verification import VerificationEngine
    from rule_compiler import compile_ir

    legal_ir = LegalIRDocument.from_dict(legal_ir_dict)
    transform = LegalToRuleTransform()

    # Benchmark 1: Legal IR parsing
    parse_bench = _run_benchmark(
        "legal_ir_parse",
        lambda: LegalIRDocument.from_dict(legal_ir_dict),
        iterations=iterations,
        target_ms=10.0,
    )

    # Benchmark 2: Transformation (Legal IR -> Rule IR)
    transform_bench = _run_benchmark(
        "legal_to_rule_transform",
        lambda: transform.transform(legal_ir),
        iterations=iterations,
        target_ms=50.0,
    )

    # Benchmark 3: Verification
    rule_ir_result = transform.transform(legal_ir)
    verifier = VerificationEngine()
    verify_bench = _run_benchmark(
        "verification",
        lambda: verifier.verify(legal_ir, rule_ir_result.rule_ir),
        iterations=iterations,
        target_ms=20.0,
    )

    # Benchmark 4: Full pipeline (parse + transform + verify + compile_ir)
    def full_pipeline():
        doc = LegalIRDocument.from_dict(legal_ir_dict)
        result = transform.transform(doc)
        verifier.verify(doc, result.rule_ir)
        compile_ir(result.rule_ir)

    pipeline_bench = _run_benchmark(
        "full_pipeline",
        full_pipeline,
        iterations=iterations,
        target_ms=200.0,
    )

    # Benchmark 5: Throughput (provisions/sec)
    provision_count = len(legal_ir_dict.get("provisions", []))
    if provision_count > 0:
        throughput_samples = []
        for _ in range(iterations):
            start = time.monotonic()
            full_pipeline()
            elapsed_sec = time.monotonic() - start
            prov_per_sec = provision_count / elapsed_sec if elapsed_sec > 0 else float("inf")
            throughput_samples.append(prov_per_sec)

        throughput_result = {
            "name": "throughput",
            "provisions_per_sec_mean": round(statistics.mean(throughput_samples), 1),
            "provisions_per_sec_median": round(statistics.median(throughput_samples), 1),
            "target_provisions_per_sec": 100,
            "passed": statistics.median(throughput_samples) >= 100,
            "provision_count": provision_count,
        }
    else:
        throughput_result = {"name": "throughput", "passed": False, "note": "no provisions"}

    all_passed = (
        parse_bench.passed
        and transform_bench.passed
        and verify_bench.passed
        and pipeline_bench.passed
        and throughput_result.get("passed", False)
    )

    return {
        "benchmarks": {
            "parse": parse_bench.to_dict(),
            "transform": transform_bench.to_dict(),
            "verify": verify_bench.to_dict(),
            "pipeline": pipeline_bench.to_dict(),
            "throughput": throughput_result,
        },
        "summary": {
            "all_passed": all_passed,
            "total_benchmarks": 5,
            "passed_count": sum([
                parse_bench.passed, transform_bench.passed,
                verify_bench.passed, pipeline_bench.passed,
                throughput_result.get("passed", False),
            ]),
        },
    }
