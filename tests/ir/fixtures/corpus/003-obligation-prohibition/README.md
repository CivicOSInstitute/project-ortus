# Fixture 003: Obligation + Prohibition

**Scenario:** Zoning permit with environmental protection — obligation AND prohibition in same provision
**Legal text:** "Property owners within 200 feet of a protected wetland area shall obtain an environmental impact assessment... Construction is prohibited within 50 feet of the wetland boundary."

## What this tests

- Mixed obligation + prohibition in a single provision
- Prohibition overrides accept path → reject when conditions met (construction prohibited)
- Prohibition inverted → accept when conditions NOT met (too far to prohibit)
- Eligibility condition + obligation + prohibition element types
- Boolean value in condition expression
- Compliance check rule type

## Expected transformation

- 1 main rule with all 3 elements
- rule_type: "compliance_check" (due to prohibition presence)
- Prohibition inverts verdict logic: on_all_met = reject
- All 7 verification checks should pass
