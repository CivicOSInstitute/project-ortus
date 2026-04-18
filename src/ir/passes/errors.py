"""
Structured Error Codes and Input Limits for the IR Pipeline.

All errors use structured codes: E{stage}{category}{sequence}
  Stage:   I=input, T=transform, V=verify, C=compile, B=bridge
  Category: S=size, T=timeout, V=validation, I=isolation, D=determinism

Examples:
  EIS001 — Input size exceeds maximum
  EIV002 — Missing required field
  ETI003 — Cross-tenant isolation violation

Input limits:
  - Max provisions per document: 500
  - Max elements per provision: 50
  - Max conditions per element: 20
  - Max total conditions: 10,000
  - Max document size (JSON bytes): 5MB
  - Pipeline timeout: 500ms
"""

from __future__ import annotations

import time
import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------

MAX_PROVISIONS = 500
MAX_ELEMENTS_PER_PROVISION = 50
MAX_CONDITIONS_PER_ELEMENT = 20
MAX_TOTAL_CONDITIONS = 10_000
MAX_DOCUMENT_SIZE_BYTES = 5 * 1024 * 1024  # 5MB
PIPELINE_TIMEOUT_MS = 500


# ---------------------------------------------------------------------------
# Error codes
# ---------------------------------------------------------------------------

class ErrorStage(str, Enum):
    INPUT = "I"
    TRANSFORM = "T"
    VERIFY = "V"
    COMPILE = "C"
    BRIDGE = "B"


class ErrorCategory(str, Enum):
    SIZE = "S"       # Input size limits
    TIMEOUT = "T"    # Timeout guards
    VALIDATION = "V"  # Schema/structure validation
    ISOLATION = "I"   # Tenant isolation
    DETERMINISM = "D"  # Determinism violations


@dataclass(frozen=True)
class IRError:
    """Structured IR pipeline error."""
    code: str           # e.g. "EIV001"
    message: str
    stage: str          # "input" | "transform" | "verify" | "compile" | "bridge"
    severity: str       # "fatal" | "error" | "warning"
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "stage": self.stage,
            "severity": self.severity,
            "details": self.details,
        }


# ---------------------------------------------------------------------------
# Predefined error codes
# ---------------------------------------------------------------------------

# Input errors (EIS/EIV)
ERR_INPUT_TOO_LARGE = IRError("EIS001", "Input document exceeds maximum size", "input", "fatal")
ERR_TOO_MANY_PROVISIONS = IRError("EIS002", "Provision count exceeds maximum", "input", "fatal")
ERR_TOO_MANY_ELEMENTS = IRError("EIS003", "Element count per provision exceeds maximum", "input", "fatal")
ERR_TOO_MANY_CONDITIONS = IRError("EIS004", "Total condition count exceeds maximum", "input", "fatal")
ERR_MISSING_REQUIRED_FIELD = IRError("EIV001", "Missing required field", "input", "fatal")
ERR_INVALID_FIELD_TYPE = IRError("EIV002", "Invalid field type", "input", "fatal")
ERR_INVALID_OPERATOR = IRError("EIV003", "Unknown operator in condition", "input", "fatal")

# Transform errors (ETT/ETD)
ERR_TRANSFORM_TIMEOUT = IRError("ETT001", "Transformation exceeded time limit", "transform", "fatal")
ERR_TRANSFORM_FAILED = IRError("ETV001", "Transformation failed", "transform", "fatal")

# Verify errors (EVV/EVD)
ERR_VERIFY_FAILED = IRError("EVV001", "Verification check failed", "verify", "fatal")
ERR_VERIFY_BROKEN_PROVENANCE = IRError("EVV002", "Broken provenance chain", "verify", "fatal")
ERR_VERIFY_MISSING_VERDICT = IRError("EVV003", "Missing verdict in rule", "verify", "fatal")
ERR_VERIFY_ORPHAN_RULE = IRError("EVV004", "Rule with no source provision", "verify", "fatal")

