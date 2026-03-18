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


def test_build_manifest_writes_manifest_and_checksums(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    (root / "grading").mkdir(parents=True)
    (root / "grading" / "grading_summary.json").write_text('{"ok": true}\n', encoding="utf-8")

    out_manifest = root / "integrity" / "manifest.json"
    out_checksums = root / "integrity" / "checksums.sha256"

    subprocess.run(
        [
            sys.executable,
            "scripts/build_manifest.py",
            "--run-id",
            "test-run",
            "--root",
            str(root),
            "--out",
            str(out_manifest),
            "--checksums",
            str(out_checksums),
        ],
        check=True,
    )

    manifest = json.loads(out_manifest.read_text(encoding="utf-8"))
    assert manifest["run_id"] == "test-run"
    assert manifest["file_count"] == 1
    assert manifest["files"][0]["path"] == "grading/grading_summary.json"

    checksums = out_checksums.read_text(encoding="utf-8").strip()
    assert "grading/grading_summary.json" in checksums
