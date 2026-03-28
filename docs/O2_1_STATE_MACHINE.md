# O2.1 — State Machine + Transition Guards

**Status:** implemented

## What

`ortus/src/state_machine.py` — a minimal, inspectable directed-graph state machine with:

- **Guarded transitions** via arbitrary callables `(from, to) → bool`
- **`TransitionRejected` error** — carries current/target state, reason, and the audit event dict
- **Audit hook** — any `Callable[[dict], None]` called on every transition attempt (accepted or rejected)
- **Terminal-state enforcement** — states with no outgoing edges always reject any transition
- **`can_transition()`** — check-before-act (no side effects)
- **`reset()`** — returns to initial state with audit event

## Run

```bash
cd ortus
python3 -m pytest tests/test_state_machine.py -v
```

## Key classes

```python
from state_machine import StateMachine, TransitionRejected

# No guards
sm = StateMachine(
    states={"draft", "review", "approved"},
    initial="draft",
    transitions={
        "draft": {"review"},
        "review": {"draft", "approved"},
        "approved": set(),  # terminal
    },
)

# With guards
sm = StateMachine(
    states={"a", "b"},
    initial="a",
    transitions={"a": {"b"}, "b": set()},
    guards={("a", "b"): lambda: some_condition()},
)

# Audit hook
audit_log = []
sm = StateMachine(..., audit_hook=lambda e: audit_log.append(e))

# Use
sm.transition("review")          # → "review" or raises TransitionRejected
sm.can_transition("published")   # → bool, no side effects
sm.is_terminal()                  # → bool
sm.reset()                        # → "draft"
```

## Audit event shape

```json
{
  "type": "transition_attempt",
  "from": "draft",
  "to": "review",
  "timestamp": "2026-03-26T11:30:00.000000+00:00",
  "outcome": "accepted"
}
```

Rejection events additionally carry `"reason": "..."`.

## Known gaps (O2.1 scope only)

- No persistent audit log (in-process list only; swap in a file/db writer via hook)
- No built-in transition history / replay
- No concurrency safety (single-threaded use)
- No integration with the broader Ortus config/lane system (stub-only at this stage)
