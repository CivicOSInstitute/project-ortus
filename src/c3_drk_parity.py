"""
K3 — C3 / DRK Schema Parity Checker.

Compares field-level expectations between:
  - c3_decision.schema.json  (C3→DRK bridge output contract)
  - drk_verdict.schema.json  (DRK kernel verdict contract)

Produces a structured parity report identifying:
  1. Intentionally documented divergences (acceptable gaps)
  2. Undocumented structural differences (potential parity risks)
  3. Enum superset/subset relationships
  4. Required-field coverage differences

This utility is advisory and non-breaking. It does not mutate schemas,
throw errors, or gate any pipeline. It exists to make parity assumptions
explicit and auditable.

Canonical invocation (module-style — preferred):
  python -m c3_drk_parity [--verbose]
  python -m c3_drk_parity --schemas-root /path/to/schemas [--verbose]

Script-style invocation (also supported):
  python src/c3_drk_parity.py [--verbose]
  python src/c3_drk_parity.py --schemas-root /path/to/schemas [--verbose]

Python API:
  from c3_drk_parity import check_parity, ParityReport
  report = check_parity()                          # auto-resolves schemas root
  report = check_parity(schemas_root=Path("/..."))  # explicit schemas root

Exit codes:
  0  PASS  — all gaps are intentional, no action needed
  1  WARN  — undocumented differences present; review recommended
  2  ALERT — critical structural mismatch; immediate review required

Run tests:
  pytest tests/test_c3_drk_parity.py -v
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------


@dataclass
class EnumDivergence:
    """A named enum that differs between the two schemas."""
    field: str
    c3_values: list[str | None]
    drk_values: list[str]
    kind: str = ""   # "superset_null" | "required_difference" | "critical" | "undocumented"
    note: str = ""


@dataclass
class RequiredFieldGap:
    """A field present in one schema's required list but not the other."""
    field: str
    in_c3_required: bool
    in_drk_required: bool
    note: str


@dataclass
class TypeDivergence:
    """A field whose JSON Schema type differs between the schemas."""
    field: str
    c3_type: Any
    drk_type: Any
    note: str
    kind: str = "type_structure"  # used in gap-key and CLI display


@dataclass
class PropertyGap:
    """A property present in one schema but absent in the other."""
    field: str
    present_in: str  # "c3" | "drk" | "both"
    note: str
    kind: str = ""   # filled when used as intentional gap


@dataclass
class ParityReport:
    """
    Advisory parity report for c3_decision ↔ drk_verdict schemas.

    Attributes
    ----------
    c3_schema_id : str
    c3_version : str
    drk_schema_id : str
    drk_version : str
    intentional_gaps : list of explicitly documented, acceptable divergences
    parity_risks : list of undocumented structural differences that may need review
    all_fields_covered : bool — True when every c3 field has a counterpart in drk
    status : "PASS" | "WARN" | "ALERT"
        PASS : schemas are functionally compatible via null-coalescence in adapt_to_drk()
        WARN  : minor undocumented differences present (review recommended)
        ALERT : structural mismatch that could cause runtime rejection
    summary : str
    """

    c3_schema_id: str = ""
    c3_version: str = ""
    drk_schema_id: str = ""
    drk_version: str = ""
    intentional_gaps: list = field(default_factory=list)
    parity_risks: list = field(default_factory=list)
    all_fields_covered: bool = True
    status: str = "PASS"
    summary: str = ""

    # Deterministic flags
    _deterministic_fields: tuple = field(default_factory=lambda: (
        "c3_schema_id", "c3_version", "drk_schema_id", "drk_version",
        "status", "all_fields_covered"
    ), repr=False, compare=False)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ParityReport):
            return False
        if self.status != other.status:
            return False
        if self.all_fields_covered != other.all_fields_covered:
            return False
        if len(self.intentional_gaps) != len(other.intentional_gaps):
            return False
        if len(self.parity_risks) != len(other.parity_risks):
            return False
        # Compare by (field, kind) sets for deterministic ordering across all gap types
        def _gap_key(g):
            kind_or_type = getattr(g, "kind", "") or str(getattr(g, "c3_type", ""))  # c3_type may be a list
            return (g.field, kind_or_type, getattr(g, "present_in", ""))

        self_gaps = {_gap_key(g) for g in self.intentional_gaps}
        other_gaps = {_gap_key(g) for g in other.intentional_gaps}
        if self_gaps != other_gaps:
            return False
        self_risks = {r.field for r in self.parity_risks}
        other_risks = {r.field for r in other.parity_risks}
        return self_risks == other_risks

    def to_dict(self) -> dict[str, Any]:
        def _gap_dict(g):
            return {
                "field": g.field,
                "kind": getattr(g, "kind", "") or getattr(g, "c3_type", ""),
                "note": g.note,
            }

        return {
            "c3_schema_id": self.c3_schema_id,
            "c3_version": self.c3_version,
            "drk_schema_id": self.drk_schema_id,
            "drk_version": self.drk_version,
            "intentional_gaps": [_gap_dict(g) for g in self.intentional_gaps],
            "parity_risks": [
                {"field": r.field, "note": r.note}
                for r in self.parity_risks
            ],
            "all_fields_covered": self.all_fields_covered,
            "status": self.status,
            "summary": self.summary,
        }


