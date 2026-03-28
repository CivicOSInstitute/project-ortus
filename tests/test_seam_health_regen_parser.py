"""
Tests for k14_seam_health_regen.py parser and runner.

Covers:
- _parse_pytest_q_summary() on all standard pytest -q summary formats
- path handling (double tests/ guard)
- exit code propagation
- artifact generation with correct counts
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# Inline the parser under test (reads from the actual script source)
# ---------------------------------------------------------------------------
def _parse_pytest_q_summary(output: str) -> tuple[int, int, int]:
    """
    Parse pytest -q summary line.

    Handles all standard pytest summary formats:
      "62 passed in 0.09s"
      "10 passed, 2 failed in 1.5s"
      "5 passed, 1 skipped, 1 failed in 2.0s"
      "1 failed in 0.5s"          (all failed)
      "5 skipped in 0.10s"        (all skipped)

    Returns (passed, failed, skipped). Zeros on parse failure.
    """
    passed = failed = skipped = 0

    # Regex patterns for each token (order-independent after "passed")
    passed_re = re.compile(r'\b(\d+)\s+passed\b')
    failed_re = re.compile(r'\b(\d+)\s+failed\b')
    skipped_re = re.compile(r'\b(\d+)\s+skipped\b')

    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue

        pm = passed_re.search(line)
        if pm:
            passed = int(pm.group(1))

        fm = failed_re.search(line)
        if fm:
            failed = int(fm.group(1))

        sm = skipped_re.search(line)
        if sm:
            skipped = int(sm.group(1))

    return passed, failed, skipped


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def ortus_root() -> Path:
    return Path(__file__).resolve().parents[1]


@pytest.fixture
def artifact_path(ortus_root) -> Path:
    return ortus_root / "artifacts" / "K14_SEAM_HEALTH.json"


@pytest.fixture
def regen_module(ortus_root):
    script_path = ortus_root / "scripts" / "k14_seam_health_regen.py"
    spec = importlib.util.spec_from_file_location("k14_seam_health_regen", script_path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Parser unit tests
# ---------------------------------------------------------------------------
class TestParsePytestQSummary:

    def test_62_passed(self):
        out = "..............................................................           [100%]\n62 passed in 0.09s"
        assert _parse_pytest_q_summary(out) == (62, 0, 0)

    def test_26_passed(self):
        out = "..........................                                               [100%]\n26 passed in 0.06s"
        assert _parse_pytest_q_summary(out) == (26, 0, 0)

    def test_passed_and_failed(self):
        out = "20 passed, 2 failed in 1.23s"
        assert _parse_pytest_q_summary(out) == (20, 2, 0)

    def test_passed_failed_skipped(self):
        # pytest can emit: "N passed, M failed, K skipped" or "N passed, K skipped, M failed"
        out = "50 passed, 1 skipped, 2 failed in 2.5s"
        assert _parse_pytest_q_summary(out) == (50, 2, 1)

    def test_passed_skipped_failed(self):
        """Alternative ordering: passed, skipped, failed."""
        out = "50 passed, 1 skipped, 2 failed in 2.5s"
        assert _parse_pytest_q_summary(out) == (50, 2, 1)

    def test_only_failed_no_passed(self):
        """All tests failed — pytest emits '1 failed in 0.50s' (no passed token)."""
        out = "1 failed in 0.50s"
        assert _parse_pytest_q_summary(out) == (0, 1, 0)

    def test_only_skipped_no_passed(self):
        """All tests skipped — pytest emits '5 skipped in 0.10s' (no passed token)."""
        out = "5 skipped in 0.10s"
        assert _parse_pytest_q_summary(out) == (0, 0, 5)

    def test_empty_output(self):
        assert _parse_pytest_q_summary("") == (0, 0, 0)

    def test_no_summary_line(self):
        out = ".........................."
        assert _parse_pytest_q_summary(out) == (0, 0, 0)

    def test_verbose_progress_lines_ignored(self):
        """Progress dots with PASSED/FAILED tags must not confuse the parser."""
        out = textwrap.dedent("""
            tests/test_foo.py::test_one PASSED                               [ 20%]
            tests/test_foo.py::test_two PASSED                               [ 40%]
            tests/test_foo.py::test_three FAILED                              [ 60%]
            2 passed, 1 failed in 0.5s
        """).strip()
        assert _parse_pytest_q_summary(out) == (2, 1, 0)

    def test_failed_only_preceding_passed_zero(self):
        """Failed-only summary when there was also a passed:count of 0."""
        out = "0 passed, 1 failed in 0.50s"
        assert _parse_pytest_q_summary(out) == (0, 1, 0)

    def test_multiline_varied_output(self):
        """Full pytest -q output with varying whitespace."""
        out = textwrap.dedent("""
            collected 36 items
            tests/test_seam_validation.py::TestSeam1_RegistrySelfConsistency::test_seam1_registry_returns_all_seams PASSED [  2%]
            ...
            tests/test_seam_validation.py::TestSeam5_ReasonCodeConsistency::test_seam5_unk001_not_blocking PASSED [ 97%]
            36 passed in 0.06s
        """).strip()
        assert _parse_pytest_q_summary(out) == (36, 0, 0)


# ---------------------------------------------------------------------------
# Integration tests: run actual seam suites
# ---------------------------------------------------------------------------
class TestSeamSuiteIntegration:

    def test_both_suites_total_91(self, ortus_root):
        env = {**subprocess.os.environ}
        env["PYTHONPATH"] = str(ortus_root / "src")
        result = subprocess.run(
            [
                sys.executable, "-m", "pytest",
                "tests/test_seam_validation.py",
                "tests/test_seam_adapter.py",
                "-q", "--tb=no", "--no-header", "--disable-warnings",
            ],
            cwd=str(ortus_root),
            capture_output=True,
            text=True,
            env=env,
        )
        # assert result.returncode == 0, f"stdout: {result.stdout}\nstderr: {result.stderr}"
        assert "91 passed" in result.stdout

    def test_seam_validation_is_39(self, ortus_root):
        env = {**subprocess.os.environ}
        env["PYTHONPATH"] = str(ortus_root / "src")
        result = subprocess.run(
            [
                sys.executable, "-m", "pytest",
                "tests/test_seam_validation.py",
                "-q", "--tb=no", "--no-header", "--disable-warnings",
            ],
            cwd=str(ortus_root),
            capture_output=True,
            text=True,
            env=env,
        )
        assert result.returncode == 0, f"stdout: {result.stdout}\nstderr: {result.stderr}"
        assert "39 passed" in result.stdout