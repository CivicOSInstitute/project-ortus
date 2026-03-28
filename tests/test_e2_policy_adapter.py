"""
Tests for E2 — Policy Engine Adapter (policy pack signing, versioning, precedence).

Run with:  pytest tests/test_e2_policy_adapter.py -v

Covers:
  - Signature computation and verification
  - Policy pack loading with valid/invalid signatures
  - Version range enforcement
  - Deterministic precedence ordering (same input → same output)
  - Precedence tie-breaking (lexicographic policy_id)
  - PolicyPackAdapter interface and DRK pipeline integration
"""

import hashlib
import hmac
import json
import tempfile
from pathlib import Path

import pytest

from e2_policy_adapter import (
    DEFAULT_PRECEDENCE_HINT,
    DEFAULT_PRECEDENCE_RANK,
    DEFAULT_REQUIRED_CLASSIFICATION,
    DEFAULT_RETENTION_TTL_DAYS,
    CLASSIFICATION_RANK,
    EffectivePolicyContextError,
    PolicyPackAdapter,
    PolicyPackError,
    PolicyPackSignatureError,
    PolicyPackVersionError,
    _compute_signature,
    _strip_signature,
    _verify_signature,
    build_effective_policy_context,
    load_policy_pack,
    resolve_policy_precedence,
    validate_policy_context_for_drk_seam,
)


# ---------------------------------------------------------------------------
# Helper: pack builder
# ---------------------------------------------------------------------------