# Isolation errors (ETI)
ERR_CROSS_TENANT_REF = IRError("ETI001", "Cross-tenant reference detected", "verify", "fatal")
ERR_TENANT_MISMATCH = IRError("ETI002", "Tenant ID mismatch in compilation chain", "verify", "fatal")

# Compile errors (ECV)
ERR_COMPILE_INVALID_INPUT = IRError("ECV001", "Invalid input type for compile_ir", "compile", "fatal")

# Bridge errors (EBV)
ERR_BRIDGE_INVALID_INPUT = IRError("EBV001", "Invalid input to bridge evaluation", "bridge", "error")


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------

def validate_input_limits(legal_ir_dict: dict) -> list[IRError]:
    """Validate an input Legal IR dict against size and structure limits.

    Returns a list of errors (empty if valid).
    """
    errors: list[IRError] = []

    # Size check
    doc_size = len(json.dumps(legal_ir_dict).encode("utf-8"))
    if doc_size > MAX_DOCUMENT_SIZE_BYTES:
        errors.append(IRError(
            "EIS001", f"Document size {doc_size} exceeds {MAX_DOCUMENT_SIZE_BYTES} bytes",
            "input", "fatal", {"actual_size": doc_size, "max_size": MAX_DOCUMENT_SIZE_BYTES},
        ))

    provisions = legal_ir_dict.get("provisions", [])
    if len(provisions) > MAX_PROVISIONS:
        errors.append(IRError(
            "EIS002", f"{len(provisions)} provisions exceeds maximum of {MAX_PROVISIONS}",
            "input", "fatal", {"actual": len(provisions), "max": MAX_PROVISIONS},
        ))

    total_conditions = 0
    for i, prov in enumerate(provisions):
        elements = prov.get("elements", [])
        if len(elements) > MAX_ELEMENTS_PER_PROVISION:
            errors.append(IRError(
                "EIS003",
                f"Provision {prov.get('provision_id', i)} has {len(elements)} elements, max {MAX_ELEMENTS_PER_PROVISION}",
                "input", "fatal",
                {"provision_id": prov.get("provision_id", i), "actual": len(elements), "max": MAX_ELEMENTS_PER_PROVISION},
            ))

        for elem in elements:
            conditions = elem.get("conditions", [])
            if len(conditions) > MAX_CONDITIONS_PER_ELEMENT:
                errors.append(IRError(
                    "EIS004",
                    f"Element {elem.get('element_id', '?')} has {len(conditions)} conditions, max {MAX_CONDITIONS_PER_ELEMENT}",
                    "input", "fatal",
                    {"element_id": elem.get("element_id", "?"), "actual": len(conditions), "max": MAX_CONDITIONS_PER_ELEMENT},
                ))
            total_conditions += len(conditions)

    if total_conditions > MAX_TOTAL_CONDITIONS:
        errors.append(IRError(
            "EIS004",
            f"Total {total_conditions} conditions exceeds maximum of {MAX_TOTAL_CONDITIONS}",
            "input", "fatal", {"actual": total_conditions, "max": MAX_TOTAL_CONDITIONS},
        ))

    return errors


# ---------------------------------------------------------------------------
# Timeout guard
# ---------------------------------------------------------------------------

class TimeoutGuard:
    """Context manager that raises if pipeline exceeds time limit."""

    def __init__(self, timeout_ms: int = PIPELINE_TIMEOUT_MS, label: str = "pipeline"):
        self.timeout_ms = timeout_ms
        self.label = label
        self.start_ms: float = 0
        self.elapsed_ms: float = 0

    def __enter__(self):
        self.start_ms = time.monotonic() * 1000
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.elapsed_ms = time.monotonic() * 1000 - self.start_ms
        return False

    def check(self):
        """Raise if timeout exceeded."""
        elapsed = time.monotonic() * 1000 - self.start_ms
        if elapsed > self.timeout_ms:
            raise TimeoutError(
                f"IR pipeline timeout: {self.label} exceeded {self.timeout_ms}ms "
                f"(elapsed: {elapsed:.1f}ms)"
            )

    @property
    def remaining_ms(self) -> float:
        return max(0, self.timeout_ms - (time.monotonic() * 1000 - self.start_ms))
