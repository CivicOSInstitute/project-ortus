"""
Tests for E4 Integration Gate CLI (scripts/e4_gate.py).

Run with:  pytest tests/test_e4_gate_cli.py -v
"""

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

# Resolve the ortus source path once for all tests
ORTUS_ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ORTUS_ROOT / "scripts" / "e4_gate.py"
PYTEST_ROOT = ORTUS_ROOT / "tests"


def _run_cli(args: list[str], capture_output=True) -> subprocess.CompletedProcess:
    """Run e4_gate.py and return the CompletedProcess."""
    cmd = [sys.executable, str(CLI_SCRIPT)] + args
    return subprocess.run(
        cmd,
        capture_output=capture_output,
        text=True,
        cwd=str(ORTUS_ROOT),
    )


# ---------------------------------------------------------------------------
# Exit-code tests
# ---------------------------------------------------------------------------

class TestExitCodes:
    """CLI exits with correct status codes."""

    def test_verdict_accept_exits_zero(self):
        """accept verdict → exit 0 (pass)"""
        r = _run_cli(["verdict", '{"status":"accept","reason_codes":[],"review_id":"rev_test"}'])
        assert r.returncode == 0, f"stdout={r.stdout}\nstderr={r.stderr}"

    def test_verdict_reject_exits_one(self):
        """reject verdict → exit 1 (block)"""
        r = _run_cli(["verdict", '{"status":"reject","reason_codes":["POL003"],"review_id":"rev_test"}'])
        assert r.returncode == 1, f"stdout={r.stdout}\nstderr={r.stderr}"

    def test_verdict_needs_review_blocks_exits_one(self):
        """needs_review verdict with GVN002 (review_required) → exit 1 (block)"""
        r = _run_cli(["verdict", '{"status":"needs_review","reason_codes":["GVN002"],"review_id":"rev_test"}'])
        assert r.returncode == 1, f"stdout={r.stdout}\nstderr={r.stderr}"

    def test_verdict_needs_review_informational_exits_zero(self):
        """needs_review verdict with QLT001 (informational) → exit 0 (pass)"""
        r = _run_cli(["verdict", '{"status":"needs_review","reason_codes":["QLT001"],"review_id":"rev_test"}'])
        assert r.returncode == 0, f"stdout={r.stdout}\nstderr={r.stderr}"

    def test_missing_subcommand_exits_two(self):
        """No subcommand → exit 2 (usage)"""
        r = _run_cli([])
        assert r.returncode == 2

    def test_invalid_json_exits_two(self):
        """Malformed JSON verdict → exit 2 (usage)"""
        r = _run_cli(["verdict", "not valid json"])
        assert r.returncode == 2, f"stdout={r.stdout}\nstderr={r.stderr}"
        assert "error" in r.stdout.lower() or "error" in r.stderr.lower()

    def test_missing_verdict_exits_two(self):
        """No verdict argument → exit 2 (usage)"""
        r = _run_cli(["verdict"])
        assert r.returncode == 2

    def test_artifact_clean_exits_zero(self):
        """Clean artifact through pipeline → exit 0 (pass)"""
        # Artifact must conform to artifact.schema.json: day, name, phase, status, owner, created_at
        clean_artifact = json.dumps({
            "day": 1,
            "name": "test-artifact",
            "phase": "foundations",
            "status": "complete",
            "owner": "test-owner",
            "created_at": "2026-03-26T12:00:00Z",
        })
        r = _run_cli(["artifact", clean_artifact])
        assert r.returncode == 0, f"stdout={r.stdout}\nstderr={r.stderr}"

    def test_artifact_pii_exits_one(self):
        """PII artifact → exit 1 (block)"""
        # Schema-conformant artifact with PII content in notes field
        pii_artifact = json.dumps({
            "day": 1,
            "name": "contact-list",
            "phase": "foundations",
            "status": "complete",
            "owner": "test-owner",
            "created_at": "2026-03-26T12:00:00Z",
            "notes": "John Doe, SSN: 123-45-6789, john.doe@example.com",
        })
        r = _run_cli(["artifact", pii_artifact])
        assert r.returncode == 1, f"stdout={r.stdout}\nstderr={r.stderr}"