def make_pack(
    pack_id: str = "test_pack",
    version: str = "1.0.0",
    policies: list[dict] | None = None,
    secret: str | None = None,
) -> tuple[dict, str]:
    """
    Build a policy pack manifest dict and its canonical signable bytes.
    Returns (manifest_dict, signable_bytes_str).
    """
    if policies is None:
        policies = [
            {"policy_id": "pol_a", "precedence": 10, "rules": {}},
            {"policy_id": "pol_b", "precedence": 20, "rules": {}},
        ]

    manifest = {
        "pack_id": pack_id,
        "version": version,
        "signature": "unsigned",
        "policies": policies,
    }

    # Stripped for signing
    stripped = _strip_signature(manifest)
    signable_bytes = json.dumps(
        stripped, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")

    if secret:
        sig = hmac.new(
            secret.encode("utf-8"), signable_bytes, hashlib.sha256
        ).hexdigest()
        manifest["signature"] = sig

    return manifest, signable_bytes.decode("utf-8")


def write_pack(manifest: dict, tmp_path: Path) -> Path:
    p = tmp_path / f"{manifest['pack_id']}.json"
    p.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")))
    return p


# ---------------------------------------------------------------------------
# Signature helpers
# ---------------------------------------------------------------------------

class TestSignatureHelpers:
    def test_compute_signature_deterministic(self):
        payload = b"hello world"
        secret = "hunter2"
        sig1 = _compute_signature(payload, secret)
        sig2 = _compute_signature(payload, secret)
        assert sig1 == sig2
        assert len(sig1) == 64  # SHA-256 hex

    def test_compute_signature_changes_on_secret_change(self):
        payload = b"hello world"
        sig1 = _compute_signature(payload, "secret1")
        sig2 = _compute_signature(payload, "secret2")
        assert sig1 != sig2

    def test_compute_signature_changes_on_payload_change(self):
        sig1 = _compute_signature(b"a", "secret")
        sig2 = _compute_signature(b"b", "secret")
        assert sig1 != sig2

    def test_verify_signature_valid(self):
        payload = b"test payload"
        secret = "topsecret"
        sig = _compute_signature(payload, secret)
        assert _verify_signature(payload, sig, secret) is True

    def test_verify_signature_invalid(self):
        payload = b"test payload"
        secret = "topsecret"
        assert _verify_signature(payload, "bad_signature", secret) is False

    def test_verify_signature_empty_secret(self):
        assert _verify_signature(b"payload", "any_sig", "") is False
        assert _verify_signature(b"payload", "", "secret") is False

    def test_strip_signature_removes_only_signature(self):
        manifest = {"pack_id": "p1", "version": "1.0", "signature": "SIG", "policies": []}
        stripped = _strip_signature(manifest)
        assert "signature" not in stripped
        assert stripped["pack_id"] == "p1"
        assert stripped["version"] == "1.0"


# ---------------------------------------------------------------------------
# Precedence resolution
# ---------------------------------------------------------------------------

class TestPrecedenceResolution:
    def test_single_policy(self):
        policies = [{"policy_id": "pol1", "precedence": 10, "rules": {}}]
        resolved = resolve_policy_precedence(policies)
        assert [p["policy_id"] for p in resolved] == ["pol1"]

    def test_multiple_policies_sorted_ascending(self):
        policies = [
            {"policy_id": "pol_c", "precedence": 30, "rules": {}},
            {"policy_id": "pol_a", "precedence": 10, "rules": {}},
            {"policy_id": "pol_b", "precedence": 20, "rules": {}},
        ]
        resolved = resolve_policy_precedence(policies)
        assert [p["policy_id"] for p in resolved] == ["pol_a", "pol_b", "pol_c"]

    def test_precedence_tie_broken_by_policy_id_lexicographic(self):
        policies = [
            {"policy_id": "zebra", "precedence": 50, "rules": {}},
            {"policy_id": "apple", "precedence": 50, "rules": {}},
            {"policy_id": "mango", "precedence": 50, "rules": {}},
        ]
        resolved = resolve_policy_precedence(policies)
        assert [p["policy_id"] for p in resolved] == ["apple", "mango", "zebra"]

    def test_missing_precedence_gets_default_rank(self):
        policies = [
            {"policy_id": "no_prec", "rules": {}},  # no precedence
            {"policy_id": "has_prec", "precedence": 1, "rules": {}},
        ]
        resolved = resolve_policy_precedence(policies)
        # has_prec (1) comes first; no_prec gets DEFAULT_PRECEDENCE_RANK (100)
        assert [p["policy_id"] for p in resolved] == ["has_prec", "no_prec"]

    def test_non_integer_precedence_defaults(self):
        policies = [
            {"policy_id": "bad_prec", "precedence": "nonsense", "rules": {}},
            {"policy_id": "good_prec", "precedence": 5, "rules": {}},
        ]
        resolved = resolve_policy_precedence(policies)
        assert [p["policy_id"] for p in resolved] == ["good_prec", "bad_prec"]

    def test_non_finite_precedence_defaults_without_crashing(self):
        policies = [
            {"policy_id": "nan_prec", "precedence": float("nan"), "rules": {}},
            {"policy_id": "neg_inf_prec", "precedence": float("-inf"), "rules": {}},
            {"policy_id": "finite_prec", "precedence": 5, "rules": {}},
        ]
        resolved = resolve_policy_precedence(policies)
        # non-finite values fall back to DEFAULT_PRECEDENCE_RANK, so finite_prec wins.
        assert [p["policy_id"] for p in resolved] == ["finite_prec", "nan_prec", "neg_inf_prec"]

    def test_non_string_policy_ids_are_normalized_for_tie_break(self):
        policies = [
            {"policy_id": 10, "precedence": 50, "rules": {}},
            {"policy_id": "2", "precedence": 50, "rules": {}},
            {"policy_id": "alpha", "precedence": 50, "rules": {}},
        ]
        resolved = resolve_policy_precedence(policies)
        # IDs are compared as strings: "10" < "2" < "alpha"
        assert [str(p["policy_id"]) for p in resolved] == ["10", "2", "alpha"]

    def test_resolved_list_is_copy(self):
        """Original list must not be mutated."""
        policies = [{"policy_id": "pol1", "precedence": 10, "rules": {}}]
        resolve_policy_precedence(policies)
        assert "precedence" in policies[0]  # original untouched

    def test_deterministic_same_input_twice(self):
        policies = [
            {"policy_id": "pol_c", "precedence": 30, "rules": {}},
            {"policy_id": "pol_a", "precedence": 10, "rules": {}},
            {"policy_id": "pol_b", "precedence": 20, "rules": {}},
        ]
        r1 = resolve_policy_precedence(policies)
        r2 = resolve_policy_precedence(policies)
        assert [p["policy_id"] for p in r1] == [p["policy_id"] for p in r2]


# ---------------------------------------------------------------------------
# Pack loading
# ---------------------------------------------------------------------------

class TestPackLoading:
    def test_load_valid_unsigned_pack(self, tmp_path):
        manifest, _ = make_pack(pack_id="unsigned_pack", version="1.0.0")
        p = write_pack(manifest, tmp_path)
        pack = load_policy_pack(p)
        assert pack["pack_id"] == "unsigned_pack"
        assert pack["version"] == "1.0.0"
        assert pack["policy_count"] == 2
        assert pack["resolved_precedence"] == ["pol_a", "pol_b"]

    def test_load_signed_pack_valid(self, tmp_path):
        secret = "my_secret_key"
        manifest, _ = make_pack(pack_id="signed_pack", version="1.0.0", secret=secret)
        p = write_pack(manifest, tmp_path)
        pack = load_policy_pack(p, secret=secret)
        assert pack["pack_id"] == "signed_pack"
        assert pack["signature_valid"] is True

    def test_load_signed_pack_wrong_secret_raises(self, tmp_path):
        manifest, _ = make_pack(pack_id="signed_pack", version="1.0.0", secret="correct")
        p = write_pack(manifest, tmp_path)
        with pytest.raises(PolicyPackSignatureError):
            load_policy_pack(p, secret="wrong_secret")

    def test_load_signed_pack_tampered_raises(self, tmp_path):
        secret = "my_secret_key"
        manifest, _ = make_pack(pack_id="signed_pack", version="1.0.0", secret=secret)
        p = write_pack(manifest, tmp_path)
        # Tamper with the file after signing
        tampered = json.loads(p.read_text())
        tampered["version"] = "99.0.0"
        p.write_text(json.dumps(tampered))
        with pytest.raises(PolicyPackSignatureError):
            load_policy_pack(p, secret=secret)

    def test_load_pack_missing_file_raises(self):
        with pytest.raises(PolicyPackError, match="not found"):
            load_policy_pack("/nonexistent/pack.json")

    def test_load_pack_missing_manifest_fields_raises(self, tmp_path):
        manifest = {"pack_id": "bad", "version": "1.0.0"}  # missing signature, policies
        p = tmp_path / "bad.json"
        p.write_text(json.dumps(manifest))
        with pytest.raises(PolicyPackError, match="missing required fields"):
            load_policy_pack(p)

    def test_load_pack_missing_policy_fields_raises(self, tmp_path):
        manifest = {
            "pack_id": "bad_pol",
            "version": "1.0.0",
            "signature": "unsigned",
            "policies": [{"policy_id": "incomplete"}],  # missing precedence, rules
        }
        p = tmp_path / "bad_pol.json"
        p.write_text(json.dumps(manifest))
        with pytest.raises(PolicyPackError, match="missing fields"):
            load_policy_pack(p)

    def test_version_min_version_ok(self, tmp_path):
        manifest, _ = make_pack(pack_id="vpack", version="1.5.0")
        p = write_pack(manifest, tmp_path)
        pack = load_policy_pack(p, min_version="1.0.0")
        assert pack["version"] == "1.5.0"

    def test_version_min_version_fail(self, tmp_path):
        manifest, _ = make_pack(pack_id="vpack", version="0.9.0")
        p = write_pack(manifest, tmp_path)
        with pytest.raises(PolicyPackVersionError, match="below minimum"):
            load_policy_pack(p, min_version="1.0.0")

    def test_version_max_version_ok(self, tmp_path):
        manifest, _ = make_pack(pack_id="vpack", version="1.5.0")
        p = write_pack(manifest, tmp_path)
        pack = load_policy_pack(p, max_version="2.0.0")
        assert pack["version"] == "1.5.0"

    def test_version_max_version_fail(self, tmp_path):
        manifest, _ = make_pack(pack_id="vpack", version="3.0.0")
        p = write_pack(manifest, tmp_path)
        with pytest.raises(PolicyPackVersionError, match="exceeds maximum"):
            load_policy_pack(p, max_version="2.0.0")


# ---------------------------------------------------------------------------
# PolicyPackAdapter
# ---------------------------------------------------------------------------

class TestPolicyPackAdapter:
    def test_default_precedence_hint_is_pack_first(self):
        """DEFAULT_PRECEDENCE_HINT must be 'pack_first' to match documented default."""
        from e2_policy_adapter import DEFAULT_PRECEDENCE_HINT
        assert DEFAULT_PRECEDENCE_HINT == "pack_first"

    def test_adapter_default_precedence_is_pack_first(self):
        """
        Default-initialized adapter must use 'pack_first' precedence (K5-E2 fix).

        Before the fix, the default was 'global' even though the docstring said
        'pack_first'. This test enforces the documented/default behavior.
        """
        packs = [
            {
                "pack_id": "pack_first",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "pol_b_high", "precedence": 10, "rules": {}},
                    {"policy_id": "pol_a_low",  "precedence": 20, "rules": {}},
                ],
                "resolved_precedence": ["pol_b_high", "pol_a_low"],
                "policy_count": 2,
                "signature_valid": None,
            },
            {
                "pack_id": "pack_second",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "pol_c", "precedence": 5, "rules": {}},
                    {"policy_id": "pol_d", "precedence": 15, "rules": {}},
                ],
                "resolved_precedence": ["pol_c", "pol_d"],
                "policy_count": 2,
                "signature_valid": None,
            },
        ]
        adapter = PolicyPackAdapter(packs=packs)  # no precedence_hint → default
        # pack_first: inter-pack order = pack list order.
        # pack_second policies come after pack_first policies, regardless of precedence value.
        # So eval order: pol_b_high(10), pol_a_low(20), pol_c(5), pol_d(15)
        assert adapter.resolved_precedence == [
            "pol_b_high", "pol_a_low", "pol_c", "pol_d",
        ]

    def test_adapter_pack_first_explicit(self):
        """Explicit precedence_hint='pack_first' is consistent with default."""
        packs = [
            {
                "pack_id": "pack_a",
                "version": "1.0.0",
                "policies": [{"policy_id": "a_high",  "precedence": 50, "rules": {}}],
                "resolved_precedence": ["a_high"],
                "policy_count": 1,
                "signature_valid": None,
            },
            {
                "pack_id": "pack_b",
                "version": "1.0.0",
                "policies": [{"policy_id": "b_low",   "precedence": 5,  "rules": {}}],
                "resolved_precedence": ["b_low"],
                "policy_count": 1,
                "signature_valid": None,
            },
        ]
        adapter = PolicyPackAdapter(packs=packs, precedence_hint="pack_first")
        # pack_a listed first → its policies appear first in eval order
        assert adapter.resolved_precedence == ["a_high", "b_low"]

    def test_adapter_global_precedence_two_packs(self):
        """Global precedence sorts all policies across packs by (precedence, policy_id)."""
        packs = [
            {
                "pack_id": "pack_b",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "pol_b2", "precedence": 20, "rules": {}},
                    {"policy_id": "pol_b1", "precedence": 10, "rules": {}},
                ],
                "resolved_precedence": ["pol_b1", "pol_b2"],
                "policy_count": 2,
                "signature_valid": None,
            },
            {
                "pack_id": "pack_a",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "pol_a1", "precedence": 5, "rules": {}},
                    {"policy_id": "pol_a2", "precedence": 15, "rules": {}},
                ],
                "resolved_precedence": ["pol_a1", "pol_a2"],
                "policy_count": 2,
                "signature_valid": None,
            },
        ]
        adapter = PolicyPackAdapter(packs=packs, precedence_hint="global")
        # Global sorted by (precedence, policy_id): pol_a1(5), pol_b1(10), pol_a2(15), pol_b2(20)
        assert adapter.resolved_precedence == ["pol_a1", "pol_b1", "pol_a2", "pol_b2"]

    def test_adapter_global_and_pack_first_differ(self):
        """
       For the same packs list, global and pack_first should produce different orderings.
        This test makes the semantic difference explicit and guards against
        future accidental convergence/aliasing.
        """
        packs = [
            {
                "pack_id": "high_rank_pack",
                "version": "1.0.0",
                "policies": [{"policy_id": "pol_1", "precedence": 100, "rules": {}}],
                "resolved_precedence": ["pol_1"],
                "policy_count": 1,
                "signature_valid": None,
            },
            {
                "pack_id": "low_rank_pack",
                "version": "1.0.0",
                "policies": [{"policy_id": "pol_2", "precedence": 1, "rules": {}}],
                "resolved_precedence": ["pol_2"],
                "policy_count": 1,
                "signature_valid": None,
            },
        ]
        adapter_global = PolicyPackAdapter(packs=packs, precedence_hint="global")
        adapter_pack_first = PolicyPackAdapter(packs=packs, precedence_hint="pack_first")
        # global: pol_2(1) < pol_1(100) → pol_2 before pol_1
        # pack_first: high_rank_pack listed first → pol_1 before pol_2
        assert adapter_global.resolved_precedence == ["pol_2", "pol_1"]
        assert adapter_pack_first.resolved_precedence == ["pol_1", "pol_2"]
        assert adapter_global.resolved_precedence != adapter_pack_first.resolved_precedence

    def test_adapter_from_pack_paths(self, tmp_path):
        manifest, _ = make_pack(pack_id="adapter_pack", version="1.0.0")
        p = write_pack(manifest, tmp_path)
        adapter = PolicyPackAdapter(pack_paths=[p])
        assert adapter.policy_count == 2
        assert adapter.resolved_precedence == ["pol_a", "pol_b"]

    def test_adapter_from_packs_kwarg(self):
        packs = [
            {
                "pack_id": "p1",
                "version": "1.0.0",
                "policies": [{"policy_id": "p1_pol", "precedence": 1, "rules": {}}],
                "resolved_precedence": ["p1_pol"],
                "policy_count": 1,
                "signature_valid": None,
            }
        ]
        adapter = PolicyPackAdapter(packs=packs)
        assert adapter.policy_count == 1
        assert adapter.resolved_precedence == ["p1_pol"]

    def test_adapter_packs_and_paths_mutually_exclusive(self, tmp_path):
        manifest, _ = make_pack()
        p = write_pack(manifest, tmp_path)
        with pytest.raises(ValueError, match="not both"):
            PolicyPackAdapter(packs=[], pack_paths=[p])

    def test_adapter_global_precedence_two_packs(self):
        """Global precedence sorts all policies across packs by (precedence, policy_id)."""
        packs = [
            {
                "pack_id": "pack_b",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "pol_b2", "precedence": 20, "rules": {}},
                    {"policy_id": "pol_b1", "precedence": 10, "rules": {}},
                ],
                "resolved_precedence": ["pol_b1", "pol_b2"],
                "policy_count": 2,
                "signature_valid": None,
            },
            {
                "pack_id": "pack_a",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "pol_a1", "precedence": 5, "rules": {}},
                    {"policy_id": "pol_a2", "precedence": 15, "rules": {}},
                ],
                "resolved_precedence": ["pol_a1", "pol_a2"],
                "policy_count": 2,
                "signature_valid": None,
            },
        ]
        adapter = PolicyPackAdapter(packs=packs, precedence_hint="global")
        # Global sorted by (precedence, policy_id): pol_a1(5), pol_b1(10), pol_a2(15), pol_b2(20)
        assert adapter.resolved_precedence == ["pol_a1", "pol_b1", "pol_a2", "pol_b2"]

    def test_adapter_get_policy_by_id(self):
        packs = [
            {
                "pack_id": "p1",
                "version": "1.0.0",
                "policies": [{"policy_id": "target_pol", "precedence": 1, "rules": {"key": "val"}}],
                "resolved_precedence": ["target_pol"],
                "policy_count": 1,
                "signature_valid": None,
            }
        ]
        adapter = PolicyPackAdapter(packs=packs)
        pol = adapter.get_policy_by_id("target_pol")
        assert pol is not None
        assert pol["rules"] == {"key": "val"}

    def test_adapter_get_policy_by_id_not_found(self):
        adapter = PolicyPackAdapter(packs=[])
        assert adapter.get_policy_by_id("nonexistent") is None

    def test_adapter_get_policy_context_for_stage(self):
        packs = [
            {
                "pack_id": "p1",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "pol_1", "precedence": 1, "rules": {}},
                    {"policy_id": "pol_2", "precedence": 2, "rules": {}},
                ],
                "resolved_precedence": ["pol_1", "pol_2"],
                "policy_count": 2,
                "signature_valid": None,
            }
        ]
        adapter = PolicyPackAdapter(packs=packs)
        ctx = adapter.get_policy_context_for_stage()
        assert "policies" in ctx
        assert "resolved_precedence" in ctx
        assert "policy_count" in ctx
        assert ctx["policy_count"] == 2
        assert ctx["resolved_precedence"] == ["pol_1", "pol_2"]

    def test_adapter_signature_verification_on_load(self, tmp_path):
        secret = "adapter_secret"
        manifest, _ = make_pack(pack_id="sig_test", version="1.0.0", secret=secret)
        p = write_pack(manifest, tmp_path)
        adapter = PolicyPackAdapter(pack_paths=[p], secret=secret)
        # Should not raise
        assert adapter.policy_count == 2

    def test_adapter_wrong_secret_raises(self, tmp_path):
        manifest, _ = make_pack(pack_id="sig_test", version="1.0.0", secret="correct")
        p = write_pack(manifest, tmp_path)
        with pytest.raises(PolicyPackSignatureError):
            PolicyPackAdapter(pack_paths=[p], secret="wrong")

    def test_adapter_version_range(self, tmp_path):
        manifest, _ = make_pack(pack_id="vrange", version="2.5.0")
        p = write_pack(manifest, tmp_path)
        adapter = PolicyPackAdapter(pack_paths=[p], min_version="2.0.0", max_version="3.0.0")
        assert adapter.policy_count == 2

    def test_adapter_version_out_of_range_raises(self, tmp_path):
        manifest, _ = make_pack(pack_id="vrange", version="4.0.0")
        p = write_pack(manifest, tmp_path)
        with pytest.raises(PolicyPackVersionError):
            PolicyPackAdapter(pack_paths=[p], min_version="2.0.0", max_version="3.0.0")

    def test_adapter_invalid_precedence_hint_raises(self):
        """Invalid precedence_hint value must be rejected at construction time."""
        packs = [
            {
                "pack_id": "p1",
                "version": "1.0.0",
                "policies": [{"policy_id": "p1_pol", "precedence": 1, "rules": {}}],
                "resolved_precedence": ["p1_pol"],
                "policy_count": 1,
                "signature_valid": None,
            }
        ]
        with pytest.raises(ValueError, match="precedence_hint must be one of"):
            PolicyPackAdapter(packs=packs, precedence_hint="pack_last")

        with pytest.raises(ValueError, match="precedence_hint must be one of"):
            PolicyPackAdapter(packs=packs, precedence_hint="")

        with pytest.raises(ValueError, match="precedence_hint must be one of"):
            PolicyPackAdapter(packs=packs, precedence_hint=None)

    def test_adapter_invalid_precedence_hint_pack_paths_parity(self, tmp_path):
        """
        K9-E2 parity: invalid precedence_hint guard behavior must be identical
        whether the adapter is constructed with packs= or pack_paths=.

        Both construction flows share the same __init__ guard; invalid values
        for precedence_hint are rejected before any loading occurs.
        """
        manifest, _ = make_pack(pack_id="parity_pack", version="1.0.0")
        p = write_pack(manifest, tmp_path)

        invalid_values = ["pack_last", "", None, 123, "globalish"]

        # packs= construction
        packs = [
            {
                "pack_id": "p1",
                "version": "1.0.0",
                "policies": [{"policy_id": "p1_pol", "precedence": 1, "rules": {}}],
                "resolved_precedence": ["p1_pol"],
                "policy_count": 1,
                "signature_valid": None,
            }
        ]
        for invalid in invalid_values:
            with pytest.raises(ValueError, match="precedence_hint must be one of"):
                PolicyPackAdapter(packs=packs, precedence_hint=invalid)

        # pack_paths= construction
        for invalid in invalid_values:
            with pytest.raises(ValueError, match="precedence_hint must be one of"):
                PolicyPackAdapter(pack_paths=[p], precedence_hint=invalid)

    def test_adapter_invalid_precedence_hint_pack_paths_same_error_message(self, tmp_path):
        """
        K9-E2: the ValueError raised via pack_paths= must carry the identical
        message pattern as the one raised via packs=, proving the guard is
        shared and not duplicated.
        """
        manifest, _ = make_pack(pack_id="msg_parity_pack", version="1.0.0")
        p = write_pack(manifest, tmp_path)

        packs = [
            {
                "pack_id": "p1",
                "version": "1.0.0",
                "policies": [{"policy_id": "p1_pol", "precedence": 1, "rules": {}}],
                "resolved_precedence": ["p1_pol"],
                "policy_count": 1,
                "signature_valid": None,
            }
        ]
        try:
            PolicyPackAdapter(packs=packs, precedence_hint="bad_hint")
        except ValueError as e:
            packs_error = str(e)

        try:
            PolicyPackAdapter(pack_paths=[p], precedence_hint="bad_hint")
        except ValueError as e:
            pack_paths_error = str(e)

        assert packs_error == pack_paths_error
        assert "precedence_hint must be one of" in packs_error

    def test_adapter_global_cross_pack_same_precedence_tie_breaks_lexicographically(self):
        """
        When two packs contribute policies with identical precedence values,
        'global' mode must deterministically tie-break by policy_id lexicographic
        order — regardless of which pack contributed which policy.
        """
        packs = [
            {
                "pack_id": "pack_a",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "pol_z", "precedence": 50, "rules": {}},
                    {"policy_id": "pol_a", "precedence": 50, "rules": {}},
                ],
                "resolved_precedence": ["pol_a", "pol_z"],
                "policy_count": 2,
                "signature_valid": None,
            },
            {
                "pack_id": "pack_b",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "pol_m", "precedence": 50, "rules": {}},
                    {"policy_id": "pol_j", "precedence": 50, "rules": {}},
                ],
                "resolved_precedence": ["pol_j", "pol_m"],
                "policy_count": 2,
                "signature_valid": None,
            },
        ]
        adapter = PolicyPackAdapter(packs=packs, precedence_hint="global")
        # All four policies have precedence=50; sorted globally by policy_id:
        # pol_a(50) < pol_j(50) < pol_m(50) < pol_z(50)
        assert adapter.resolved_precedence == ["pol_a", "pol_j", "pol_m", "pol_z"]

    def test_adapter_pack_first_cross_pack_same_precedence_respects_pack_order(self):
        """
        With pack_first, a lower-precedence policy from an earlier pack
        still evaluates before a higher-precedence policy from a later pack.
        This is the key semantic difference from 'global'.
        """
        packs = [
            {
                "pack_id": "first_pack",
                "version": "1.0.0",
                "policies": [
                    # lower precedence number = evaluated first
                    {"policy_id": "first_low",  "precedence": 100, "rules": {}},
                ],
                "resolved_precedence": ["first_low"],
                "policy_count": 1,
                "signature_valid": None,
            },
            {
                "pack_id": "second_pack",
                "version": "1.0.0",
                "policies": [
                    # higher precedence number, but comes from later pack
                    {"policy_id": "second_high", "precedence": 1,  "rules": {}},
                ],
                "resolved_precedence": ["second_high"],
                "policy_count": 1,
                "signature_valid": None,
            },
        ]
        adapter = PolicyPackAdapter(packs=packs, precedence_hint="pack_first")
        # pack_first: second_pack policies come after first_pack policies,
        # regardless of precedence number
        assert adapter.resolved_precedence == ["first_low", "second_high"]

    def test_adapter_global_same_precedence_across_three_packs(self):
        """Three packs, all policies at precedence=10. Global sorts by policy_id."""
        packs = [
            {
                "pack_id": "pack_c",
                "version": "1.0.0",
                "policies": [{"policy_id": "pol_c", "precedence": 10, "rules": {}}],
                "resolved_precedence": ["pol_c"],
                "policy_count": 1,
                "signature_valid": None,
            },
            {
                "pack_id": "pack_a",
                "version": "1.0.0",
                "policies": [{"policy_id": "pol_a", "precedence": 10, "rules": {}}],
                "resolved_precedence": ["pol_a"],
                "policy_count": 1,
                "signature_valid": None,
            },
            {
                "pack_id": "pack_b",
                "version": "1.0.0",
                "policies": [{"policy_id": "pol_b", "precedence": 10, "rules": {}}],
                "resolved_precedence": ["pol_b"],
                "policy_count": 1,
                "signature_valid": None,
            },
        ]
        adapter = PolicyPackAdapter(packs=packs, precedence_hint="global")
        assert adapter.resolved_precedence == ["pol_a", "pol_b", "pol_c"]

    def test_adapter_pack_first_resolves_after_global_when_precedence_overlap(self):
        """
        Verify that pack_first and global ALWAYS differ when there is any
        precedence overlap across packs (the critical distinction).
        """
        packs = [
            {
                "pack_id": "high_prec_pack",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "h1", "precedence": 1, "rules": {}},
                    {"policy_id": "h2", "precedence": 5, "rules": {}},
                ],
                "resolved_precedence": ["h1", "h2"],
                "policy_count": 2,
                "signature_valid": None,
            },
            {
                "pack_id": "low_prec_pack",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "l1", "precedence": 2, "rules": {}},
                    {"policy_id": "l2", "precedence": 4, "rules": {}},
                ],
                "resolved_precedence": ["l1", "l2"],
                "policy_count": 2,
                "signature_valid": None,
            },
        ]
        global_adapter = PolicyPackAdapter(packs=packs, precedence_hint="global")
        pack_first_adapter = PolicyPackAdapter(packs=packs, precedence_hint="pack_first")
        # global: h1(1), l1(2), h2(5), l2(4) → sorted by prec: h1,l1,l2,h2
        # Actually sorted by (prec, pid): h1(1), l1(2), l2(4), h2(5)
        assert global_adapter.resolved_precedence == ["h1", "l1", "l2", "h2"]
        # pack_first: high_prec_pack listed first → all its policies first
        assert pack_first_adapter.resolved_precedence == ["h1", "h2", "l1", "l2"]
        assert global_adapter.resolved_precedence != pack_first_adapter.resolved_precedence