# ---------------------------------------------------------------------------
# Intentionally documented divergences (K3 Lane C baseline)
# ---------------------------------------------------------------------------

# These are known, documented gaps that adapt_to_drk() null-coalescence resolves.
# They are NOT parity risks — they are the defined compatibility interface.
INTENTIONAL_GAPS: list[dict[str, str]] = [
    {
        "field": "drk_version",
        "kind": "required_difference",
        "note": "c3_decision marks drk_version required; drk_verdict marks it optional. "
                "adapt_to_drk() always provides it, so no runtime gap.",
    },
    {
        "field": "severity",
        "kind": "superset_null",
        "note": "c3_decision allows null; drk_verdict requires non-null. "
                "adapt_to_drk() always infers severity from taxonomy, null never reaches DRK.",
    },
    {
        "field": "category",
        "kind": "superset_null",
        "note": "c3_decision allows null; drk_verdict requires non-null enum. "
                "adapt_to_drk() always infers category from taxonomy.",
    },
    {
        "field": "remediation_hint",
        "kind": "superset_null",
        "note": "c3_decision allows null; drk_verdict requires string. "
                "adapt_to_drk() always populates from taxonomy primary code.",
    },
    {
        "field": "reason_codes",
        "kind": "type_structure",
        "note": "c3_decision uses simple array; drk_verdict uses anyOf (empty allowed for accept, "
                "non-empty required for reject/needs_review). adapt_to_drk() always emits non-empty "
                "for reject/needs_review; empty list only for accept (valid in both).",
    },
    {
        "field": "review_id",
        "kind": "pattern_difference",
        "note": "c3_decision allows any non-empty string; drk_verdict requires "
                "^[a-zA-Z0-9_-]{8,64}$. adapt_to_drk() review_ids are generated to "
                "satisfy the DRK pattern.",
    },
]


# ---------------------------------------------------------------------------
# Core checker
# ---------------------------------------------------------------------------

def _load_schema(name: str, root: Path) -> dict[str, Any]:
    path = root / f"{name}.schema.json"
    if not path.exists():
        raise FileNotFoundError(f"Schema not found: {path}")
    with open(path) as f:
        return json.load(f)


