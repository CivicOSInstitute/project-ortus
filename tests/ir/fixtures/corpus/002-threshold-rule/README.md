# Fixture 002: Threshold Rule

**Scenario:** Business license fee schedule based on revenue thresholds
**Legal text:** Tiered fee structure with two revenue bands.

## What this tests

- Multiple threshold elements in a single provision
- `>` operator mapping (greater_than)
- `between` operator mapping
- Obligation elements → accept verdict path with fee amounts
- Multiple rules from a single provision
- No ambiguity
- Full element coverage expected

## Expected transformation

- 1 main rule with conditions from thresholds + obligations
- rule_type: "threshold_evaluation"
- Both threshold bands represented as conditions
- All 7 verification checks should pass