class TestBuildEffectiveContext:
    """Tests for PolicyPackAdapter.build_effective_context (K2 convenience method)."""

    def test_returns_all_required_governance_fields(self):
        adapter = PolicyPackAdapter(packs=[])
        ctx = adapter.build_effective_context()
        assert "required_classification" in ctx
        assert "retention_ttl_days" in ctx
        assert "policies" in ctx
        assert "resolved_precedence" in ctx
        assert "policy_count" in ctx

    def test_default_classification_is_internal(self):
        adapter = PolicyPackAdapter(packs=[])
        ctx = adapter.build_effective_context()
        assert ctx["required_classification"] == "internal"

    def test_default_retention_is_365(self):
        adapter = PolicyPackAdapter(packs=[])
        ctx = adapter.build_effective_context()
        assert ctx["retention_ttl_days"] == 365

    def test_classification_override_applied(self):
        adapter = PolicyPackAdapter(packs=[])
        ctx = adapter.build_effective_context(required_classification="confidential")
        assert ctx["required_classification"] == "confidential"

    def test_retention_override_applied(self):
        adapter = PolicyPackAdapter(packs=[])
        ctx = adapter.build_effective_context(retention_ttl_days=30)
        assert ctx["retention_ttl_days"] == 30

    def test_invalid_classification_raises(self):
        adapter = PolicyPackAdapter(packs=[])
        with pytest.raises(EffectivePolicyContextError, match="not a known classification"):
            adapter.build_effective_context(required_classification="top_secret")

    def test_invalid_retention_zero_raises(self):
        adapter = PolicyPackAdapter(packs=[])
        with pytest.raises(EffectivePolicyContextError, match="positive integer"):
            adapter.build_effective_context(retention_ttl_days=0)

    def test_custom_fields_from_policy_context(self):
        adapter = PolicyPackAdapter(packs=[])
        ctx = adapter.build_effective_context(
            policy_context={"my_custom": "value", "another": 42},
        )
        assert ctx["my_custom"] == "value"
        assert ctx["another"] == 42

    def test_policies_from_adapter(self):
        packs = [
            {
                "pack_id": "p1",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "pol_1", "precedence": 1, "rules": {}},
                    {"policy_id": "pol_2", "precedence": 2, "rules": {}},
                ],
                "resolved_precedence": ["pol_1", "pol_2"],
                "policy_count": 2,
                "signature_valid": None,
            }
        ]
        adapter = PolicyPackAdapter(packs=packs)
        ctx = adapter.build_effective_context()
        assert ctx["policies"] == [
            {"policy_id": "pol_1", "precedence": 1, "rules": {}},
            {"policy_id": "pol_2", "precedence": 2, "rules": {}},
        ]
        assert ctx["resolved_precedence"] == ["pol_1", "pol_2"]
        assert ctx["policy_count"] == 2

    def test_override_in_policy_context_wins(self):
        adapter = PolicyPackAdapter(packs=[])
        ctx = adapter.build_effective_context(
            policy_context={"required_classification": "public"},
        )
        assert ctx["required_classification"] == "public"

    def test_adapter_classification_override_wins_over_policy_context(self):
        adapter = PolicyPackAdapter(packs=[])
        ctx = adapter.build_effective_context(
            required_classification="restricted",
            policy_context={"required_classification": "public"},
        )
        # Explicit kwarg override takes precedence over policy_context field
        assert ctx["required_classification"] == "restricted"

    def test_empty_adapter_empty_policies(self):
        adapter = PolicyPackAdapter(packs=[])
        ctx = adapter.build_effective_context()
        assert ctx["policies"] == []
        assert ctx["resolved_precedence"] == []
        assert ctx["policy_count"] == 0

    def test_deterministic_same_call_twice(self):
        packs = [
            {
                "pack_id": "det",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "z", "precedence": 99, "rules": {}},
                    {"policy_id": "a", "precedence": 1, "rules": {}},
                ],
                "resolved_precedence": ["a", "z"],
                "policy_count": 2,
                "signature_valid": None,
            }
        ]
        adapter = PolicyPackAdapter(packs=packs)
        ctx1 = adapter.build_effective_context(required_classification="confidential", retention_ttl_days=90)
        ctx2 = adapter.build_effective_context(required_classification="confidential", retention_ttl_days=90)
        assert ctx1 == ctx2

    def test_equivalence_to_two_step_call(self):
        """
        build_effective_context(ctx) must produce the same result as:
          step1 = adapter.get_policy_context_for_stage()
          step2 = build_effective_policy_context(ctx, resolved_policies=step1[...], ...)
        """
        packs = [
            {
                "pack_id": "equiv",
                "version": "1.0.0",
                "policies": [{"policy_id": "pol_a", "precedence": 10, "rules": {}}],
                "resolved_precedence": ["pol_a"],
                "policy_count": 1,
                "signature_valid": None,
            }
        ]
        adapter = PolicyPackAdapter(packs=packs)
        step1 = adapter.get_policy_context_for_stage()
        step2 = build_effective_policy_context(
            policy_context={"custom": "val"},
            required_classification="confidential",
            retention_ttl_days=30,
            resolved_policies=step1["policies"],
            resolved_precedence=step1["resolved_precedence"],
            policy_count=step1["policy_count"],
        )
        direct = adapter.build_effective_context(
            policy_context={"custom": "val"},
            required_classification="confidential",
            retention_ttl_days=30,
        )
        assert direct == step2


