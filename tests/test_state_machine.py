"""
Tests for ortus.src.state_machine (O2.1).

Covers:
  - valid transitions
  - invalid / disallowed jumps
  - terminal-state behaviour
  - guard predicates
  - audit event emission
"""

import pytest

from state_machine import StateMachine, TransitionRejected


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

STATES = {"draft", "review", "approved", "published", "archived"}
TRANSITIONS = {
    "draft": {"review"},
    "review": {"draft", "approved"},
    "approved": {"published"},
    "published": {"archived"},
    "archived": set(),
}


@pytest.fixture
def sm():
    """Minimal state machine: no guards."""
    return StateMachine(
        states=STATES,
        initial="draft",
        transitions=TRANSITIONS,
    )


@pytest.fixture
def audit_log():
    """Mutable list that captures audit events."""
    return []


@pytest.fixture
def sm_with_audit(audit_log):
    return StateMachine(
        states=STATES,
        initial="draft",
        transitions=TRANSITIONS,
        audit_hook=lambda e: audit_log.append(e),
    )


# ---------------------------------------------------------------------------
# Valid transitions
# ---------------------------------------------------------------------------

def test_valid_transition(sm_with_audit, audit_log):
    sm_with_audit.transition("review")
    assert sm_with_audit.current_state == "review"
    assert len(audit_log) == 1
    assert audit_log[0]["outcome"] == "accepted"
    assert audit_log[0]["from"] == "draft"
    assert audit_log[0]["to"] == "review"


def test_valid_transition_returns_new_state(sm):
    result = sm.transition("review")
    assert result == "review"
    assert sm.current_state == "review"


def test_multi_step_valid_path(sm):
    """draft → review → approved → published → archived"""
    sm.transition("review")
    sm.transition("approved")
    sm.transition("published")
    assert sm.current_state == "published"
    assert sm.is_terminal() is False
    sm.transition("archived")
    assert sm.current_state == "archived"
    assert sm.is_terminal() is True


def test_can_transition_true_for_valid(sm):
    assert sm.can_transition("review") is True


def test_can_transition_false_for_invalid(sm):
    assert sm.can_transition("published") is False


# ---------------------------------------------------------------------------
# Invalid / disallowed jumps
# ---------------------------------------------------------------------------

def test_reject_invalid_jump(sm_with_audit, audit_log):
    with pytest.raises(TransitionRejected) as exc_info:
        sm_with_audit.transition("published")
    assert exc_info.value.current_state == "draft"
    assert exc_info.value.target_state == "published"
    assert "not in allowed transitions" in exc_info.value.reason
    # audit event was emitted for the rejection
    assert any(e["outcome"] == "rejected" for e in audit_log)


def test_reject_invalid_jump_does_not_change_state(sm):
    with pytest.raises(TransitionRejected):
        sm.transition("published")
    assert sm.current_state == "draft"


def test_reject_backward_not_in_graph(sm):
    """approved cannot go back to draft in this graph (no direct edge), so rejected."""
    sm.transition("review")
    sm.transition("approved")
    with pytest.raises(TransitionRejected):
        sm.transition("draft")  # not allowed: approved has no edge to draft
    assert sm.current_state == "approved"


def test_allow_backward_when_in_graph(sm):
    """review → draft is allowed because transitions includes it."""
    sm.transition("review")
    sm.transition("draft")
    assert sm.current_state == "draft"


# ---------------------------------------------------------------------------
# Terminal-state behaviour
# ---------------------------------------------------------------------------

def test_terminal_state_rejects_any_transition(sm_with_audit, audit_log):
    # archived is terminal (no outgoing edges)
    sm_with_audit.transition("review")
    sm_with_audit.transition("approved")
    sm_with_audit.transition("published")
    sm_with_audit.transition("archived")
    assert sm_with_audit.is_terminal() is True

    with pytest.raises(TransitionRejected) as exc_info:
        sm_with_audit.transition("draft")
    assert "not in allowed transitions" in exc_info.value.reason
    assert sm_with_audit.current_state == "archived"


def test_is_terminal_false_for_non_terminal(sm):
    assert sm.is_terminal() is False
    sm.transition("review")
    assert sm.is_terminal() is False


def test_terminal_state_accepts_no_transition(sm):
    sm.transition("review")
    sm.transition("approved")
    sm.transition("published")
    sm.transition("archived")
    assert sm.is_terminal() is True
    # multiple attempts all rejected
    for _ in range(3):
        with pytest.raises(TransitionRejected):
            sm.transition("draft")
    assert sm.current_state == "archived"


