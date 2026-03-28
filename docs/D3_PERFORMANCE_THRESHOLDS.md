# D3 — Performance & Stability Thresholds

Defines and evaluates quantitative performance and stability thresholds against D1/D2 stress run results.

## Run

```bash
# D3 evaluation against D1 stress harness (default thresholds)
PYTHONPATH=src python3 src/d3_thresholds.py --seed 42

# D3 evaluation against D2 adversarial suite
PYTHONPATH=src python3 src/d3_thresholds.py --seed 42 --harness d2

# Strict CI profile
PYTHONPATH=src python3 src/d3_thresholds.py --seed 42 --profile strict

# Relaxed profile for local dev
PYTHONPATH=src python3 src/d3_thresholds.py --seed 42 --profile relaxed
```

## Verify

```bash
# D3 threshold tests (41 tests)
PYTHONPATH=src pytest tests/test_d3_thresholds.py -v

# Full test suite (691 tests)
PYTHONPATH=src pytest tests/ -q

# NSF preflight
python3 automation/nsf_preflight.py --strict
```

## Threshold Types

### Latency (per-scenario max)
- **Default**: 500ms — most scenarios run in <50ms; 500ms allows for GC pauses and I/O variance
- **Strict**: 200ms — tighter CI gate
- **Relaxed**: 2000ms — headroom for heavily loaded systems

Measures the single slowest scenario execution in the run. Failure indicates a pathological scenario or resource starvation.

### Throughput (scenarios/second floor)
- **Default**: 50/s
- **Strict**: 100/s
- **Relaxed**: 10/s

Throughput = `scenario_count / duration_seconds`. Failure indicates the harness is running too slowly relative to its scenario count.

Note: The D1/D2 harnesses are fast (26 scenarios in ~0.002s → ~13,000/s). Default floor is deliberately conservative to avoid spurious CI failures while still catching genuine regressions.

### Stability

| Threshold | Default | Strict | Relaxed |
|-----------|---------|--------|---------|
| `max_unexpected` | 0 | 0 | 5 |
| `max_pipeline_errors` | 0 | 0 | 2 |
| `max_failsafe_rejects` | 10 | 10 | 10 |

- **`max_unexpected`**: scenarios where actual failure_class ≠ expected failure_class. Always 0 for all profiles in MVP.
- **`max_pipeline_errors`**: scenarios that raised an unexpected exception. Always 0 in MVP.
- **`max_failsafe_rejects`**: DRK fail-safe rejections (GVN001/GVN003). D1 harness intentionally exercises these; the limit allows expected scenarios through while catching regressions.

## Profiles

| Profile | Latency | Throughput | Stability |
|---------|---------|------------|-----------|
| `default` | 500ms | 50/s | 0 unexpected, 0 pipeline errors, 10 failsafe |
| `strict` | 200ms | 100/s | 0 unexpected, 0 pipeline errors, 10 failsafe |
| `relaxed` | 2000ms | 10/s | 5 unexpected, 2 pipeline errors, 10 failsafe |

## Artifact Output

D3 writes `tmp/d3_thresholds_<seed>/d3_thresholds_<timestamp>.json` containing:

```json
{
  "run_id": "abc123",
  "seed": 42,
  "profile": "default",
  "scenario_count": 26,
  "duration_seconds": 0.001,
  "overall_pass": true,
  "escalation_required": false,
  "passed_thresholds": ["per_scenario_max", "throughput_floor", "unexpected_failures", "pipeline_errors", "failsafe_rejects"],
  "failed_thresholds": [],
  "threshold_results": [
    {
      "label": "per_scenario_max",
      "type": "latency",
      "passed": true,
      "value": 500.0,
      "measured": 0.038,
      "detail": "slowest=DRK-001 (0.038ms) limit=500.0ms"
    },
    {
      "label": "throughput_floor",
      "type": "throughput",
      "passed": true,
      "value": 50.0,
      "measured": 26000.0,
      "detail": "26 scenarios in 0.001s = 26000.0/s floor=50.0/s"
    }
  ],
  "unexpected_failures": [],
  "pipeline_errors": [],
  "harness_run_id": "<id of underlying D1/D2 run>"
}
```

## Escalation

`escalation_required: true` when any threshold fails. D3 is designed to feed CI gates: a failing threshold should block merge or trigger an incident review.

## Known Gaps

1. **No per-scenario wall-clock timing in harness MVP**: `duration_ms` is not yet embedded in D1/D2 scenario results by default. D3 estimates from harness-level `duration_seconds / scenario_count` as an upper bound. True per-scenario timing requires instrumentation of `_run_drk_scenario` and `_run_sm_scenario` in the harness runners — targeted for D4.
2. **No memory/thrash guards**: D3 measures time, not memory. High-frequency repeated runs can accumulate memory pressure; this is not yet instrumented.
3. **No continuous monitoring**: D3 evaluates a single run. Drift detection (comparing across runs) is out of D3 scope.
4. **Concurrent load not measured**: True parallelism testing (threading, async stress) is D4 territory.