# ---------------------------------------------------------------------------
# Structured JSON output tests
# ---------------------------------------------------------------------------

class TestJsonOutput:
    """--json-output produces valid, complete JSON."""

    def _parse_json(self, stdout: str) -> dict:
        return json.loads(stdout)

    def test_verdict_accept_json_structure(self):
        r = _run_cli(["--json-output", "verdict",
                       '{"status":"accept","reason_codes":["UNK001"],"review_id":"rev_j"}'])
        assert r.returncode == 0
        d = self._parse_json(r.stdout)
        assert d["decision"] == "pass"
        assert d["passed"] is True
        assert d["verdict_status"] == "accept"
        assert isinstance(d["reason_codes"], list)
        assert isinstance(d["reason"], str)
        assert isinstance(d["review_id"], str)
        assert "audit_record" in d
        assert "audit_id" in d["audit_record"]
        assert "audit_record_digest" in d["audit_record"]
        assert "gate_action" in d
        assert "gate_action_reason_codes" in d
        assert "informational_route" in d

    def test_verdict_reject_json_structure(self):
        r = _run_cli(["--json-output", "verdict",
                       '{"status":"reject","reason_codes":["POL003"],"review_id":"rev_jr"}'])
        assert r.returncode == 1
        d = self._parse_json(r.stdout)
        assert d["decision"] == "block"
        assert d["passed"] is False
        assert d["verdict_status"] == "reject"
        assert "POL003" in d["reason_codes"]
        assert d["gate_action"] == "always_block"
        assert d["gate_action_reason_codes"] == ["POL003"]
        assert d["audit_record"]["gate_action_reason_codes"] == ["POL003"]
        assert d["informational_route"] is False

    def test_verdict_informational_qlt001_json_structure(self):
        r = _run_cli(["--json-output", "verdict",
                       '{"status":"needs_review","reason_codes":["QLT001"],"review_id":"rev_jq"}'])
        assert r.returncode == 0
        d = self._parse_json(r.stdout)
        assert d["decision"] == "pass"
        assert d["passed"] is True
        assert d["gate_action"] == "informational"
        assert d["informational_route"] is True

    def test_artifact_clean_json_structure(self):
        # Artifact must conform to artifact.schema.json
        clean = json.dumps({
            "day": 1,
            "name": "test-clean",
            "phase": "foundations",
            "status": "complete",
            "owner": "test-owner",
            "created_at": "2026-03-26T12:00:00Z",
        })
        r = _run_cli(["--json-output", "artifact", clean])
        assert r.returncode == 0
        d = self._parse_json(r.stdout)
        assert d["decision"] == "pass"
        assert "audit_record" in d
        assert "gate_action" in d["audit_record"]

    def test_artifact_pii_json_structure(self):
        # Schema-conformant artifact with PII in notes
        pii = json.dumps({
            "day": 1,
            "name": "contact-list",
            "phase": "foundations",
            "status": "complete",
            "owner": "test-owner",
            "created_at": "2026-03-26T12:00:00Z",
            "notes": "John Doe, SSN: 123-45-6789, john.doe@example.com",
        })
        r = _run_cli(["--json-output", "artifact", pii])
        assert r.returncode == 1
        d = self._parse_json(r.stdout)
        assert d["decision"] == "block"
        assert "POL003" in d["reason_codes"]
        assert d["gate_action"] == "always_block"

    def test_json_output_error_includes_type(self):
        r = _run_cli(["--json-output", "verdict", "not json"])
        assert r.returncode == 2
        d = self._parse_json(r.stdout)
        assert "error" in d
        assert d["type"] == "usage"


# ---------------------------------------------------------------------------
# Human-readable output tests
# ---------------------------------------------------------------------------

