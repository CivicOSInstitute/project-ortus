"""Ensure ortus src is on the import path for tests."""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest


@pytest.fixture
def valid_artifact():
    """Schema-compliant artifact that passes all DRK pipeline stages → accept verdict.

    Satisfies artifact.schema.json (required: day, name, phase, status, owner,
    created_at). Contains no PII patterns, no placeholder text, and
    no extra fields that would violate additionalProperties:false.

    When passed to evaluate_gate with policy_context_internal and
    require_evidence_refs=True, this artifact yields an accept verdict and
    gate pass.
    """
    return {
        "day": 3,
        "name": "sprint-3-architecture-review",
        "phase": "architecture",
        "status": "complete",
        "owner": "platform-team",
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "notes": "Architecture review for K13 integration lane.",
    }
