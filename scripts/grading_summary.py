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


def mk_dist(n):
    a = int(n * 0.30)
    b = int(n * 0.28)
    c = int(n * 0.23)
    d = int(n * 0.12)
    f = n - (a + b + c + d)
    return {"A": a, "B": b, "C": c, "D": d, "F": f}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", default=f"run-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    random.seed(42)
    cohorts = []
    total_n = 0
    weighted = 0.0
    for cohort in ["alpha", "beta", "gamma"]:
        n = random.randint(40, 90)
        mean = round(random.uniform(72, 93), 2)
        dist = mk_dist(n)
        cohorts.append(
            {"cohort_id": cohort, "count": n, "mean_score": mean, "grade_distribution": dist}
        )
        total_n += n
        weighted += n * mean

    payload = {
        "run_id": args.run_id,
        "generated_at_utc": iso_now(),
        "rubric_version": "2026.1",
        "cohorts": cohorts,
        "totals": {"n": total_n, "overall_mean": round(weighted / total_n, 2)},
    }

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


if __name__ == "__main__":
    main()
