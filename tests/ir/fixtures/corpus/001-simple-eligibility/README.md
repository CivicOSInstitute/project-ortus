# Fixture 001: Simple Eligibility

**Scenario:** Senior citizen property tax exemption
**Legal text:** "Residents aged 65 or older with annual income below $40,000 are eligible for a property tax exemption."

## What this tests

- Single provision with two eligibility conditions (age >= 65, income < 40000)
- Eligibility condition element → Rule IR condition with operator mapping
- Threshold element → numeric comparison condition
- Entitlement element → accept verdict path
- No ambiguity → no needs_review path expected
- Standard priority (10)
- Full element coverage expected (all elements referenced)

## Expected transformation

- 1 main rule with 2 conditions
- rule_type: "eligibility_determination"
- verdict_logic.on_all_met.verdict: "accept"
- verdict_logic.on_any_failed.verdict: "reject"
- verdict_logic.on_ambiguous.verdict: "needs_review"
- All 7 verification checks should pass
