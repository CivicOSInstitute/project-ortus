"""
E2 — Policy Engine Adapter.

Provides a signed, versioned policy pack abstraction that the DRK policy stage
(DRKPipeline / stage_policy_evaluation) consumes instead of raw policy_context.

Responsibilities:
  1. Load and validate signed/versioned policy packs from disk.
  2. Enforce deterministic precedence ordering across all loaded policies.
  3. Provide a stable policy lookup interface for stage_policy_evaluation.
  4. Reject packs with invalid or missing signatures.
  5. Reject packs with unsupported version ranges.

Determinism: given the same pack bytes and secret, load_policy_pack and
resolve_policy_precedence always produce identical resolved policy lists.

Run tests:
  pytest tests/test_e2_policy_adapter.py -v

Run preflight:
  python3 automation/nsf_preflight.py --strict

Notes
----
precedence_hint guard parity (K9-E2):
  Invalid precedence_hint values are rejected at construction time by a shared
  guard in ``PolicyPackAdapter.__init__`` that executes before any pack loading
  (packs= or pack_paths=) takes place.  The same ``ValueError`` with the identical
  message is raised regardless of which construction flow is used.  This is
  verified by ``test_adapter_invalid_precedence_hint_pack_paths_parity`` and
  ``test_adapter_invalid_precedence_hint_pack_paths_same_error_message`` in
  ``tests/test_e2_policy_adapter.py``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class PolicyPackError(Exception):
    """Base error for policy pack loading and validation."""


class PolicyPackSignatureError(PolicyPackError):
    """Raised when the pack signature is missing, invalid, or tampered."""


class PolicyPackVersionError(PolicyPackError):
    """Raised when the pack version is unsupported or malformed."""


# ---------------------------------------------------------------------------
# Policy Pack Schema (MVP)
# ---------------------------------------------------------------------------

# Policy pack manifest fields that must be present and valid:
_REQUIRED_MANIFEST_FIELDS = ("pack_id", "version", "signature", "policies")
_POLICY_REQUIRED_FIELDS = ("policy_id", "precedence", "rules")

# ---------------------------------------------------------------------------
# Signature helpers
# ---------------------------------------------------------------------------


def _compute_signature(payload_bytes: bytes, secret: str) -> str:
    """Compute HMAC-SHA256 hexdigest of payload using secret."""
    return hmac.new(
        secret.encode("utf-8"),
        payload_bytes,
        hashlib.sha256,
    ).hexdigest()


def _verify_signature(payload_bytes: bytes, signature: str, secret: str) -> bool:
    """Constant-time signature verification. Returns True if valid."""
    if not signature or not secret:
        return False
    expected = _compute_signature(payload_bytes, secret)
    return hmac.compare_digest(expected, signature)


def _strip_signature(manifest: dict) -> dict:
    """Return a copy of manifest with signature field removed."""
    return {k: v for k, v in manifest.items() if k != "signature"}


# ---------------------------------------------------------------------------
# Policy precedence resolver
# ---------------------------------------------------------------------------

# Default precedence order: lower number = higher priority (evaluated first).
DEFAULT_PRECEDENCE_RANK = 100

#: Default precedence-hint mode for PolicyPackAdapter.
#:  "pack_first" means packs are evaluated in the order provided (pack list order
#:  establishes inter-pack precedence; intra-pack precedence is already sorted).
#:  "global" means all policies from all packs are sorted by (precedence, policy_id)
#:  globally, ignoring pack boundaries.
#:
#:  NOTE: the class docstring previously documented "pack_first" as the default
#:  but the implementation defaulted to "global". This constant makes the default
#:  explicit and eliminates silent drift. K5-E2.
DEFAULT_PRECEDENCE_HINT = "pack_first"

#: Valid values for precedence_hint (runtime guard).
_VALID_PRECEDENCE_HINTS = frozenset(("pack_first", "global"))


def resolve_policy_precedence(
    policies: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Return policies sorted by deterministic precedence.

    Rules:
      - Policies with lower precedence number are evaluated first.
      - Ties are broken by policy_id lexicographic order (stable, deterministic).
      - Policies missing precedence are assigned DEFAULT_PRECEDENCE_RANK.
      - Returns a new list; original is unmodified.

    This function is pure: same input list → same output list always.
    """
    def sort_key(p: dict[str, Any]) -> tuple[int, str]:
        prec = p.get("precedence")
        # Deterministic guard: only finite numeric precedence values are accepted.
        # NaN/Inf (or malformed values) fall back to default rank rather than
        # raising during int() coercion.
        if not isinstance(prec, (int, float)) or not math.isfinite(float(prec)):
            prec = DEFAULT_PRECEDENCE_RANK

        pid = p.get("policy_id", "")
        # Deterministic guard: normalize non-string ids to string so tuple
        # comparison cannot fail under mixed id types.
        if not isinstance(pid, str):
            pid = str(pid)

        return (int(prec), pid)

    return sorted(policies, key=sort_key)


