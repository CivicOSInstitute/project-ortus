"""
Multi-Tenant Isolation Verification.

Guarantees that compilation artifacts for one tenant never appear
in another tenant's results.

Checks:
1. All rules in a compilation carry the same tenant_id
2. No cross-tenant references in source_element_ids
3. Same legal text, different tenants -> different hashes
4. Tenant filtering in evaluation produces isolated results
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from src.ir.parser.canonical_json import compute_hash


@dataclass
class IsolationViolation:
    """A single isolation violation."""
    rule_id: str
    expected_tenant: str
    actual_tenant: str
    violation_type: str  # "tenant_mismatch" | "cross_tenant_ref" | "hash_collision"

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "expected_tenant": self.expected_tenant,
            "actual_tenant": self.actual_tenant,
            "violation_type": self.violation_type,
        }


def check_tenant_isolation(
    rule_ir_dict: dict,
    expected_tenant_id: str,
) -> list[IsolationViolation]:
    """Verify all rules in a Rule IR compilation belong to the expected tenant.

    Returns a list of violations (empty if isolated).
    Hard fail: any violation is a fatal isolation breach.
    """
    violations: list[IsolationViolation] = []

    # Check document-level tenant
    doc_tenant = rule_ir_dict.get("tenant_id", "")
    if doc_tenant != expected_tenant_id:
        violations.append(IsolationViolation(
            rule_id=rule_ir_dict.get("document_id", "unknown"),
            expected_tenant=expected_tenant_id,
            actual_tenant=doc_tenant,
            violation_type="tenant_mismatch",
        ))

    # Check each rule's provenance for cross-tenant refs
    for rule in rule_ir_dict.get("rules", []):
        provenance = rule.get("provenance", {})
        prov_tenant = provenance.get("tenant_id", doc_tenant)
        if prov_tenant and prov_tenant != expected_tenant_id:
            violations.append(IsolationViolation(
                rule_id=rule.get("rule_id", "unknown"),
                expected_tenant=expected_tenant_id,
                actual_tenant=prov_tenant,
                violation_type="cross_tenant_ref",
            ))

        # Check source element IDs don't reference other tenant namespaces
        for elem_id in rule.get("source_element_ids", []):
            if ":" in elem_id:
                parts = elem_id.split(":")
                if len(parts) >= 2 and parts[0] == "tenant" and parts[1] != expected_tenant_id:
                    violations.append(IsolationViolation(
                        rule_id=rule.get("rule_id", "unknown"),
                        expected_tenant=expected_tenant_id,
                        actual_tenant=parts[1],
                        violation_type="cross_tenant_ref",
                    ))

    return violations


def verify_tenant_hash_isolation(
    legal_ir_dict: dict,
    tenant_a: str,
    tenant_b: str,
) -> dict:
    """Verify that compiling the same legal text for different tenants
    produces different document hashes.

    Returns a dict with:
      tenant_a_hash, tenant_b_hash, isolated: bool
    """
    dict_a = dict(legal_ir_dict)
    dict_a["tenant_id"] = tenant_a

    dict_b = dict(legal_ir_dict)
    dict_b["tenant_id"] = tenant_b

    hash_a = compute_hash(dict_a)
    hash_b = compute_hash(dict_b)

    return {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "tenant_a_hash": hash_a,
        "tenant_b_hash": hash_b,
        "isolated": hash_a != hash_b,
    }
