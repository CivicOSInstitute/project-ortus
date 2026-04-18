"""
Trace artifact schema for IR transformation pipeline.

Every transformation step produces a trace artifact that records:
- What went in (input artifact with hash)
- What came out (output artifact with hash)
- How it got there (pass name, version, duration)
- Whether it's correct (verification result)
- How to reproduce it (replay command + input snapshot)
"""

from dataclasses import dataclass, field, asdict
from typing import Optional
import uuid
import time
import datetime

from src.ir.parser.canonical_json import compute_hash


@dataclass(frozen=True)
class ArtifactRef:
    """Reference to an IR artifact with its hash."""
    artifact_id: str
    artifact_type: str  # "interpretation" | "legal_ir" | "rule_ir" | "transformation_artifact" | "drk_result"
    hash: str
    hash_algorithm: str = "sha256"


@dataclass(frozen=True)
class TransformationInfo:
    """Details about the transformation pass that ran."""
    pass_name: str
    pass_version: str
    deterministic: bool = True
    duration_ms: int = 0


@dataclass(frozen=True)
class VerificationSummary:
    """Summary of verification checks run during transformation."""
    checks_run: int
    checks_passed: int
    checks_failed: int
    fatal_failures: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


@dataclass(frozen=True)
class ReplayInfo:
    """Information needed to reproduce this transformation."""
    replayable: bool
    replay_command: str
    input_snapshot_path: str


@dataclass(frozen=True)
class TraceArtifact:
    """Complete trace of a single transformation step.

    Immutable after construction. Every field is explicit — no silent defaults.
    """
    trace_id: str
    trace_type: str  # "legal_ir_compilation" | "dialect_transform" | "verification" | "evidence_link"
    timestamp: str   # ISO 8601 with microseconds
    tenant_id: str
    input_artifact: ArtifactRef
    output_artifact: ArtifactRef
    transformation: TransformationInfo
    verification: VerificationSummary
    replay: ReplayInfo

    def to_dict(self) -> dict:
        return asdict(self)

    def compute_hash(self) -> str:
        return compute_hash(self.to_dict())

    @classmethod
    def create(
        cls,
        trace_type: str,
        tenant_id: str,
        input_artifact: ArtifactRef,
        output_artifact: ArtifactRef,
        transformation: TransformationInfo,
        verification: VerificationSummary,
        replay_command: str = "",
        input_snapshot_path: str = "",
    ) -> "TraceArtifact":
        """Factory method that generates trace_id and timestamp."""
        now = datetime.datetime.now(datetime.timezone.utc)
        return cls(
            trace_id=str(uuid.uuid4()),
            trace_type=trace_type,
            timestamp=now.isoformat(timespec="microseconds"),
            tenant_id=tenant_id,
            input_artifact=input_artifact,
            output_artifact=output_artifact,
            transformation=transformation,
            verification=verification,
            replay=ReplayInfo(
                replayable=True,
                replay_command=replay_command,
                input_snapshot_path=input_snapshot_path,
            ),
        )