class TestHumanOutput:
    """Default output is human-readable and contains key fields."""

    def test_verdict_accept_contains_pass(self):
        r = _run_cli(["verdict", '{"status":"accept","reason_codes":[],"review_id":"rev_h"}'])
        assert r.returncode == 0
        assert "[PASS]" in r.stdout
        assert "accept" in r.stdout

    def test_verdict_reject_contains_block(self):
        r = _run_cli(["verdict", '{"status":"reject","reason_codes":["POL003"],"review_id":"rev_h2"}'])
        assert r.returncode == 1
        assert "[BLOCK]" in r.stdout
        assert "reject" in r.stdout

    def test_audit_id_present_in_human_output(self):
        r = _run_cli(["verdict", '{"status":"accept","reason_codes":[],"review_id":"rev_h3"}'])
        assert "audit" in r.stdout.lower()
        assert r.stdout.count("audit") >= 1


# ---------------------------------------------------------------------------
# CLI argument tests
# ---------------------------------------------------------------------------

class TestCliArguments:
    """CLI arguments are parsed and passed through correctly."""

    def test_verdict_with_ref(self):
        r = _run_cli([
            "--json-output",
            "verdict",
            '{"status":"accept","reason_codes":[],"review_id":"rev_ref"}',
            "--ref", "artifacts/my-doc.json",
        ])
        assert r.returncode == 0
        d = json.loads(r.stdout)
        assert d["reviewed_artifact_ref"] == "artifacts/my-doc.json"
        assert d["audit_record"]["reviewed_artifact_ref"] == "artifacts/my-doc.json"

    def test_artifact_with_ref(self):
        clean = json.dumps({
            "day": 1, "name": "test-ref", "phase": "foundations",
            "status": "complete", "owner": "test-owner",
            "created_at": "2026-03-26T12:00:00Z",
        })
        r = _run_cli([
            "--json-output", "artifact", clean,
            "--ref", "artifacts/test-doc.json",
        ])
        assert r.returncode == 0
        d = json.loads(r.stdout)
        assert d["reviewed_artifact_ref"] == "artifacts/test-doc.json"

    def test_artifact_with_policy_context(self):
        clean = json.dumps({
            "day": 1, "name": "test-pol", "phase": "foundations",
            "status": "complete", "owner": "test-owner",
            "created_at": "2026-03-26T12:00:00Z",
        })
        policy = json.dumps({"required_classification": "internal", "retention_ttl_days": 365})
        r = _run_cli([
            "--json-output", "artifact", clean,
            "--policy", policy,
        ])
        assert r.returncode == 0

    def test_artifact_with_require_policy_context_fails_without_policy(self):
        clean = json.dumps({
            "day": 1, "name": "test-nopol", "phase": "foundations",
            "status": "complete", "owner": "test-owner",
            "created_at": "2026-03-26T12:00:00Z",
        })
        r = _run_cli([
            "--json-output", "artifact", clean,
            "--require-policy-context",
        ])
        # FailSafeRejection should propagate → block
        assert r.returncode == 1

    def test_artifact_with_require_evidence_refs_missing_ref_fails(self):
        clean = json.dumps({
            "day": 1, "name": "test-evref", "phase": "foundations",
            "status": "complete", "owner": "test-owner",
            "created_at": "2026-03-26T12:00:00Z",
        })
        r = _run_cli([
            "--json-output", "artifact", clean,
            "--require-evidence-refs",
        ])
        # Missing evidence ref + require-evidence-refs → block via GVN003
        assert r.returncode == 1
        d = json.loads(r.stdout)
        assert "GVN003" in d["reason_codes"]


# ---------------------------------------------------------------------------
# File-argument support (@file syntax)
# ---------------------------------------------------------------------------

