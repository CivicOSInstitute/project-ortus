"""
O2.1 — State machine with guarded transitions and audit hooks.

Minimal production-ready implementation:
  - Explicit state graph (states + allowed transitions)
  - Guarded transitions via callable predicates
  - Explicit TransitionRejected error
  - Lightweight in-process audit log (list of event dicts, swappable)
"""

from __future__ import annotations

import datetime
from typing import Any, Callable

# ---------------------------------------------------------------------------
# Public error
# ---------------------------------------------------------------------------


class TransitionRejected(Exception):
    """Raised when a state transition is not allowed."""

    def __init__(
        self,
        current_state: str,
        target_state: str,
        reason: str,
        audit_event: dict,
    ):
        self.current_state = current_state
        self.target_state = target_state
        self.reason = reason
        self.audit_event = audit_event
        super().__init__(
            f"Transition {current_state} → {target_state} rejected: {reason}"
        )


# ---------------------------------------------------------------------------
# Audit emitter type
# ---------------------------------------------------------------------------

AuditHook = Callable[[dict], None]  # (event,) → None


def _default_audit(event: dict) -> None:
    """Default no-op audit hook — replace via StateMachine(audit_hook=...)."""
    pass


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------


class StateMachine:
    """
    Simple directed-graph state machine.

    Parameters
    ----------
    states : set[str]
        All valid state labels.
    initial : str
        Starting state (must be in ``states``).
    transitions : dict[str, set[str]]
        Map from state → allowed next states.  States with no outgoing
        entries are terminal (no transitions permitted).
    guards : dict[tuple[str, str], Callable[[], bool]]
        Optional ``{(from_state, to_state): predicate}`` map.
        Transition is only allowed if the guard returns True *and*
        the pair exists in ``transitions``.
    audit_hook : AuditHook
        Called with an event dict on every transition attempt
        (both successful and rejected).  Defaults to a no-op.
    """

    def __init__(
        self,
        states: set[str],
        initial: str,
        transitions: dict[str, set[str]],
        guards: dict[tuple[str, str], Callable[[], bool]] | None = None,
        audit_hook: AuditHook | None = None,
    ):
        if initial not in states:
            raise ValueError(f"initial state {initial!r} not in states")
        for src, targets in transitions.items():
            if src not in states:
                raise ValueError(f"transition source {src!r} not in states")
            for tgt in targets:
                if tgt not in states:
                    raise ValueError(
                        f"transition target {tgt!r} (from {src!r}) not in states"
                    )
        for (frm, to), guard in (guards or {}).items():
            if frm not in states or to not in states:
                raise ValueError(
                    f"guard for unknown transition {frm!r}→{to!r}"
                )

        self.states = states
        self.initial = initial
        self._current = initial
        self._transitions = transitions
        self._guards = guards or {}
        self._audit_hook = audit_hook or _default_audit

    @property
    def current_state(self) -> str:
        return self._current

    def can_transition(self, target: str) -> bool:
        """Return True if a transition to ``target`` would be accepted."""
        allowed = self._transitions.get(self._current, set())
        if target not in allowed:
            return False
        guard = self._guards.get((self._current, target))
        if guard is not None and not guard():
            return False
        return True

    def transition(self, target: str) -> str:
        """
        Attempt a state transition.

        Returns
        -------
        str
            The new state (unchanged if the machine is terminal).

        Raises
        ------
        TransitionRejected
            When the transition is not in the allowed graph or a guard
            returns False.
        """
        timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
        event = {
            "type": "transition_attempt",
            "from": self._current,
            "to": target,
            "timestamp": timestamp,
        }
        allowed = self._transitions.get(self._current, set())

        if target not in allowed:
            reason = f"{target!r} not in allowed transitions from {self._current!r}"
            event["outcome"] = "rejected"
            event["reason"] = reason
            self._audit_hook(event)
            raise TransitionRejected(
                current_state=self._current,
                target_state=target,
                reason=reason,
                audit_event=event,
            )

        guard = self._guards.get((self._current, target))
        if guard is not None and not guard():
            reason = f"guard returned False for {self._current!r}→{target!r}"
            event["outcome"] = "rejected"
            event["reason"] = reason
            self._audit_hook(event)
            raise TransitionRejected(
                current_state=self._current,
                target_state=target,
                reason=reason,
                audit_event=event,
            )

        event["outcome"] = "accepted"
        self._audit_hook(event)
        self._current = target
        return self._current

    def reset(self) -> str:
        """Return to the initial state."""
        event = {
            "type": "reset",
            "from": self._current,
            "to": self.initial,
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "outcome": "accepted",
        }
        self._audit_hook(event)
        self._current = self.initial
        return self._current

    def is_terminal(self) -> bool:
        """Return True when current state has no outgoing transitions."""
        return not bool(self._transitions.get(self._current))
