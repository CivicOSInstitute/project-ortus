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

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def run_script(script: str, out_path: Path, run_id: str = "test-run") -> dict:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [sys.executable, script, "--run-id", run_id, "--out", str(out_path)],
        check=True,
    )
    return json.loads(out_path.read_text(encoding="utf-8"))


def test_grading_summary_generates_expected_shape(tmp_path: Path) -> None:
    payload = run_script(
        "scripts/grading_summary.py", tmp_path / "grading" / "grading_summary.json"
    )
    assert payload["run_id"] == "test-run"
    assert len(payload["cohorts"]) == 3
    assert payload["totals"]["n"] > 0


def test_validation_receipts_include_three_assets(tmp_path: Path) -> None:
    payload = run_script(
        "scripts/validation_receipts.py", tmp_path / "validation" / "validation_receipts.json"
    )
    assert payload["run_id"] == "test-run"
    assert len(payload["receipts"]) == 3
    assert all(receipt["result"] == "pass" for receipt in payload["receipts"])


def test_simulation_traces_generates_ten_traces(tmp_path: Path) -> None:
    payload = run_script("scripts/simulation_traces.py", tmp_path / "simulation" / "traces.json")
    assert payload["run_id"] == "test-run"
    assert len(payload["traces"]) == 10
