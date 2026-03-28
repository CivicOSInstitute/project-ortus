# Ortus MVP Go/No-Go Checklist (Hard Gate)

Status rule: MVP switch-on is blocked unless all gates pass.

## Gate 1 — Zero-red release
- [ ] Full test suite green from clean workspace context
- [ ] No ignored/waived failing suites
- [ ] Strict preflight pass

## Gate 2 — Seam lock
- [ ] `tests/test_seam_validation.py` pass
- [ ] `tests/test_seam_adapter.py` pass
- [ ] Cross-module contract checks pass (schema registry preflight)

## Gate 3 — Replay + evidence integrity
- [ ] Deterministic replay suite pass
- [ ] Evidence bundle validation pass
- [ ] Hash/integrity checks pass for current artifacts

## Gate 4 — Operational dry run
- [ ] End-to-end municipal simulation run pass
- [ ] HIL escalation path validated
- [ ] Rollback drill validated

## Promotion Decision
- GO only when all boxes are checked with evidence links.
- Any unchecked box = NO-GO.