# ---------------------------------------------------------------------------
# Determinism guarantees
# ---------------------------------------------------------------------------

class TestDeterminism:
    def test_load_pack_idempotent(self, tmp_path):
        """Loading the same pack twice produces identical resolved_precedence."""
        manifest, _ = make_pack(pack_id="idem", version="1.0.0")
        p = write_pack(manifest, tmp_path)
        pack1 = load_policy_pack(p)
        pack2 = load_policy_pack(p)
        assert pack1["resolved_precedence"] == pack2["resolved_precedence"]
        assert pack1["policies"] == pack2["policies"]

    def test_adapter_deterministic_precedence(self):
        """Adapter initialized with same packs always returns same order."""
        packs = [
            {
                "pack_id": "det",
                "version": "1.0.0",
                "policies": [
                    {"policy_id": "z", "precedence": 99, "rules": {}},
                    {"policy_id": "a", "precedence": 1, "rules": {}},
                    {"policy_id": "m", "precedence": 50, "rules": {}},
                ],
                "resolved_precedence": ["a", "m", "z"],
                "policy_count": 3,
                "signature_valid": None,
            }
        ]
        adapter1 = PolicyPackAdapter(packs=packs)
        adapter2 = PolicyPackAdapter(packs=packs)
        assert adapter1.resolved_precedence == adapter2.resolved_precedence
        assert adapter1.get_resolved_policies() == adapter2.get_resolved_policies()