# ---------------------------------------------------------------------------
# Guard predicates
# ---------------------------------------------------------------------------

def test_guard_allows_when_true():
    guard_called = False

    def my_guard() -> bool:
        nonlocal guard_called
        guard_called = True
        return True

    sm = StateMachine(
        states={"a", "b"},
        initial="a",
        transitions={"a": {"b"}, "b": set()},
        guards={("a", "b"): my_guard},
    )
    sm.transition("b")
    assert guard_called is True
    assert sm.current_state == "b"


def test_guard_blocks_when_false():
    def my_guard() -> bool:
        return False

    sm = StateMachine(
        states={"a", "b"},
        initial="a",
        transitions={"a": {"b"}, "b": set()},
        guards={("a", "b"): my_guard},
    )
    with pytest.raises(TransitionRejected) as exc_info:
        sm.transition("b")
    assert "guard returned False" in exc_info.value.reason
    assert sm.current_state == "a"


def test_guard_not_called_for_invalid_jump():
    """Guard should only be evaluated when the transition is in the graph."""
    guard_called = False

    def my_guard() -> bool:
        nonlocal guard_called
        guard_called = True
        return True

    sm = StateMachine(
        states={"a", "b", "c"},
        initial="a",
        transitions={"a": {"c"}, "c": set()},  # no a→b in graph
        guards={("a", "b"): my_guard, ("a", "c"): my_guard},
    )
    with pytest.raises(TransitionRejected):
        sm.transition("b")  # rejected before guard evaluated
    assert guard_called is False


# ---------------------------------------------------------------------------
# Audit hook
# ---------------------------------------------------------------------------

def test_audit_events_emitted_on_rejection(audit_log):
    """Invalid attempts still emit an audit event."""
    sm = StateMachine(
        states={"x", "y"},
        initial="x",
        transitions={"x": set()},
        audit_hook=lambda e: audit_log.append(e),
    )
    with pytest.raises(TransitionRejected):
        sm.transition("y")
    assert len(audit_log) == 1
    assert audit_log[0]["outcome"] == "rejected"
    assert audit_log[0]["type"] == "transition_attempt"


def test_audit_events_collected_in_order(audit_log):
    sm = StateMachine(
        states={"s1", "s2", "s3"},
        initial="s1",
        transitions={"s1": {"s2"}, "s2": {"s3"}, "s3": set()},
        audit_hook=lambda e: audit_log.append(e),
    )
    sm.transition("s2")
    sm.transition("s3")
    with pytest.raises(TransitionRejected):
        sm.transition("s1")  # s3 cannot go anywhere
    assert [e["outcome"] for e in audit_log] == [
        "accepted", "accepted", "rejected"
    ]


# ---------------------------------------------------------------------------
# Reset
# ---------------------------------------------------------------------------

def test_reset_returns_to_initial(audit_log):
    sm = StateMachine(
        states={"a", "b"},
        initial="a",
        transitions={"a": {"b"}, "b": {"a"}},
        audit_hook=lambda e: audit_log.append(e),
    )
    sm.transition("b")
    assert sm.current_state == "b"
    sm.reset()
    assert sm.current_state == "a"
    assert any(e["type"] == "reset" and e["from"] == "b" and e["to"] == "a"
               for e in audit_log)


# ---------------------------------------------------------------------------
# Initial-state validation
# ---------------------------------------------------------------------------

def test_rejects_invalid_initial():
    with pytest.raises(ValueError, match="not in states"):
        StateMachine(states={"a", "b"}, initial="c", transitions={})


def test_rejects_guard_with_unknown_states():
    with pytest.raises(ValueError, match="unknown transition"):
        StateMachine(
            states={"a", "b"},
            initial="a",
            transitions={"a": {"b"}},
            guards={("a", "x"): lambda: True},
        )


def test_rejects_transition_source_not_in_states():
    with pytest.raises(ValueError, match="not in states"):
        StateMachine(
            states={"a", "b"},
            initial="a",
            transitions={"z": {"a"}},  # "z" not in states
        )


def test_rejects_transition_target_not_in_states():
    with pytest.raises(ValueError, match="not in states"):
        StateMachine(
            states={"a", "b"},
            initial="a",
            transitions={"a": {"z"}},  # "z" not in states
        )