class TestFileArguments:
    """Verdict/artifact arguments can be loaded from files via @file syntax (future)."""

    def test_verdict_loaded_from_file_path(self, tmp_path):
        """Passing a file path as VERDICT argument loads it as JSON."""
        f = tmp_path / "verdict.json"
        f.write_text('{"status":"accept","reason_codes":["UNK001"],"review_id":"rev_file"}')
        r = _run_cli(["--json-output", "verdict", str(f)])
        assert r.returncode == 0
        d = json.loads(r.stdout)
        assert d["verdict_status"] == "accept"
        assert d["review_id"] == "rev_file"


# ---------------------------------------------------------------------------
# Backward compatibility: existing behavior unchanged
# ---------------------------------------------------------------------------

class TestBackwardCompatibility:
    """CLI must not change behavior of existing evaluate_gate / evaluate_gate_with_verdict."""

    def test_gate_functions_unchanged(self):
        """evaluate_gate and evaluate_gate_with_verdict produce same results as before CLI."""
        import sys
        sys.path.insert(0, str(ORTUS_ROOT / "src"))
        from e4_integration_gate import evaluate_gate, evaluate_gate_with_verdict

        verdict = {"status": "reject", "reason_codes": ["POL003"], "review_id": "rev_bc"}
        result = evaluate_gate_with_verdict(verdict=verdict, reviewed_artifact_ref="artifacts/test.json")
        assert result.passed is False
        assert result.decision == "block"
        assert "POL003" in result.reason_codes

    def test_artifact_accept_still_passes(self):
        """Clean artifact via evaluate_gate (not CLI) still passes."""
        import sys
        sys.path.insert(0, str(ORTUS_ROOT / "src"))
        from e4_integration_gate import evaluate_gate

        clean = {
            "day": 1,
            "name": "test-bc-pass",
            "phase": "foundations",
            "status": "complete",
            "owner": "test-owner",
            "created_at": "2026-03-26T12:00:00Z",
        }
        result = evaluate_gate(
            artifact=clean,
            reviewed_artifact_ref="artifacts/doc.json",
            policy_context={"required_classification": "internal", "retention_ttl_days": 365},
            require_policy_context=True,
            require_evidence_refs=False,
        )
        assert result.passed is True
        assert result.decision == "pass"

    def test_json_mode_no_extra_output(self):
        """--json-output suppresses stderr / non-JSON stdout."""
        r = _run_cli(["--json-output", "verdict",
                       '{"status":"accept","reason_codes":[],"review_id":"rev_jm"}'])
        assert r.returncode == 0
        # stdout should be clean JSON (starts with {)
        assert r.stdout.strip().startswith("{")
        # stderr should be empty
        assert r.stderr == ""


# ---------------------------------------------------------------------------
# Strict vs compatibility-mode schema validation tests
# ---------------------------------------------------------------------------