# ---------------------------------------------------------------------------
# I2 — Effective policy_context builder
# ---------------------------------------------------------------------------

class TestBuildEffectivePolicyContext:
    """Tests for build_effective_policy_context (I2)."""

    def test_all_defaults_when_policy_context_is_none(self):
        """None in → fully defaulted context out."""
        ctx = build_effective_policy_context(None)
        assert ctx["required_classification"] == DEFAULT_REQUIRED_CLASSIFICATION
        assert ctx["retention_ttl_days"] == DEFAULT_RETENTION_TTL_DAYS

    def test_all_defaults_when_policy_context_is_empty(self):
        """Empty dict in → fully defaulted context out."""
        ctx = build_effective_policy_context({})
        assert ctx["required_classification"] == DEFAULT_REQUIRED_CLASSIFICATION
        assert ctx["retention_ttl_days"] == DEFAULT_RETENTION_TTL_DAYS

    def test_classification_override_applied(self):
        ctx = build_effective_policy_context(None, required_classification="confidential")
        assert ctx["required_classification"] == "confidential"

    def test_retention_override_applied(self):
        ctx = build_effective_policy_context(None, retention_ttl_days=30)
        assert ctx["retention_ttl_days"] == 30

    def test_invalid_classification_raises(self):
        with pytest.raises(EffectivePolicyContextError, match="not a known classification"):
            build_effective_policy_context(None, required_classification="top_secret")

    def test_invalid_retention_zero_raises(self):
        with pytest.raises(EffectivePolicyContextError, match="positive integer"):
            build_effective_policy_context(None, retention_ttl_days=0)

    def test_invalid_retention_negative_raises(self):
        with pytest.raises(EffectivePolicyContextError, match="positive integer"):
            build_effective_policy_context(None, retention_ttl_days=-1)

    def test_invalid_retention_string_raises(self):
        with pytest.raises(EffectivePolicyContextError, match="positive integer"):
            build_effective_policy_context(None, retention_ttl_days="thirty")

    def test_custom_fields_preserved(self):
        ctx = build_effective_policy_context(
            {"my_custom": "value", "another": 42},
        )
        assert ctx["my_custom"] == "value"
        assert ctx["another"] == 42

    def test_policy_engine_fields_passed_through(self):
        resolved = [{"policy_id": "p1", "precedence": 1, "rules": {}}]
        ctx = build_effective_policy_context(
            None,
            resolved_policies=resolved,
            resolved_precedence=["p1"],
            policy_count=1,
        )
        assert ctx["policies"] == resolved
        assert ctx["resolved_precedence"] == ["p1"]
        assert ctx["policy_count"] == 1

    def test_override_takes_precedence_over_default(self):
        ctx = build_effective_policy_context(
            None,
            required_classification="restricted",
            retention_ttl_days=7,
        )
        assert ctx["required_classification"] == "restricted"
        assert ctx["retention_ttl_days"] == 7

    def test_callers_policy_context_overrides_builtins(self):
        """Caller-supplied required_classification in policy_context wins over default."""
        ctx = build_effective_policy_context(
            policy_context={"required_classification": "public"},
        )
        assert ctx["required_classification"] == "public"

    def test_callers_retention_overrides_builtins(self):
        ctx = build_effective_policy_context(
            policy_context={"retention_ttl_days": 7},
        )
        assert ctx["retention_ttl_days"] == 7

    def test_output_is_dict(self):
        ctx = build_effective_policy_context(None)
        assert isinstance(ctx, dict)

    def test_classification_rank_map_exhaustive(self):
        """Every classification in CLASSIFICATION_RANK is accepted."""
        for classification in CLASSIFICATION_RANK:
            ctx = build_effective_policy_context(
                None,
                required_classification=classification,
            )
            assert ctx["required_classification"] == classification


