#!/usr/bin/env python3
# Copyright 2026 Ortus contributors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import argparse
import json
import random
from datetime import datetime, timezone


def iso_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default=f"run-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    random.seed(7)
    traces = []
    outcomes = ["success", "success", "degraded", "failure", "success"]
    for i in range(1, 11):
        outcome = random.choice(outcomes)
        traces.append(
            {
                "trace_id": f"trace-{i:04d}",
                "scenario_id": f"scenario-{(i % 5) + 1}",
                "seed": 1000 + i,
                "outcome": outcome,
                "latency_ms": round(random.uniform(40, 380), 2),
                "resource_units": round(random.uniform(0.5, 6.5), 3),
            }
        )

    payload = {
        "run_id": args.run_id,
        "generated_at_utc": iso_now(),
        "scenario_set": "sanitized-baseline-v1",
        "traces": traces,
    }

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


if __name__ == "__main__":
    main()