# ---------------------------------------------------------------------------
# Policy pack loader
# ---------------------------------------------------------------------------


def load_policy_pack(
    pack_path: str | Path,
    secret: str | None = None,
    min_version: str | None = None,
    max_version: str | None = None,
) -> dict[str, Any]:
    """
    Load and validate a signed, versioned policy pack from a JSON file.

    Parameters
    ----------
    pack_path : str or Path
        Path to the policy pack JSON file.
    secret : str, optional
        HMAC secret for signature verification. If omitted, signature
        verification is skipped (dev mode only).
    min_version : str, optional
        Minimum supported pack version (inclusive). E.g. "1.0.0".
        Raises PolicyPackVersionError if pack version < min_version.
    max_version : str, optional
        Maximum supported pack version (inclusive). E.g. "2.0.0".
        Raises PolicyPackVersionError if pack version > max_version.

    Returns
    -------
    dict
        Validated pack dict with keys:
        - pack_id, version, policies (sorted by precedence)
        - policy_count, resolved_precedence (list of policy_ids in eval order)

    Raises
    ------
    PolicyPackSignatureError
        When signature is missing, invalid, or tampered.
    PolicyPackVersionError
        When version is missing, malformed, or outside [min_version, max_version].
    PolicyPackError
        When required manifest or policy fields are missing.
    """
    path = Path(pack_path)
    if not path.exists():
        raise PolicyPackError(f"Policy pack not found: {path}")

    raw_bytes = path.read_bytes()
    manifest = json.loads(raw_bytes.decode("utf-8"))

    # --- Validate required manifest fields ---
    missing = [f for f in _REQUIRED_MANIFEST_FIELDS if f not in manifest]
    if missing:
        raise PolicyPackError(
            f"Pack manifest missing required fields: {missing}"
        )

    pack_id: str = manifest["pack_id"]
    version: str = manifest["version"]
    signature: str = manifest["signature"]
    policies: list[dict] = manifest["policies"]

    # --- Version validation ---
    if not isinstance(version, str) or not version:
        raise PolicyPackVersionError(f"Invalid version in pack {pack_id}: {version!r}")

    if min_version is not None and _version_lt(version, min_version):
        raise PolicyPackVersionError(
            f"Pack {pack_id} version {version} is below minimum {min_version}"
        )

    if max_version is not None and _version_lt(max_version, version):
        raise PolicyPackVersionError(
            f"Pack {pack_id} version {version} exceeds maximum {max_version}"
        )

    # --- Signature verification ---
    if secret is not None:
        # Sign the payload WITH the signature field stripped (reproducible)
        stripped = _strip_signature(manifest)
        signed_bytes = json.dumps(stripped, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if not _verify_signature(signed_bytes, signature, secret):
            raise PolicyPackSignatureError(
                f"Signature verification failed for pack {pack_id}@{version}. "
                "Pack may be tampered or secret may be incorrect."
            )
    elif not signature or signature == "unsigned":
        # No secret provided AND pack claims to be unsigned → dev mode warning
        # (still load it, but caller should be aware)
        pass

    # --- Validate individual policies ---
    for idx, policy in enumerate(policies):
        missing_pol = [f for f in _POLICY_REQUIRED_FIELDS if f not in policy]
        if missing_pol:
            raise PolicyPackError(
                f"Pack {pack_id}: policy at index {idx} missing fields: {missing_pol}"
            )

    # --- Resolve deterministic precedence order ---
    resolved_policies = resolve_policy_precedence(policies)
    resolved_policy_ids = [p["policy_id"] for p in resolved_policies]

    return {
        "pack_id": pack_id,
        "version": version,
        "policies": resolved_policies,          # sorted by precedence
        "policy_count": len(resolved_policies),
        "resolved_precedence": resolved_policy_ids,  # eval order (deterministic)
        "signature_valid": True if secret else None,  # None = skipped, True = verified
    }


# ---------------------------------------------------------------------------
# Version comparison (simple semver-lite)
# ---------------------------------------------------------------------------

def _version_lt(a: str, b: str) -> bool:
    """Return True if semver-lite string a < b."""
    def parse(v: str) -> tuple[int, ...]:
        return tuple(int(x) for x in v.split(".")[:3] if x.isdigit())
    return parse(a) < parse(b)


# ---------------------------------------------------------------------------
# PolicyPackAdapter — interface for DRK pipeline
# ---------------------------------------------------------------------------

class PolicyPackAdapter:
    """
    Adapter that the DRK policy stage uses to query resolved, precedence-ordered
    policies from one or more signed, versioned policy packs.

    Parameters
    ----------
    packs : list[dict], optional
        Pre-loaded packs (from load_policy_pack). Mutually exclusive with pack_paths.
    pack_paths : list[str | Path], optional
        Paths to policy pack JSON files. Loaded and validated on init.
    secret : str, optional
        HMAC secret for signature verification.
    min_version : str, optional
        Minimum supported pack version.
    max_version : str, optional
        Maximum supported pack version.
    precedence_hint : str, optional
        How to resolve precedence across multiple packs.
        "pack_first": packs evaluated in the order provided (pack list order
        establishes inter-pack precedence; intra-pack precedence is already
        sorted).  This is the DEFAULT, as declared in DEFAULT_PRECEDENCE_HINT.
        "global": all policies from all packs sorted by (precedence, policy_id)
        globally, ignoring pack boundaries.

    Determinism: same (packs, secret, version constraints) → same resolved
    policy list and same query results.

    Usage with DRKPipeline:
      adapter = PolicyPackAdapter(pack_paths=["/path/to/gov_pack.json"], secret="...")
      resolved = adapter.get_resolved_policies()
      # Pass to stage_policy_evaluation via a new policy_packs kwarg
    """

    def __init__(
        self,
        packs: list[dict[str, Any]] | None = None,
        pack_paths: list[str | Path] | None = None,
        secret: str | None = None,
        min_version: str | None = None,
        max_version: str | None = None,
        precedence_hint: str = DEFAULT_PRECEDENCE_HINT,
    ):
        self._secret = secret
        self._min_version = min_version
        self._max_version = max_version
        if precedence_hint not in _VALID_PRECEDENCE_HINTS:
            raise ValueError(
                f"precedence_hint must be one of {sorted(_VALID_PRECEDENCE_HINTS)}; "
                f"got {precedence_hint!r}."
            )
        self._precedence_hint = precedence_hint
        self._packs: list[dict[str, Any]] = []
        self._resolved_policies: list[dict[str, Any]] | None = None

        if packs is not None and pack_paths is not None:
            raise ValueError("Provide packs OR pack_paths, not both.")

        if pack_paths is not None:
            for pp in pack_paths:
                pack = load_policy_pack(
                    pack_path=pp,
                    secret=secret,
                    min_version=min_version,
                    max_version=max_version,
                )
                self._packs.append(pack)
        elif packs is not None:
            self._packs = list(packs)

        self._resolve()

    def _resolve(self) -> None:
        """Resolve all policies from all packs into a single precedence-ordered list."""
        all_policies: list[dict[str, Any]] = []
        for pack in self._packs:
            all_policies.extend(pack["policies"])

        if self._precedence_hint == "global":
            self._resolved_policies = resolve_policy_precedence(all_policies)
        else:
            # pack_first: inter-pack order is pack list order; intra-pack already sorted
            self._resolved_policies = all_policies

    @property
    def policy_count(self) -> int:
        """Total number of resolved policies."""
        return len(self._resolved_policies or [])

    @property
    def resolved_precedence(self) -> list[str]:
        """List of policy_ids in evaluation order (deterministic)."""
        if self._resolved_policies is None:
            return []
        return [p["policy_id"] for p in self._resolved_policies]

    def get_resolved_policies(self) -> list[dict[str, Any]]:
        """Return resolved policies in precedence order (copy)."""
        return list(self._resolved_policies or [])

    def get_policy_by_id(self, policy_id: str) -> dict[str, Any] | None:
        """Return the policy with the given id, or None if not found."""
        if self._resolved_policies is None:
            return None
        for pol in self._resolved_policies:
            if pol.get("policy_id") == policy_id:
                return pol
        return None

    def get_policy_context_for_stage(self) -> dict[str, Any]:
        """
        Build a policy_context dict suitable for passing to stage_policy_evaluation.

        Returns a dict with:
          - policies: resolved policy list in precedence order
          - resolved_precedence: ordered list of policy_ids
          - policy_count: total count
        """
        return {
            "policies": self.get_resolved_policies(),
            "resolved_precedence": self.resolved_precedence,
            "policy_count": self.policy_count,
        }

    def build_effective_context(
        self,
        required_classification: str | None = None,
        retention_ttl_days: int | None = None,
        policy_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Build an effective policy_context by combining the adapter's resolved
        policies with I2-mandated governance defaults in a single call.

        This is a convenience wrapper that chains:
          1. ``get_policy_context_for_stage()`` → extracts resolved policies
          2. ``build_effective_policy_context()`` → merges I2 governance defaults

        Parameters
        ----------
        required_classification : str, optional
            Override for required_classification.  Defaults to
            DEFAULT_REQUIRED_CLASSIFICATION ("internal").
        retention_ttl_days : int, optional
            Override for retention_ttl_days.  Defaults to
            DEFAULT_RETENTION_TTL_DAYS (365).
        policy_context : dict, optional
            Additional fields to merge into the effective context
            (overrides defaults; resolved policy fields take precedence
            over any conflicting keys in this dict).

        Returns
        -------
        dict
            Effective policy_context containing all required DRK seam fields:
            - required_classification  (default: "internal")
            - retention_ttl_days        (default: 365)
            - policies                  (resolved from loaded packs)
            - resolved_precedence       (deterministic eval order)
            - policy_count              (total resolved count)
            plus any custom fields supplied via ``policy_context``.

        Raises
        ------
        EffectivePolicyContextError
            When ``required_classification`` is not a known classification
            level or ``retention_ttl_days`` is not a positive integer.

        Example
        -------
        >>> adapter = PolicyPackAdapter(pack_paths=["/path/to/gov_pack.json"])
        >>> ctx = adapter.build_effective_context(
        ...     required_classification="confidential",
        ...     retention_ttl_days=90,
        ...     policy_context={"my_custom": "value"},
        ... )
        >>> ctx["required_classification"]
        'confidential'
        >>> ctx["retention_ttl_days"]
        90
        >>> ctx["policy_count"] >= 0
        True
        """
        return build_effective_policy_context(
            policy_context=policy_context,
            required_classification=required_classification,
            retention_ttl_days=retention_ttl_days,
            resolved_policies=self.get_resolved_policies(),
            resolved_precedence=self.resolved_precedence,
            policy_count=self.policy_count,
        )


# ---------------------------------------------------------------------------
# I2 — Effective policy_context builder
# ---------------------------------------------------------------------------

#: Default classification floor for DRK policy evaluation.
#:  Artifacts must meet or exceed this rank to pass classification policy.
DEFAULT_REQUIRED_CLASSIFICATION = "internal"

#: Default retention TTL in days.  Artifacts older than this will trigger
#:  a retention policy violation (POL002) in stage_policy_evaluation.
DEFAULT_RETENTION_TTL_DAYS = 365

#: Classification rank map used by stage_policy_evaluation to enforce levels.
CLASSIFICATION_RANK = {
    "public": 0,
    "internal": 1,
    "confidential": 2,
    "restricted": 3,
    "unknown": 0,
}

#: Minimum required fields that must be present in a policy_context when
#:  require_policy_context=True on the DRK seam.
_POLICY_CONTEXT_REQUIRED_FIELDS = (
    "required_classification",
    "retention_ttl_days",
)

#: All known classification levels (for validation).
_VALID_CLASSIFICATIONS = frozenset(CLASSIFICATION_RANK.keys())


class EffectivePolicyContextError(ValueError):
    """
    Raised when build_effective_policy_context receives invalid inputs
    or when the DRK seam detects a policy_context that is present (non-None)
    but missing required governance fields.
    """


def build_effective_policy_context(
    policy_context: dict[str, Any] | None,
    required_classification: str | None = None,
    retention_ttl_days: int | None = None,
    resolved_policies: list[dict[str, Any]] | None = None,
    resolved_precedence: list[str] | None = None,
    policy_count: int | None = None,
) -> dict[str, Any]:
    """
    Build an effective policy_context dict by merging caller-provided values
    with I2-mandated defaults.

    This function closes the gap between what PolicyPackAdapter returns
    (policies, precedence, count) and what stage_policy_evaluation requires
    (required_classification, retention_ttl_days).

    Determinism: same inputs always produce the same output dict — no
    random values, no wall-clock access, no mutable default arguments.

    Parameters
    ----------
    policy_context : dict or None
        Existing policy_context to merge on top of defaults.
        May be None (all governance defaults applied).
    required_classification : str, optional
        Override for required_classification.  Defaults to
        DEFAULT_REQUIRED_CLASSIFICATION ("internal") if not provided.
    retention_ttl_days : int, optional
        Override for retention_ttl_days.  Defaults to
        DEFAULT_RETENTION_TTL_DAYS (365) if not provided.
    resolved_policies : list[dict], optional
        Policies from PolicyPackAdapter.get_resolved_policies().
    resolved_precedence : list[str], optional
        Precedence list from PolicyPackAdapter.resolved_precedence.
    policy_count : int, optional
        Count from PolicyPackAdapter.policy_count.

    Returns
    -------
    dict
        Effective policy_context with all required fields present:
        - required_classification  (default: "internal")
        - retention_ttl_days       (default: 365)
        - policies                 (from PolicyPackAdapter, if supplied)
        - resolved_precedence      (from PolicyPackAdapter, if supplied)
        - policy_count             (from PolicyPackAdapter, if supplied)

    Raises
    ------
    EffectivePolicyContextError
        When required_classification is not a known classification level,
        or retention_ttl_days is not a positive integer.

    Example
    -------
    >>> ctx = build_effective_policy_context(
    ...     policy_context={"my_custom": "value"},
    ...     required_classification="confidential",
    ...     retention_ttl_days=90,
    ...     resolved_policies=[{"policy_id": "p1", "precedence": 1, "rules": {}}],
    ...     resolved_precedence=["p1"],
    ...     policy_count=1,
    ... )
    >>> ctx["required_classification"]
    'confidential'
    >>> ctx["retention_ttl_days"]
    90
    >>> ctx["policies"]
    [{'policy_id': 'p1', 'precedence': 1, 'rules': {}}]
    """
    # --- Validate overrides before applying them ---
    _resolved_classification = (
        required_classification
        if required_classification is not None
        else DEFAULT_REQUIRED_CLASSIFICATION
    )
    if _resolved_classification not in _VALID_CLASSIFICATIONS:
        raise EffectivePolicyContextError(
            f"required_classification { _resolved_classification!r} is not a known "
            f"classification level. Known: {sorted(_VALID_CLASSIFICATIONS)}."
        )

    _resolved_retention_ttl = (
        retention_ttl_days
        if retention_ttl_days is not None
        else DEFAULT_RETENTION_TTL_DAYS
    )
    if not isinstance(_resolved_retention_ttl, int) or _resolved_retention_ttl <= 0:
        raise EffectivePolicyContextError(
            f"retention_ttl_days must be a positive integer; "
            f"got {_resolved_retention_ttl!r}."
        )

    # --- Build effective context ---
    base: dict[str, Any] = {
        "required_classification": _resolved_classification,
        "retention_ttl_days": _resolved_retention_ttl,
    }

    # Merge resolved policy-engine output (PolicyPackAdapter), if provided
    if resolved_policies is not None:
        base["policies"] = list(resolved_policies)
    if resolved_precedence is not None:
        base["resolved_precedence"] = list(resolved_precedence)
    if policy_count is not None:
        base["policy_count"] = policy_count

    # Merge caller's existing context last so caller values override defaults;
    # explicit required_classification / retention_ttl_days kwargs take precedence
    # over any conflicting values in policy_context (enforced below)
    if policy_context:
        for key, value in policy_context.items():
            if key not in ("policies", "resolved_precedence", "policy_count"):
                base[key] = value
        # If caller explicitly passed policies/precedence/count, those take precedence
        # only for fields not already set by the resolved_policies block above
        if "policies" in policy_context and "policies" not in base:
            base["policies"] = policy_context["policies"]
        if "resolved_precedence" in policy_context and "resolved_precedence" not in base:
            base["resolved_precedence"] = policy_context["resolved_precedence"]
        if "policy_count" in policy_context and "policy_count" not in base:
            base["policy_count"] = policy_context["policy_count"]

    # Explicit kwargs always take final precedence over policy_context values
    # (this handles the case where caller passes both kwarg and policy_context
    #  for the same governance field)
    if required_classification is not None:
        base["required_classification"] = required_classification
    if retention_ttl_days is not None:
        base["retention_ttl_days"] = retention_ttl_days

    return base


def validate_policy_context_for_drk_seam(
    policy_context: dict[str, Any] | None,
    require_policy_context: bool,
) -> None:
    """
    Validate that a policy_context presented at the E2/DRK seam contains
    the minimum required governance fields when require_policy_context=True.

    This is a seam guard: it raises EffectivePolicyContextError if a caller
    passes an empty or incomplete policy_context while requiring governance
    intent — preventing implicit acceptance with no actual policy constraints.

    Parameters
    ----------
    policy_context : dict or None
        The policy_context that will be passed to DRKPipeline.
    require_policy_context : bool
        Whether the pipeline requires a governance-aware context.

    Raises
    ------
    EffectivePolicyContextError
        When require_policy_context=True but the context is absent,
        empty, or missing one of the required governance fields.

    Notes
    -----
    This function is safe to call before DRKPipeline.run() or inside
    a wrapper.  It does NOT modify policy_context.

    Determinism: this function is pure — same inputs always raise or not
    raise the same way.
    """
    if not require_policy_context:
        return  # Seam not enforced; nothing to check

    if policy_context is None:
        raise EffectivePolicyContextError(
            "policy_context is None but require_policy_context=True. "
            "Pass an explicit policy_context to authorise the review; "
            "use build_effective_policy_context() to construct one with "
            "I2-mandated defaults."
        )

    if not isinstance(policy_context, dict) or len(policy_context) == 0:
        raise EffectivePolicyContextError(
            "policy_context is empty but require_policy_context=True. "
            "An empty dict is not sufficient governance intent. "
            "Use build_effective_policy_context() to produce a complete context."
        )

    missing = [
        f for f in _POLICY_CONTEXT_REQUIRED_FIELDS
        if f not in policy_context
    ]
    if missing:
        raise EffectivePolicyContextError(
            f"policy_context is missing required governance fields: {missing}. "
            f"Use build_effective_policy_context() to fill required defaults."
        )