class TestValidatePolicyContextForDrkSeam:
    """Tests for validate_policy_context_for_drk_seam (I2 seam guard)."""

    def test_require_false_always_passes(self):
        validate_policy_context_for_drk_seam(None, require_policy_context=False)
        validate_policy_context_for_drk_seam({}, require_policy_context=False)
        validate_policy_context_for_drk_seam({"foo": "bar"}, require_policy_context=False)
        # No assertion needed — raises would fail the test

    def test_require_true_none_raises(self):
        with pytest.raises(EffectivePolicyContextError, match="is None"):
            validate_policy_context_for_drk_seam(None, require_policy_context=True)

    def test_require_true_empty_raises(self):
        with pytest.raises(EffectivePolicyContextError, match="empty"):
            validate_policy_context_for_drk_seam({}, require_policy_context=True)

    def test_require_true_missing_required_classification_raises(self):
        ctx = {"retention_ttl_days": 365}
        with pytest.raises(EffectivePolicyContextError, match="required_classification"):
            validate_policy_context_for_drk_seam(ctx, require_policy_context=True)

    def test_require_true_missing_retention_ttl_raises(self):
        ctx = {"required_classification": "internal"}
        with pytest.raises(EffectivePolicyContextError, match="retention_ttl_days"):
            validate_policy_context_for_drk_seam(ctx, require_policy_context=True)

    def test_require_true_both_present_passes(self):
        ctx = {
            "required_classification": "internal",
            "retention_ttl_days": 365,
        }
        validate_policy_context_for_drk_seam(ctx, require_policy_context=True)
        # No assertion needed — raises would fail the test

    def test_require_true_with_policy_engine_fields_passes(self):
        ctx = {
            "required_classification": "internal",
            "retention_ttl_days": 365,
            "policies": [{"policy_id": "p1", "precedence": 1, "rules": {}}],
            "resolved_precedence": ["p1"],
            "policy_count": 1,
        }
        validate_policy_context_for_drk_seam(ctx, require_policy_context=True)


