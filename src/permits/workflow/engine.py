"""
Permit Workflow Engine — State machine for permit case transitions.

Workflow: New → InReview → NeedsInfo → Approved/Denied → Closed

Rules:
  - All transitions explicit and validated
  - No silent auto-approval (human-in-the-loop)
  - Every transition produces a CaseEvent (immutable audit trail)
  - Only valid transitions allowed (see TRANSITIONS dict)
  - Staff must provide rationale on approval/denial
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import replace
from typing import Callable, Optional

from src.permits.models.permit import (
    CaseEvent, DecisionReason, PermitApplication, PermitDecision, PermitStatus,
    _deterministic_id,
)
from src.permits.webhooks.dispatcher import get_dispatcher

logger = logging.getLogger(__name__)


def _dispatch_event(
    application: PermitApplication,
    event_type: str,
    data: dict,
) -> None:
    """Fire a webhook event off the permit workflow, swallowing all errors.

    Webhook delivery must never block or fail the permit workflow: a broken
    municipal endpoint cannot prevent a staff member from approving a case.
    Errors are logged, never raised.
    """
    if not application.municipality_id:
        return
    try:
        get_dispatcher().dispatch(application.municipality_id, event_type, data)
    except Exception as exc:  # pragma: no cover — defensive catch-all
        logger.warning(
            "ortus.workflow.webhook_dispatch_failed case=%s event=%s err=%s",
            application.case_id, event_type, exc,
        )

# Deterministic epoch default; production startup should call set_workflow_clock
# with a real clock (e.g. lambda: datetime.utcnow().isoformat() + "Z").
_EPOCH = "2024-01-01T00:00:00.000000Z"


def _default_workflow_clock() -> str:
    return _EPOCH


_workflow_clock: Callable[[], str] = _default_workflow_clock


def set_workflow_clock(clock: Optional[Callable[[], str]]) -> None:
    """Override the workflow timestamp clock. Pass None to restore the default."""
    global _workflow_clock
    _workflow_clock = clock if clock is not None else _default_workflow_clock


def reset_workflow_clock() -> None:
    global _workflow_clock
    _workflow_clock = _default_workflow_clock


# ---------------------------------------------------------------------------
# Transition table — explicitly defined, no implicit paths
# ---------------------------------------------------------------------------

TRANSITIONS: dict[PermitStatus, list[PermitStatus]] = {
    PermitStatus.NEW: [PermitStatus.IN_REVIEW],
    PermitStatus.IN_REVIEW: [PermitStatus.NEEDS_INFO, PermitStatus.APPROVED, PermitStatus.DENIED],
    PermitStatus.NEEDS_INFO: [PermitStatus.IN_REVIEW],  # applicant resubmits
    PermitStatus.APPROVED: [PermitStatus.CLOSED],
    PermitStatus.DENIED: [PermitStatus.CLOSED],
    PermitStatus.CLOSED: [],  # terminal state
}


class InvalidTransition(Exception):
    """Raised when an invalid state transition is attempted."""
    pass


class MissingRationale(Exception):
    """Raised when a decision lacks required rationale."""
    pass


class PermitWorkflow:
    """State machine for permit case lifecycle."""

    @staticmethod
    def validate_transition(current: PermitStatus, target: PermitStatus) -> bool:
        """Check if a transition is valid."""
        return target in TRANSITIONS.get(current, [])

    @staticmethod
    def get_valid_transitions(status: PermitStatus) -> list[PermitStatus]:
        """Return all valid next states from current status."""
        return list(TRANSITIONS.get(status, []))

    @staticmethod
    def transition(
        application: PermitApplication,
        target_status: PermitStatus,
        actor: str,
        note: str = "",
    ) -> PermitApplication:
        """Execute a state transition and return a new PermitApplication.

        Produces an immutable CaseEvent for the audit trail.
        Does NOT mutate the original application.
        """
        if not PermitWorkflow.validate_transition(application.status, target_status):
            raise InvalidTransition(
                f"Cannot transition from {application.status.value} to {target_status.value}. "
                f"Valid transitions: {[s.value for s in TRANSITIONS.get(application.status, [])]}"
            )

        now = _workflow_clock()
        event = CaseEvent(
            event_id=_deterministic_id("evt", {
                "case": application.case_id,
                "seq": len(application.events),
            }),
            case_id=application.case_id,
            event_type="status_change",
            actor=actor,
            timestamp=now,
            details={
                "from": application.status.value,
                "to": target_status.value,
                "note": note,
            },
        )

        # Return new application with updated state (immutable pattern)
        updated = replace(
            application,
            status=target_status,
            updated_at=now,
            events=application.events + [event],
        )
        _dispatch_event(updated, "status_change", event.to_dict())
        return updated

    @staticmethod
    def submit_for_review(
        application: PermitApplication,
        actor: str = "",
    ) -> PermitApplication:
        """Move from NEW to IN_REVIEW."""
        return PermitWorkflow.transition(
            application, PermitStatus.IN_REVIEW,
            actor=actor or application.applicant.applicant_id,
            note="Application submitted for review",
        )

    @staticmethod
    def request_info(
        application: PermitApplication,
        staff_id: str,
        info_requested: str,
    ) -> PermitApplication:
        """Move from IN_REVIEW to NEEDS_INFO."""
        return PermitWorkflow.transition(
            application, PermitStatus.NEEDS_INFO,
            actor=staff_id,
            note=info_requested,
        )

    @staticmethod
    def resubmit(
        application: PermitApplication,
        actor: str = "",
    ) -> PermitApplication:
        """Move from NEEDS_INFO back to IN_REVIEW."""
        return PermitWorkflow.transition(
            application, PermitStatus.IN_REVIEW,
            actor=actor or application.applicant.applicant_id,
            note="Information provided, resubmitted for review",
        )

    @staticmethod
    def approve(
        application: PermitApplication,
        staff_id: str,
        rationale: str,
        reason: DecisionReason = DecisionReason.COMPLIANT,
        conditions: list | None = None,
    ) -> PermitApplication:
        """Approve a permit application. Requires rationale."""
        if not rationale.strip():
            raise MissingRationale("Approval requires a non-empty rationale")

        ir_eval = application.ir_evaluation or {}
        decision = PermitDecision(
            decision_id=_deterministic_id("dec", {
                "case": application.case_id,
                "action": "approve",
            }),
            case_id=application.case_id,
            decision=PermitStatus.APPROVED,
            reason=reason,
            rationale=rationale,
            conditions=conditions or [],
            decided_by=staff_id,
            decided_at=_workflow_clock(),
            ir_precheck_result=application.ir_evaluation,
            rule_ir_id=ir_eval.get("rule_ir_id", ""),
            rule_ir_hash=ir_eval.get("rule_ir_hash", ""),
            legal_ir_hash=ir_eval.get("legal_ir_hash", ""),
            rule_verdicts=ir_eval.get("rule_verdicts", []),
        )

        app = PermitWorkflow.transition(
            application, PermitStatus.APPROVED,
            actor=staff_id,
            note=f"Approved: {rationale}",
        )
        final = replace(app, decision=decision)
        _dispatch_event(final, "decision", decision.to_dict())
        return final

    @staticmethod
    def deny(
        application: PermitApplication,
        staff_id: str,
        rationale: str,
        reason: DecisionReason = DecisionReason.NON_COMPLIANT,
    ) -> PermitApplication:
        """Deny a permit application. Requires rationale."""
        if not rationale.strip():
            raise MissingRationale("Denial requires a non-empty rationale")

        ir_eval = application.ir_evaluation or {}
        decision = PermitDecision(
            decision_id=_deterministic_id("dec", {
                "case": application.case_id,
                "action": "deny",
            }),
            case_id=application.case_id,
            decision=PermitStatus.DENIED,
            reason=reason,
            rationale=rationale,
            conditions=[],
            decided_by=staff_id,
            decided_at=_workflow_clock(),
            ir_precheck_result=application.ir_evaluation,
            rule_ir_id=ir_eval.get("rule_ir_id", ""),
            rule_ir_hash=ir_eval.get("rule_ir_hash", ""),
            legal_ir_hash=ir_eval.get("legal_ir_hash", ""),
            rule_verdicts=ir_eval.get("rule_verdicts", []),
        )

        app = PermitWorkflow.transition(
            application, PermitStatus.DENIED,
            actor=staff_id,
            note=f"Denied: {rationale}",
        )
        final = replace(app, decision=decision)
        _dispatch_event(final, "decision", decision.to_dict())
        return final

    @staticmethod
    def close(
        application: PermitApplication,
        staff_id: str,
    ) -> PermitApplication:
        """Close a permit case (terminal state)."""
        return PermitWorkflow.transition(
            application, PermitStatus.CLOSED,
            actor=staff_id,
            note="Case closed",
        )

    @staticmethod
    def add_note(
        application: PermitApplication,
        actor: str,
        note: str,
    ) -> PermitApplication:
        """Add a note without changing status. Produces a CaseEvent."""
        event = CaseEvent(
            event_id=_deterministic_id("evt", {
                "case": application.case_id,
                "seq": len(application.events),
            }),
            case_id=application.case_id,
            event_type="note",
            actor=actor,
            timestamp=_workflow_clock(),
            details={"note": note},
        )
        return replace(
            application,
            events=application.events + [event],
        )
