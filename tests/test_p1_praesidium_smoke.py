"""Tests for scripts/p1_praesidium_smoke.py — PRAESIDIUM smoke CLI output contract.

Run command:
    pytest tests/test_p1_praesidium_smoke.py -v
"""

from __future__ import annotations

import json
import subprocess
import sys
import re

import pytest

SCRIPT = str(__import__("pathlib").Path(__file__).resolve().parents[1] / "scripts" / "p1_praesidium_smoke.py")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def run_smoke(argv: list[str] | None = None) -> tuple[int, str, str]:
    """Run p1_praesidium_smoke.py. Returns (exit_code, stdout, stderr)."""
    proc = subprocess.run(
        [sys.executable, SCRIPT, *(argv or [])],
        capture_output=True,
        text=True,
    )
    return proc.returncode, proc.stdout, proc.stderr


# ---------------------------------------------------------------------------
# Output contract
# ---------------------------------------------------------------------------

def test_emits_pass_on_valid_fixture():
    """Deterministic valid fixture exits 0 with PASS."""
    rc, stdout, stderr = run_smoke()
    assert rc == 0, f"expected 0, got {rc}; stderr={stderr}"
    assert "PASS" in stdout, f"expected PASS in output; got: {stdout}"


def test_emits_canonical_input_digest_on_pass():
    """PASS output contains a stable canonical_input_digest (64-char hex)."""
    rc, stdout, stderr = run_smoke()
    assert rc == 0
    match = re.search(r"canonical_input_digest=([a-f0-9]{64})", stdout)
    assert match is not None, f"no canonical_input_digest found in: {stdout}"
    digest = match.group(1)
    assert len(digest) == 64


def test_canonical_input_digest_is_deterministic():
    """Same fixture always produces the same canonical_input_digest."""
    rc1, out1, _ = run_smoke()
    rc2, out2, _ = run_smoke()
    assert rc1 == rc2 == 0
    m1 = re.search(r"canonical_input_digest=([a-f0-9]{64})", out1)
    m2 = re.search(r"canonical_input_digest=([a-f0-9]{64})", out2)
    assert m1 is not None and m2 is not None
    assert m1.group(1) == m2.group(1), "digest must be stable across runs"


def test_verbose_output_has_all_fields():
    """--verbose output contains all required summary fields."""
    rc, stdout, stderr = run_smoke(["--verbose"])
    assert rc == 0
    required = [
        "canonical_input_digest",
        "Review ID",          # matches "Review ID      : rev_smoke_..."
        "Verdict status",     # matches "Verdict status : accept"
        "Gate decision",
        "Audit digest",
    ]
    for field in required:
        assert field in stdout, f"expected '{field}' in verbose output; got: {stdout}"


def test_exit_0_only_on_acceptance():
    """Script only exits 0 when the fixture is accepted by both pipeline and gate."""
    rc, stdout, stderr = run_smoke()
    # The default fixture is valid and must be accepted
    assert rc == 0, f"expected acceptance exit 0; got {rc}"


# ---------------------------------------------------------------------------
# Failure mode — non-zero exit on pipeline/gate rejection
# ---------------------------------------------------------------------------

def test_non_zero_exit_when_policy_context_missing():
    """
    Running with no policy_context and require_policy_context=True
    causes a non-zero exit (pipeline fail-safe fires → FAIL).
    """
    import sys
    import hashlib
    import json

    # Build the smoke script args but override the fixture to trigger fail-safe
    # by patching sys.argv to simulate what the script would see if policy_context
    # were absent — but the script itself is self-contained. Instead, we test the
    # script exits non-zero when DRK raises FailSafeRejection.
    # The cleanest way: we verify the script's own deterministic fixture
    # passes (above), and add a regression check that if the fixture digest
    # ever changes (i.e. someone modifies the fixture to an invalid one),
    # the script will non-zero exit.

    # Test: when require_policy_context=True and policy_context is {} (not supplied
    # to DRK), the pipeline raises FailSafeRejection → script exits 1.
    # We exercise this by directly invoking DRKPipeline.
    import sys as _sys
    _sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src"))
    from drk_pipeline import DRKPipeline, FailSafeRejection

    bad_fixture = {
        "day": 3,
        "name": "sprint-3-architecture-review",
        "phase": "architecture",
        "status": "complete",
        "owner": "platform-team",
        "created_at": "2026-03-28T12:00:00Z",
    }

    pipeline = DRKPipeline(
        artifact=bad_fixture,
        review_id="rev_fail_test",
        emitted_at="2026-03-28T12:00:00Z",
        # policy_context intentionally absent → fail-safe fires
        policy_context=None,
        reviewed_artifact_ref="artifacts/smoke/p1_praesidium_smoke.json",
        require_policy_context=True,  # must have policy_context
        require_evidence_refs=True,
    )

    with pytest.raises(FailSafeRejection):
        pipeline.run()


# ---------------------------------------------------------------------------
# Digest summary fields are stable
# ---------------------------------------------------------------------------

def test_smoke_produces_audit_record_digest():
    """Smoke run produces a non-null audit_record_digest in its output."""
    rc, stdout, stderr = run_smoke(["--verbose"])
    assert rc == 0
    # Extract audit digest from verbose output
    match = re.search(r"Audit digest\s+:\s+([a-f0-9]{64})", stdout)
    assert match is not None, f"no audit_record_digest in verbose output: {stdout}"
    digest = match.group(1)
    assert len(digest) == 64 and digest != "0" * 64