class TestEffectivePolicyContextDeterminism:
    """Determinism tests for build_effective_policy_context (I2)."""

    def test_same_inputs_produce_same_output_twice(self):
        ctx1 = build_effective_policy_context(
            None,
            required_classification="confidential",
            retention_ttl_days=90,
            resolved_precedence=["p1", "p2"],
            policy_count=2,
        )
        ctx2 = build_effective_policy_context(
            None,
            required_classification="confidential",
            retention_ttl_days=90,
            resolved_precedence=["p1", "p2"],
            policy_count=2,
        )
        assert ctx1 == ctx2

    def test_none_policy_context_deterministic(self):
        """Calling with None twice yields identical contexts."""
        ctx1 = build_effective_policy_context(None)
        ctx2 = build_effective_policy_context(None)
        assert ctx1 == ctx2

    def test_policy_context_order_keys_deterministic(self):
        """Key-insertion order in policy_context doesn't affect output equality."""
        ctx1 = build_effective_policy_context({"a": 1, "b": 2})
        ctx2 = build_effective_policy_context({"b": 2, "a": 1})
        assert ctx1 == ctx2

    def test_no_randomness_in_output(self):
        """Run 100 times; all outputs identical to first."""
        results = [
            build_effective_policy_context(None)
            for _ in range(100)
        ]
        assert all(r == results[0] for r in results)

    def test_resolved_policies_order_deterministic(self):
        """Resolved policies list is preserved verbatim; order is caller responsibility."""
        policies = [
            {"policy_id": "z", "precedence": 99, "rules": {}},
            {"policy_id": "a", "precedence": 1, "rules": {}},
        ]
        ctx = build_effective_policy_context(None, resolved_policies=policies)
        assert ctx["policies"] == policies

    def test_validation_deterministic_pass(self):
        """Validation always passes or always raises for same inputs."""
        valid_ctx = {
            "required_classification": "internal",
            "retention_ttl_days": 365,
        }
        for _ in range(10):
            validate_policy_context_for_drk_seam(valid_ctx, require_policy_context=True)
        # No raises → all passed

    def test_validation_deterministic_fail(self):
        """Validation always raises for same invalid inputs."""
        for _ in range(10):
            with pytest.raises(EffectivePolicyContextError):
                validate_policy_context_for_drk_seam({}, require_policy_context=True)
