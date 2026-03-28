# G2 — Stability & Regression Guard Pack

**Stage:** G2 (MiniMax lane A refill)
**Status:** Active
**Run time:** ~30–45s

---

## What This Is

The G2 guard pack is a targeted regression suite for Project Ortus after the F4 Stage 1 MVP declaration. It provides fast, scoped signal that lane saturation is intact across phases A–F.

It is not a replacement for the full test suite. It is a guard — a quick check designed to catch the most likely regressions before they compound.

---

## When to Run

Run the guard pack when:
- **After F4 declaration artifacts** ← primary trigger
- After any change to modules in lanes A–F
- Before tagging a release or merging to `main`
- After pulling a branch that touched multiple phases

Do not run the full test suite for every quick change; use this guard pack instead.

---

## What It Checks

| Guard | What it verifies |
|---|---|
| **G2-1: Module Smoke** | All 22 A–F modules import and have a basic run-call |
| **G2-2: F1 Determinism** | Identical inputs → identical verdict + evidence hashes |
| **G2-3: E4 Gate Outcomes** | Accept/reject/needs_review paths remain stable |
| **G2-4: NSF Preflight** | No forbidden files (`*.pyc`, `__pycache__`, `tmp/`) in tree |
| **G2-5: A→E Chain** | DRK pipeline verdict feeds into integration gate cleanly |

---

## Commands

```bash
# Full guard pack (default)
python3 tests/run_guard_pack.py

# Smoke tests only (fastest)
python3 tests/run_guard_pack.py --smoke

# Skip NSF preflight (faster, less thorough)
python3 tests/run_guard_pack.py --fast

# Verbose pytest output
python3 tests/run_guard_pack.py --verbose

# Run directly via pytest
PYTHONPATH=src pytest tests/test_g2_stability_guard.py -v
```

---

## Exit Codes

| Code | Meaning |
|---|---|
| `0` | All guards passed — lane saturation intact |
| `1` | One or more guards failed — review output |
| `2` | Unexpected error (missing file, import error) |

---

## Files

```
tests/test_g2_stability_guard.py   # Guard test suite
tests/run_guard_pack.py            # Single-command entrypoint
docs/G2_STABILITY_GUARD_PACK.md    # This doc
```

---

## Relationship to F4

F4 declared the system complete to MVP bar. G2 is the operational counterpart: it maintains lane saturation after F4 declaration artifacts land. Where F4 is a signed assertion about the past, G2 is a recurring check that the system has not drifted.

Run G2 after any post-F4 change. If G2 fails, fix before proceeding.

---

## Coverage Notes

The guard pack intentionally does **not** cover:
- Full test suites for each module (use `pytest tests/` for that)
- E3 ledger (known collection-time import issue; tracked separately)
- F2 scenario pack (29/31 pre-existing failures; tracked for Tranche 1)
- F3 runbook (2 pre-existing failures; out of G2 scope)

These are documented in `artifacts/F4/STAGE1_MVP_DECLARATION.md` as Known Gaps.
