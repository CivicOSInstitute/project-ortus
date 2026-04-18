"""
Tests for permit workflow state machine.
"""

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from src.permits.models.permit import (
    ApplicantInfo, DecisionReason, PermitApplication, PermitDetails,
    PermitStatus, PermitType, PropertyInfo,
)
from src.permits.workflow.engine import (
    InvalidTransition, MissingRationale, PermitWorkflow, TRANSITIONS,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def applicant():
    return ApplicantInfo(
        applicant_id="citizen-001", full_name="Jane Smith",
        address="123 Main St", municipality_id="springfield-il",
    )


@pytest.fixture
def property_info():
    return PropertyInfo(parcel_id="parcel-456", address="123 Main St")


@pytest.fixture
def fence_details():
    return PermitDetails(
        permit_type=PermitType.FENCE,
        description="6ft cedar fence",
        fence_height_ft=6.0,
        fence_material="cedar",
        fence_location="rear",
    )


@pytest.fixture
def new_app(applicant, property_info, fence_details):
    return PermitApplication.create_new(
        PermitType.FENCE, applicant, property_info, fence_details, "springfield-il",
    )


def _submit(app):
    return PermitWorkflow.submit_for_review(app, "staff-001")


# ===========================================================================
# Workflow Tests
# ===========================================================================

class TestTransitions:
    """Valid and invalid state transitions."""

    def test_new_to_in_review(self, new_app):
        updated = PermitWorkflow.submit_for_review(new_app)
        assert updated.status == PermitStatus.IN_REVIEW

    def test_in_review_to_needs_info(self, new_app):
        reviewed = _submit(new_app)
        updated = PermitWorkflow.request_info(reviewed, "staff-001", "Need site plan")
        assert updated.status == PermitStatus.NEEDS_INFO

    def test_needs_info_back_to_in_review(self, new_app):
        reviewed = _submit(new_app)
        needs_info = PermitWorkflow.request_info(reviewed, "staff-001", "Need site plan")
        resubmitted = PermitWorkflow.resubmit(needs_info)
        assert resubmitted.status == PermitStatus.IN_REVIEW

    def test_in_review_to_approved(self, new_app):
        reviewed = _submit(new_app)
        approved = PermitWorkflow.approve(reviewed, "staff-001", "All requirements met")
        assert approved.status == PermitStatus.APPROVED
        assert approved.decision is not None
        assert approved.decision.decision == PermitStatus.APPROVED

    def test_in_review_to_denied(self, new_app):
        reviewed = _submit(new_app)
        denied = PermitWorkflow.deny(reviewed, "staff-001", "Exceeds height limit")
        assert denied.status == PermitStatus.DENIED
        assert denied.decision is not None
        assert denied.decision.decision == PermitStatus.DENIED

    def test_approved_to_closed(self, new_app):
        reviewed = _submit(new_app)
        approved = PermitWorkflow.approve(reviewed, "staff-001", "OK")
        closed = PermitWorkflow.close(approved, "staff-001")
        assert closed.status == PermitStatus.CLOSED

    def test_denied_to_closed(self, new_app):
        reviewed = _submit(new_app)
        denied = PermitWorkflow.deny(reviewed, "staff-001", "Not compliant")
        closed = PermitWorkflow.close(denied, "staff-001")
        assert closed.status == PermitStatus.CLOSED


class TestInvalidTransitions:
    """Invalid transitions must raise InvalidTransition."""

    def test_new_cannot_approve(self, new_app):
        with pytest.raises(InvalidTransition):
            PermitWorkflow.approve(new_app, "staff-001", "Too early")

    def test_new_cannot_deny(self, new_app):
        with pytest.raises(InvalidTransition):
            PermitWorkflow.deny(new_app, "staff-001", "Too early")

    def test_new_cannot_close(self, new_app):
        with pytest.raises(InvalidTransition):
            PermitWorkflow.close(new_app, "staff-001")

    def test_closed_is_terminal(self, new_app):
        reviewed = _submit(new_app)
        approved = PermitWorkflow.approve(reviewed, "staff-001", "OK")
        closed = PermitWorkflow.close(approved, "staff-001")
        with pytest.raises(InvalidTransition):
            PermitWorkflow.submit_for_review(closed)

    def test_needs_info_cannot_approve(self, new_app):
        reviewed = _submit(new_app)
        needs_info = PermitWorkflow.request_info(reviewed, "staff-001", "Need info")
        with pytest.raises(InvalidTransition):
            PermitWorkflow.approve(needs_info, "staff-001", "Nope")


class TestDecisionRequirements:
    """Approval and denial require rationale."""

    def test_approve_requires_rationale(self, new_app):
        reviewed = _submit(new_app)
        with pytest.raises(MissingRationale):
            PermitWorkflow.approve(reviewed, "staff-001", "")

    def test_approve_requires_non_whitespace_rationale(self, new_app):
        reviewed = _submit(new_app)
        with pytest.raises(MissingRationale):
            PermitWorkflow.approve(reviewed, "staff-001", "   ")

    def test_deny_requires_rationale(self, new_app):
        reviewed = _submit(new_app)
        with pytest.raises(MissingRationale):
            PermitWorkflow.deny(reviewed, "staff-001", "")


class TestAuditTrail:
    """Every transition produces an immutable CaseEvent."""

    def test_submit_creates_event(self, new_app):
        updated = _submit(new_app)
        assert len(updated.events) == 2
        assert updated.events[1].details["from"] == "new"
        assert updated.events[1].details["to"] == "in_review"

    def test_full_lifecycle_events(self, new_app):
        app = _submit(new_app)
        app = PermitWorkflow.approve(app, "staff-001", "Meets requirements")
        app = PermitWorkflow.close(app, "staff-001")
        assert len(app.events) == 4  # new → in_review → approved → closed

    def test_events_preserve_actor(self, new_app):
        updated = _submit(new_app)
        assert updated.events[1].actor == "staff-001"

    def test_request_info_preserves_note(self, new_app):
        reviewed = _submit(new_app)
        updated = PermitWorkflow.request_info(reviewed, "staff-001", "Need site plan")
        assert "site plan" in updated.events[-1].details["note"]

    def test_add_note_does_not_change_status(self, new_app):
        noted = PermitWorkflow.add_note(new_app, "staff-001", "Checking zoning")
        assert noted.status == PermitStatus.NEW
        assert len(noted.events) == 2
        assert noted.events[1].event_type == "note"


class TestDecisionObject:
    """Decision objects carry full audit info."""

    def test_approve_creates_decision(self, new_app):
        reviewed = _submit(new_app)
        approved = PermitWorkflow.approve(
            reviewed, "staff-001", "Meets all requirements",
            conditions=["Must maintain 3ft setback"],
        )
        assert approved.decision is not None
        assert approved.decision.decision_id.startswith("dec:")
        assert approved.decision.decided_by == "staff-001"
        assert approved.decision.reason == DecisionReason.COMPLIANT
        assert len(approved.decision.conditions) == 1

    def test_deny_creates_decision(self, new_app):
        reviewed = _submit(new_app)
        denied = PermitWorkflow.deny(
            reviewed, "staff-001", "Height exceeds 6ft limit",
            reason=DecisionReason.NON_COMPLIANT,
        )
        assert denied.decision is not None
        assert denied.decision.reason == DecisionReason.NON_COMPLIANT

    def test_decision_carries_ir_precheck(self, new_app):
        new_app.ir_evaluation = {"verdict": "pass", "checks": []}
        reviewed = _submit(new_app)
        reviewed.ir_evaluation = new_app.ir_evaluation
        approved = PermitWorkflow.approve(reviewed, "staff-001", "OK")
        assert approved.decision.ir_precheck_result == {"verdict": "pass", "checks": []}


class TestValidTransitionsAPI:
    """get_valid_transitions returns correct options."""

    def test_new_can_review_only(self):
        transitions = PermitWorkflow.get_valid_transitions(PermitStatus.NEW)
        assert transitions == [PermitStatus.IN_REVIEW]

    def test_in_review_has_three_options(self):
        transitions = PermitWorkflow.get_valid_transitions(PermitStatus.IN_REVIEW)
        assert set(transitions) == {PermitStatus.NEEDS_INFO, PermitStatus.APPROVED, PermitStatus.DENIED}

    def test_closed_has_no_transitions(self):
        transitions = PermitWorkflow.get_valid_transitions(PermitStatus.CLOSED)
        assert transitions == []