def check_parity(
    schemas_root: Path | None = None,
    c3_name: str = "c3_decision",
    drk_name: str = "drk_verdict",
) -> ParityReport:
    """
    Compare c3_decision.schema.json against drk_verdict.schema.json.

    Parameters
    ----------
    schemas_root : Path, optional
        Path to the ortus/schemas/ directory. Resolved automatically if omitted.
    c3_name : str
        Schema filename stem for the C3 output schema (default: c3_decision).
    drk_name : str
        Schema filename stem for the DRK verdict schema (default: drk_verdict).

    Returns
    -------
    ParityReport
        Advisory parity report. Status is PASS when all gaps are intentional;
        WARN when undocumented minor differences exist; ALERT for structural
        mismatches that could cause runtime rejection.
    """
    if schemas_root is None:
        schemas_root = Path(__file__).resolve().parents[1] / "schemas"

    c3_schema = _load_schema(c3_name, schemas_root)
    drk_schema = _load_schema(drk_name, schemas_root)

    c3_id = c3_schema.get("$id", c3_name)
    c3_version = c3_schema.get("version", "unknown")
    drk_id = drk_schema.get("$id", drk_name)
    drk_version = drk_schema.get("version", "unknown")

    c3_props = c3_schema.get("properties", {})
    drk_props = drk_schema.get("properties", {})
    c3_required = set(c3_schema.get("required", []))
    drk_required = set(drk_schema.get("required", []))

    intentional: list[EnumDivergence] = []
    risks: list = []

    # 1. Required-field coverage
    c3_only_required = c3_required - drk_required
    drk_only_required = drk_required - c3_required
    for field in sorted(c3_only_required):
        intentional.append(EnumDivergence(
            field=field,
            c3_values=[field],
            drk_values=[],
            kind="required_difference",
            note=_find_intentional_note(field, "required_difference")
                 or f"Required in c3_decision but not in drk_verdict. adapt_to_drk() always provides it.",
        ))
    for field in sorted(drk_only_required):
        intentional.append(EnumDivergence(
            field=field,
            c3_values=[],
            drk_values=[field],
            kind="drk_extra_required",
            note=_find_intentional_note(field, "drk_extra_required")
                 or f"Required in drk_verdict but not explicitly required in c3_decision. "
                    f"adapt_to_drk() output always includes this field.",
        ))

    # 2. Property presence gaps
    all_fields = set(c3_props.keys()) | set(drk_props.keys())
    for field in sorted(all_fields):
        c3_has = field in c3_props
        drk_has = field in drk_props
        if c3_has and not drk_has:
            risks.append(PropertyGap(
                field=field,
                present_in="c3",
                note=f"Field present in c3_decision but absent from drk_verdict. "
                     f"Extra fields are rejected by additionalProperties:false in drk_verdict.",
            ))
        elif drk_has and not c3_has:
            risks.append(PropertyGap(
                field=field,
                present_in="drk",
                note=f"Field present in drk_verdict but absent from c3_decision. "
                     f"adapt_to_drk() does not emit this field; it must be optional in DRK.",
            ))

    # 3. Type divergences (only report when not already covered by intentional gaps)
    for field in sorted(all_fields):
        if field not in c3_props or field not in drk_props:
            continue
        # Skip type divergence check for fields that ARE intentional gaps (handled elsewhere)
        # Exclude remediation_hint: it's in INTENTIONAL_GAPS but step 4 (enum superset)
        # doesn't handle type-only divergences — step 3 handles it explicitly below
        is_known_gap = any(
            g["field"] == field and g["kind"] in ("superset_null", "type_structure")
            for g in INTENTIONAL_GAPS
        ) and field != "remediation_hint"
        if is_known_gap:
            continue  # known gap; skip type divergence check
        # remediation_hint: nullable in c3, non-null string in drk
        if field == "remediation_hint":
            intentional.append(TypeDivergence(
                field=field,
                c3_type=["string", "null"],
                drk_type="string",
                note="c3_decision allows null; drk_verdict requires string. "
                     "adapt_to_drk() always populates from taxonomy primary code.",
            ))
            continue  # skip type divergence check below
        # review_id: c3 allows any non-empty string; drk requires pattern
        if field == "review_id":
            intentional.append(PropertyGap(
                field=field,
                present_in="both",
                kind="pattern_difference",
                note="c3_decision allows any non-empty string; drk_verdict requires "
                     "^[a-zA-Z0-9_-]{8,64}$. adapt_to_drk() review_ids satisfy the DRK pattern.",
            ))
            continue  # skip type divergence check below

        # For all other fields, check for undocumented type divergence

        c3_type = c3_props[field].get("type")
        drk_type = drk_props[field].get("type")

        # Normalize: both might be arrays of types (nullable case)
        def normalize(t):
            if isinstance(t, list):
                return tuple(sorted(t))
            return t

        if normalize(c3_type) != normalize(drk_type):
            note = (
                f"c3_decision type={c3_type!r}, drk_verdict type={drk_type!r}. "
                f"Not an intentional gap — review required."
            )
            # Check if this is an acceptable type widening
            c3_t = c3_type if not isinstance(c3_type, list) else c3_type
            drk_t = drk_type if not isinstance(drk_type, list) else drk_type
            if c3_t == "string" and drk_t == "string":
                continue  # both string, fine
            risks.append(TypeDivergence(
                field=field,
                c3_type=c3_type,
                drk_type=drk_type,
                note=note,
            ))

    # 4. Enum superset checks for severity and category
    for field in ("severity", "category"):
        if field not in c3_props or field not in drk_props:
            continue
        c3_enum = c3_props[field].get("enum", [])
        drk_enum = drk_props[field].get("enum", [])

        c3_set = set(c3_enum)
        drk_set = set(drk_enum)

        if drk_set.issubset(c3_set) and drk_set <= c3_set:
            kind = "superset_null"
            note = _find_intentional_note(field, kind) or (
                f"c3_decision allows {c3_set!r}; drk_verdict requires {drk_set!r}. "
                f"c3 superset includes null which is acceptable."
            )
            intentional.append(EnumDivergence(
                field=field,
                c3_values=list(c3_set),
                drk_values=list(drk_set),
                kind=kind,
                note=note,
            ))
        elif c3_enum == drk_enum:
            pass  # identical enum, no gap
        else:
            risks.append(EnumDivergence(
                field=field,
                c3_values=list(c3_set),
                drk_values=list(drk_set),
                kind="undocumented",
                note=f"Enum values differ and not in intentional gap list.",
            ))

    # 5. status enum must be identical
    for field in ("status",):
        if field not in c3_props or field not in drk_props:
            continue
        c3_enum = set(c3_props[field].get("enum", []))
        drk_enum = set(drk_props[field].get("enum", []))
        if c3_enum != drk_enum:
            risks.append(EnumDivergence(
                field=field,
                c3_values=list(c3_enum),
                drk_values=list(drk_enum),
                kind="critical",
                note=f"status enum must be identical in both schemas. "
                     f"c3={c3_enum}, drk={drk_enum}.",
            ))

    # 6. reason_codes structure: c3 is simple array; drk is anyOf (documented gap)
    for field in ("reason_codes",):
        if field not in c3_props or field not in drk_props:
            continue
        c3_type = c3_props[field].get("type")
        drk_any_of = drk_props[field].get("anyOf")
        if c3_type == "array" and drk_any_of is not None:
            intentional.append(TypeDivergence(
                field=field,
                c3_type="array",
                drk_type="anyOf (array variants)",
                note="c3_decision uses simple array; drk_verdict uses anyOf (empty-ok for "
                     "accept, non-empty required for reject/needs_review). "
                     "adapt_to_drk() never emits empty for reject/needs_review.",
            ))
        else:
            c3_pattern = c3_props[field].get("items", {}).get("pattern")
            drk_pattern = None
            if drk_any_of:
                for variant in drk_any_of:
                    if variant.get("type") == "array":
                        drk_pattern = variant.get("items", {}).get("pattern")
                        break
            if c3_pattern != drk_pattern:
                risks.append(PropertyGap(
                    field=field,
                    present_in="mismatch",
                    note=f"reason_codes pattern differs: c3={c3_pattern!r}, drk={drk_pattern!r}.",
                ))

    # Determine overall status
    has_alert = any(
        isinstance(r, EnumDivergence) and r.kind == "critical"
        for r in risks
    )
    has_undocumented = any(
        isinstance(r, EnumDivergence) and r.kind == "undocumented"
        for r in risks
    )

    if has_alert:
        status = "ALERT"
        summary = "Critical structural mismatch detected between c3_decision and drk_verdict schemas."
    elif risks:
        status = "WARN"
        summary = (
            f"Parity check complete: {len(intentional)} intentional gap(s), "
            f"{len(risks)} undocumented difference(s) requiring review. "
            f"Run with --verbose for full field-level diff."
        )
    else:
        status = "PASS"
        summary = (
            f"Parity check PASS: c3_decision ({c3_version}) and drk_verdict ({drk_version}) "
            f"are functionally compatible. All gaps are documented and resolved by "
            f"adapt_to_drk() null-coalescence."
        )

    all_fields_covered = len(risks) == 0

    return ParityReport(
        c3_schema_id=c3_id,
        c3_version=c3_version,
        drk_schema_id=drk_id,
        drk_version=drk_version,
        intentional_gaps=intentional,
        parity_risks=risks,
        all_fields_covered=all_fields_covered,
        status=status,
        summary=summary,
    )


