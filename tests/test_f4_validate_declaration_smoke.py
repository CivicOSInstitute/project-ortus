from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = REPO_ROOT / "artifacts" / "F4" / "validate_declaration.py"


# Command: PYTHONPATH=src pytest tests/test_f4_validate_declaration_smoke.py -q

def test_f4_validate_declaration_smoke_end_to_end():
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT / "src")

    proc = subprocess.run(
        [sys.executable, str(VALIDATOR)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )

    output = f"{proc.stdout}\n{proc.stderr}"

    assert proc.returncode == 0, output
    assert "F4 Stage 1 MVP Declaration" in output
    assert "RESULT: ✅ DECLARATION COMPLETE" in output