class TestSchemaValidationModes:
    """
    Tests for --strict-validation vs --compatibility-mode behavior.

    Default: --strict-validation (backward-compatible gate logic).
    Core rule preserved in both modes: reject/needs_review verdicts MUST
    have at least one reason code; this is never relaxed.
    """

    # --- strict-validation (default) ---

    def test_strict_accept_empty_codes_passes_schema(self):
        """Strict + accept verdict with empty reason_codes → valid (clean pass)."""
        v = '{"status":"accept","reason_codes":[],"review_id":"rev_strict_ok","emitted_at":"2026-03-27T00:00:00Z"}'
        r = _run_cli(["--json-output", "verdict", "--validate-schema", v])
        assert r.returncode == 0, f"stderr={r.stderr}\nstdout={r.stdout}"

    def test_strict_accept_with_codes_passes_schema(self):
        """Strict + accept verdict with populated reason_codes → valid."""
        v = '{"status":"accept","reason_codes":["UNK001"],"review_id":"rev_strict_rc","emitted_at":"2026-03-27T00:00:00Z"}'
        r = _run_cli(["--json-output", "verdict", "--validate-schema", v])
        assert r.returncode == 0, f"stderr={r.stderr}\nstdout={r.stdout}"

    def test_strict_reject_empty_codes_fails_schema(self):
        """Strict + reject verdict with empty reason_codes → validation error (core gate rule)."""
        v = '{"status":"reject","reason_codes":[],"review_id":"rev_strict_rj","emitted_at":"2026-03-27T00:00:00Z"}'
        r = _run_cli(["--json-output", "verdict", "--validate-schema", v])
        assert r.returncode == 2, f"expected usage error, got {r.returncode}"
        d = json.loads(r.stdout)
        assert "error" in d
        assert "reason code" in d["error"].lower() or "reason_code" in d["error"].lower()

    def test_strict_needs_review_empty_codes_fails_schema(self):
        """Strict + needs_review verdict with empty reason_codes → validation error."""
        v = '{"status":"needs_review","reason_codes":[],"review_id":"rev_strict_nr","emitted_at":"2026-03-27T00:00:00Z"}'
        r = _run_cli(["--json-output", "verdict", "--validate-schema", v])
        assert r.returncode == 2, f"expected usage error, got {r.returncode}"
        d = json.loads(r.stdout)
        assert "error" in d

    # --- compatibility mode ---

    def test_compat_accept_empty_codes_passes_schema(self):
        """Compat + accept verdict with empty reason_codes → valid (legacy accepted)."""
        v = '{"status":"accept","reason_codes":[],"review_id":"rev_compat_ok","emitted_at":"2026-03-27T00:00:00Z"}'
        r = _run_cli(["--json-output", "verdict", "--validate-schema",
                       "--compatibility-mode", v])
        assert r.returncode == 0, f"stderr={r.stderr}\nstdout={r.stdout}"

    def test_compat_accept_with_codes_passes_schema(self):
        """Compat + accept verdict with populated reason_codes → valid."""
        v = '{"status":"accept","reason_codes":["QLT001"],"review_id":"rev_compat_rc","emitted_at":"2026-03-27T00:00:00Z"}'
        r = _run_cli(["--json-output", "verdict", "--validate-schema",
                       "--compatibility-mode", v])
        assert r.returncode == 0, f"stderr={r.stderr}\nstdout={r.stdout}"

    def test_compat_reject_empty_codes_gate_blocks(self):
        """Compat mode does NOT relax core gate rule: reject + empty codes → gate blocks.

        Compatibility mode only skips the strict anyOf post-check for accept+empty
        verdicts. It does NOT suppress gate logic. A reject verdict always blocks
        regardless of reason_codes presence — the gate sees status='reject' and
        returns 'always_block'. This is the key safety invariant.
        """
        v = '{"status":"reject","reason_codes":[],"review_id":"rev_compat_rj","emitted_at":"2026-03-27T00:00:00Z"}'
        r = _run_cli(["--json-output", "verdict", "--validate-schema",
                       "--compatibility-mode", v])
        # Schema passes (compat mode skips strict anyOf post-check)
        # Gate blocks: reject verdict always produces 'always_block' action
        assert r.returncode == 1, f"expected gate block, got {r.returncode}"
        d = json.loads(r.stdout)
        assert d["decision"] == "block"
        assert d["verdict_status"] == "reject"
        assert d["gate_action"] == "always_block"

    def test_compat_needs_review_empty_codes_passes_schema_but_gate_informational(self):
        """Compat mode: needs_review + empty codes passes schema but gate uses informational action.

        In compatibility mode, schema validation does not enforce the anyOf post-check,
        so needs_review+empty passes. The gate then processes it: no reason codes →
        informational action → informational route (pass). The gate does NOT block it.
        Note: the verdict is not 'blocked' by gate action, it is 'informational' which
        is not a blocking route.
        """
        v = '{"status":"needs_review","reason_codes":[],"review_id":"rev_compat_nr","emitted_at":"2026-03-27T00:00:00Z"}'
        r = _run_cli(["--json-output", "verdict", "--validate-schema",
                       "--compatibility-mode", v])
        # Schema passes (compatibility mode skips strict anyOf check)
        # Gate action = informational (no codes → informational route, not blocking)
        assert r.returncode == 0, f"expected informational route (pass), got {r.returncode}"
        d = json.loads(r.stdout)
        assert d["decision"] == "pass"
        assert d["gate_action"] == "informational"
        assert d["gate_action_reason_codes"] == ["UNK001"]
        assert d["audit_record"]["gate_action_reason_codes"] == ["UNK001"]
        assert d["informational_route"] is True

    # --- default = strict (backward-compatible) ---

    def test_default_is_strict_accept_empty(self):
        """Without explicit mode flag, accept+empty codes is valid (backward-compatible)."""
        v = '{"status":"accept","reason_codes":[],"review_id":"rev_def_ok","emitted_at":"2026-03-27T00:00:00Z"}'
        r = _run_cli(["--json-output", "verdict", "--validate-schema", v])
        assert r.returncode == 0, f"stderr={r.stderr}\nstdout={r.stdout}"

    def test_default_is_strict_reject_empty_fails(self):
        """Without explicit mode flag, reject+empty codes fails (backward-compatible)."""
        v = '{"status":"reject","reason_codes":[],"review_id":"rev_def_rj","emitted_at":"2026-03-27T00:00:00Z"}'
        r = _run_cli(["--json-output", "verdict", "--validate-schema", v])
        assert r.returncode == 2, f"expected usage error, got {r.returncode}"
        d = json.loads(r.stdout)
        assert "error" in d

    # --- gate decision unaffected by validation mode ---

    def test_compat_mode_gate_decision_unchanged(self):
        """Compatibility mode only affects schema validation, not gate decision.

        A reject verdict with reason codes should block regardless of mode.
        """
        v = '{"status":"reject","reason_codes":["POL003"],"review_id":"rev_gate","emitted_at":"2026-03-27T00:00:00Z"}'
        r = _run_cli(["--json-output", "verdict", "--validate-schema",
                       "--compatibility-mode", v])
        assert r.returncode == 1, f"gate should block reject verdict regardless of mode"
        d = json.loads(r.stdout)
        assert d["decision"] == "block"
        assert d["verdict_status"] == "reject"

    def test_compat_mode_accept_pass_gate_unchanged(self):
        """Compat mode: accept verdict (empty or with codes) should pass the gate."""
        v = '{"status":"accept","reason_codes":[],"review_id":"rev_gate_acc","emitted_at":"2026-03-27T00:00:00Z"}'
        r = _run_cli(["--json-output", "verdict", "--validate-schema",
                       "--compatibility-mode", v])
        assert r.returncode == 0, f"gate should pass accept verdict in compat mode"
        d = json.loads(r.stdout)
        assert d["decision"] == "pass"


# ---------------------------------------------------------------------------
# Smoke test: CLI is executable
# ---------------------------------------------------------------------------

class TestSmoke:
    def test_cli_script_exists(self):
        assert CLI_SCRIPT.exists()

    def test_cli_script_is_valid_python(self):
        r = subprocess.run(
            [sys.executable, "-m", "py_compile", str(CLI_SCRIPT)],
            capture_output=True, text=True,
        )
        assert r.returncode == 0, f"compile error: {r.stderr}"

    def test_help_output(self):
        r = _run_cli(["--help"])
        assert r.returncode == 0
        assert "E4" in r.stdout or "integration" in r.stdout.lower()

    def test_verdict_help(self):
        r = _run_cli(["verdict", "--help"])
        assert r.returncode == 0
        # Help should document compatibility mode
        assert "compatibility" in r.stdout.lower()

    def test_artifact_help(self):
        r = _run_cli(["artifact", "--help"])
        assert r.returncode == 0

    def test_help_documents_compatibility_mode(self):
        # Compatibility mode is documented in subcommand help, not parent help
        r = _run_cli(["verdict", "--help"])
        assert "compatibility" in r.stdout.lower()


# ---------------------------------------------------------------------------
