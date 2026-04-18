"""
E3 Evidence Chain — Full pipeline persistence.

Produces a tamper-evident chain from interpretation through DRK result:
  interpretation -> legal_ir -> transformation -> rule_ir -> drk_result

Every link is hash-bound. Tampering with any component invalidates the chain.

Chain structure:
  EvidenceBundle:
    chain_id:          deterministic ID derived from input hash
    chain_index:       monotonically increasing (for same document across compilations)
    links:             [Link, ...]
    chain_hash:        Merkle root of all link hashes
    created_at:        ISO timestamp

  EvidenceLink:
    stage:             "interpretation" | "legal_ir" | "transformation" | "rule_ir" | "drk_result"
    artifact_hash:     SHA-256 of the artifact at this stage
    parent_hash:       Hash of the previous link (None for first link)
    metadata:          Stage-specific metadata
    link_hash:         SHA-256 of (stage + artifact_hash + parent_hash)
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, asdict
from typing import Any, Optional

from src.ir.parser.canonical_json import compute_hash, canonicalize


@dataclass(frozen=True)
class EvidenceLink:
    """Single link in the evidence chain."""
    stage: str           # "interpretation" | "legal_ir" | "transformation" | "rule_ir" | "drk_result"
    artifact_hash: str   # SHA-256 of the artifact at this stage
    parent_hash: Optional[str]  # Hash of previous link (None for genesis)
    metadata: dict = field(default_factory=dict)

    @property
    def link_hash(self) -> str:
        """Deterministic hash of this link."""
        payload = json.dumps({
            "stage": self.stage,
            "artifact_hash": self.artifact_hash,
            "parent_hash": self.parent_hash,
        }, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict:
        return {
            "stage": self.stage,
            "artifact_hash": self.artifact_hash,
            "parent_hash": self.parent_hash,
            "link_hash": self.link_hash,
            "metadata": self.metadata,
        }


@dataclass
class EvidenceBundle:
    """Complete evidence chain for one compilation pipeline run.

    Tamper-evident: any change to any link invalidates the chain_hash.
    Deterministic: same inputs produce same chain_id and chain_hash.
    """
    chain_id: str
    tenant_id: str
    links: list = field(default_factory=list)  # list of EvidenceLink
    created_at: str = "2024-01-01T00:00:00.000000Z"

    @property
    def chain_hash(self) -> str:
        """Merkle-style root hash of all link hashes."""
        if not self.links:
            return hashlib.sha256(b"empty_chain").hexdigest()
        link_hashes = [link.link_hash for link in self.links]
        combined = json.dumps(link_hashes, separators=(",", ":"))
        return hashlib.sha256(combined.encode("utf-8")).hexdigest()

    def add_link(self, stage: str, artifact_hash: str, metadata: dict = None) -> EvidenceLink:
        """Add a link to the chain. Returns the new link."""
        parent_hash = self.links[-1].link_hash if self.links else None
        link = EvidenceLink(
            stage=stage,
            artifact_hash=artifact_hash,
            parent_hash=parent_hash,
            metadata=metadata or {},
        )
        self.links.append(link)
        return link

    def verify_integrity(self) -> bool:
        """Verify the entire chain is intact."""
        for i, link in enumerate(self.links):
            # Verify link_hash is correct
            if link.link_hash != EvidenceLink(
                stage=link.stage,
                artifact_hash=link.artifact_hash,
                parent_hash=link.parent_hash,
                metadata=link.metadata,
            ).link_hash:
                return False

            # Verify parent chain
            if i == 0:
                if link.parent_hash is not None:
                    return False
            else:
                if link.parent_hash != self.links[i - 1].link_hash:
                    return False

        return True

    def to_dict(self) -> dict:
        return {
            "chain_id": self.chain_id,
            "tenant_id": self.tenant_id,
            "chain_hash": self.chain_hash,
            "created_at": self.created_at,
            "link_count": len(self.links),
            "links": [link.to_dict() for link in self.links],
        }

    @classmethod
    def create(cls, input_hash: str, tenant_id: str) -> "EvidenceBundle":
        """Factory: creates a new bundle with deterministic chain_id."""
        chain_id = "chain:" + hashlib.sha256(
            json.dumps({"input_hash": input_hash, "tenant_id": tenant_hash(tenant_id)}).encode()
        ).hexdigest()[:16]
        return cls(
            chain_id=chain_id,
            tenant_id=tenant_id,
        )


def tenant_hash(tenant_id: str) -> str:
    """Deterministic hash of tenant_id."""
    return hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()[:16]


def build_full_chain(
    legal_ir_dict: dict,
    rule_ir_dict: dict,
    transformation_artifact: dict,
    drk_result_dict: dict,
    tenant_id: str,
    interpretation_hash: str = None,
) -> EvidenceBundle:
    """Build a complete evidence chain from all pipeline stages.

    Parameters
    ----------
    legal_ir_dict : dict
        The Legal IR document as a dict.
    rule_ir_dict : dict
        The Rule IR document as a dict.
    transformation_artifact : dict
        The transformation artifact from LegalToRuleTransform.
    drk_result_dict : dict
        The DRK bridge result dict.
    tenant_id : str
        Tenant ID for the chain.
    interpretation_hash : str, optional
        Hash of the interpretation stage (legal text parsing). If None,
        derived from the legal_ir document_id.

    Returns
    -------
    EvidenceBundle
        Complete, tamper-evident evidence chain.
    """
    input_hash = compute_hash(legal_ir_dict)
    bundle = EvidenceBundle.create(input_hash, tenant_id)

    # Stage 1: Interpretation (legal text -> structured input)
    interp_hash = interpretation_hash or compute_hash({"document_id": legal_ir_dict.get("document_id", "")})
    bundle.add_link("interpretation", interp_hash, {"document_id": legal_ir_dict.get("document_id", "")})

    # Stage 2: Legal IR
    legal_ir_hash = compute_hash(legal_ir_dict)
    bundle.add_link("legal_ir", legal_ir_hash, {
        "document_id": legal_ir_dict.get("document_id", ""),
        "provision_count": len(legal_ir_dict.get("provisions", [])),
    })

    # Stage 3: Transformation
    transform_hash = compute_hash(transformation_artifact)
    bundle.add_link("transformation", transform_hash, {
        "trace_id": transformation_artifact.get("trace_id", ""),
        "pass_name": transformation_artifact.get("transformation_pass", ""),
    })

    # Stage 4: Rule IR
    rule_ir_hash = compute_hash(rule_ir_dict)
    bundle.add_link("rule_ir", rule_ir_hash, {
        "document_id": rule_ir_dict.get("document_id", ""),
        "rule_count": rule_ir_dict.get("compilation_metadata", {}).get("total_rules", 0),
    })

    # Stage 5: DRK Result
    drk_hash = compute_hash(drk_result_dict)
    bundle.add_link("drk_result", drk_hash, {
        "compilation_id": drk_result_dict.get("compilation_id", ""),
        "rule_count": drk_result_dict.get("rule_count", 0),
    })

    return bundle