def _find_intentional_note(field: str, kind: str) -> str | None:
    for gap in INTENTIONAL_GAPS:
        if gap["field"] == field and gap["kind"] == kind:
            return gap["note"]
    return None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="K3 parity checker: c3_decision ↔ drk_verdict schema compatibility"
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true",
        help="Print detailed per-field divergence notes"
    )
    parser.add_argument(
        "--schemas-root",
        type=Path,
        default=None,
        help="Path to ortus/schemas/ directory"
    )
    args = parser.parse_args()

    report = check_parity(schemas_root=args.schemas_root)

    print(f"=== K3 Parity Report ===")
    print(f"c3_decision : {report.c3_schema_id} (v{report.c3_version})")
    print(f"drk_verdict : {report.drk_schema_id} (v{report.drk_version})")
    print(f"Status      : {report.status}")
    print()

    if report.intentional_gaps:
        print(f"Intentional gaps ({len(report.intentional_gaps)}) — resolved by adapt_to_drk():")
        for g in report.intentional_gaps:
            kind_tag = f"[{getattr(g, 'kind', '')}]"
            print(f"  {kind_tag} {g.field}")
            if args.verbose:
                print(f"           {g.note}")

    if report.parity_risks:
        print(f"\nParity risks ({len(report.parity_risks)}) — review required:")
        for r in report.parity_risks:
            print(f"  [{type(r).__name__}] {r.field}")
            if args.verbose:
                print(f"       {r.note}")

    print()
    print(report.summary)

    if report.status == "ALERT":
        sys.exit(2)
    elif report.status == "WARN":
        sys.exit(1)
    else:
        sys.exit(0)


if __name__ == "__main__":
    main()
