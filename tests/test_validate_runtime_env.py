"""
Tests for scripts/validate_runtime_env.py

Run with: pytest tests/test_validate_runtime_env.py -v
"""

import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

# Ensure the script is importable (it is a single-file module, not a package)
REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

# Import the module-under-test (guards against import-time SyntaxErrors)
import importlib.util
spec = importlib.util.spec_from_file_location("validate_runtime_env", REPO_ROOT / "scripts" / "validate_runtime_env.py")
vrv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vrv)


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def run_check(env: dict[str, str | None], var: str, category: str, description: str):
    """Call check_var with a mocked os.environ."""
    with patch.dict(os.environ, env, clear=True):
        return vrv.check_var(var, category, description)


# ---------------------------------------------------------------------------
# Test: REQUIRED key missing → RED
# ---------------------------------------------------------------------------

class TestRequiredMissing:
    @pytest.mark.parametrize("var", ["ORTUS_API_KEY", "E3_LEDGER_API_KEY"])
    def test_required_missing_returns_red(self, var):
        status, name, detail = run_check({}, var, "REQUIRED", "test description")
        assert status == "RED"
        assert "not set" in detail

    def test_optional_missing_returns_yellow(self):
        status, name, detail = run_check({}, "ORTUS_API_KEY_AUDIT", "OPTIONAL", "audit key")
        assert status == "YELLOW"
        assert "not set" in detail

    def test_provider_missing_returns_yellow(self):
        status, name, detail = run_check({}, "OPENAI_API_KEY", "PROVIDER", "openai key")
        assert status == "YELLOW"
        assert "not set" in detail


# ---------------------------------------------------------------------------
# Test: REQUIRED key present and clean → GREEN
# ---------------------------------------------------------------------------

class TestCleanValues:
    @pytest.mark.parametrize("var", [
        "ORTUS_API_KEY",
        "E3_LEDGER_API_KEY",
        "E4_GATE_API_KEY",
        "OPENAI_API_KEY",
    ])
    def test_valid_key_returns_green(self, var):
        # Use "prod" to avoid triggering the "dev/test/staging/local" warning pattern
        status, name, detail = run_check({var: "sk-valid-prod-key-12345"}, var, "REQUIRED", "test")
        assert status == "GREEN"

    def test_longer_key_value_is_accepted(self):
        status, _, _ = run_check(
            {"ORTUS_API_KEY": "sk-org-ortus-prod-" + "a" * 64},
            "ORTUS_API_KEY",
            "REQUIRED",
            "test",
        )
        assert status == "GREEN"


# ---------------------------------------------------------------------------
# Test: Placeholder / sentinel values → RED
# ---------------------------------------------------------------------------

class TestPlaceholderValues:
    @pytest.mark.parametrize("value", [
        "",
        "CHANGE_ME",
        "${PLACEHOLDER}",
        "TODO",
        "FIXME",
        "YOUR_KEY_HERE",
        "your-api-key-here",
        "none",
        "null",
    ])
    def test_placeholder_returns_red_for_required(self, value):
        status, _, detail = run_check(
            {"ORTUS_API_KEY": value},
            "ORTUS_API_KEY",
            "REQUIRED",
            "orchestration key",
        )
        assert status == "RED", f"Expected RED for value {value!r}, got {status}"
        if value == "":
            # Empty string is treated as missing for REQUIRED, not a placeholder
            assert "not set" in detail.lower()
        else:
            assert "placeholder" in detail.lower()


# ---------------------------------------------------------------------------
# Test: Warning patterns → YELLOW for REQUIRED / INTERNAL
# ---------------------------------------------------------------------------

class TestWarningPatterns:
    @pytest.mark.parametrize("pattern", ["dev", "test", "staging", "local"])
    def test_dev_pattern_returns_yellow_for_required(self, pattern):
        status, _, detail = run_check(
            {"ORTUS_API_KEY": f"sk-valid-key-{pattern}-123"},
            "ORTUS_API_KEY",
            "REQUIRED",
            "orchestration key",
        )
        assert status == "YELLOW"
        assert "warning pattern" in detail.lower()

    @pytest.mark.parametrize("pattern", ["dev", "test"])
    def test_dev_pattern_returns_yellow_for_internal(self, pattern):
        status, _, detail = run_check(
            {"E3_LEDGER_API_KEY": f"key-{pattern}-env"},
            "E3_LEDGER_API_KEY",
            "INTERNAL",
            "ledger key",
        )
        assert status == "YELLOW"

    def test_dev_pattern_returns_green_for_provider(self):
        """Provider keys in dev mode are informational, not a warning."""
        status, _, _ = run_check(
            {"OPENAI_API_KEY": "sk-key-dev-environment"},
            "OPENAI_API_KEY",
            "PROVIDER",
            "openai key",
        )
        assert status == "GREEN"


# ---------------------------------------------------------------------------
# Test: colourise() and TTY handling
# ---------------------------------------------------------------------------

class TestColourise:
    def test_non_tty_strips_colour(self):
        with patch.object(vrv, "TTY", False):
            line = vrv.colourise("RED", "foo")
        assert "\033" not in line

    def test_tty_wraps_in_colour_codes(self):
        with patch.object(vrv, "TTY", True):
            line = vrv.colourise("GREEN", "bar")
        assert "[GREEN]" in line
        assert "\033[32m" in line

    def test_unknown_status_no_colour(self):
        with patch.object(vrv, "TTY", True):
            line = vrv.colourise("BOGUS", "baz")
        assert "baz" in line
        assert "\033" not in line


# ---------------------------------------------------------------------------
# Test: main() exit codes
# ---------------------------------------------------------------------------

class TestMainExitCodes:
    def test_all_green_returns_zero(self):
        clean_env = {var: "sk-test-key-abc123" for var, _, _ in vrv.REQUIRED_VARS}
        with patch.dict(os.environ, clean_env, clear=True):
            rc = vrv.main()
        assert rc == 0

    def test_missing_required_returns_one(self):
        # Start clean, then remove ORTUS_API_KEY so it becomes missing
        clean_env = {var: "sk-test-key-abc123" for var, _, _ in vrv.REQUIRED_VARS}
        clean_env.pop("ORTUS_API_KEY", None)
        with patch.dict(os.environ, clean_env, clear=True):
            rc = vrv.main()
        assert rc == 1

    def test_only_yellows_returns_zero(self):
        """Yellows are non-fatal but should still warn."""
        # Provide safe values for all REQUIRED vars so no REDs are triggered.
        # Provider keys get a "dev" suffix to generate YELLOW without RED.
        # Optional vars left unset → YELLOW.
        env = {}
        for var, cat, _ in vrv.REQUIRED_VARS:
            if cat == "REQUIRED":
                env[var] = "sk-ortus-prod-key-abcdef123456"
            elif cat == "INTERNAL":
                env[var] = "sk-internal-prod-key-abcdef123456"
            elif cat == "PROVIDER":
                env[var] = "sk-key-in-dev-environment"  # "dev" → YELLOW
            # OPTIONAL vars: leave unset → YELLOW
        with patch.dict(os.environ, env, clear=True):
            rc = vrv.main()
        assert rc == 0  # YELLOW is non-fatal


# ---------------------------------------------------------------------------
# Test: exact RED for specific misconfigured required vars
# ---------------------------------------------------------------------------

class TestSpecificMisconfigs:
    def test_empty_ortus_key_is_red(self):
        status, _, _ = run_check({"ORTUS_API_KEY": ""}, "ORTUS_API_KEY", "REQUIRED", "orchestration")
        assert status == "RED"

    def test_e3_ledger_key_placeholder_is_red(self):
        status, _, _ = run_check({"E3_LEDGER_API_KEY": "TODO"}, "E3_LEDGER_API_KEY", "INTERNAL", "ledger")
        assert status == "RED"

    def test_e4_gate_key_placeholder_is_red(self):
        status, _, _ = run_check({"E4_GATE_API_KEY": "CHANGE_ME"}, "E4_GATE_API_KEY", "INTERNAL", "gate")
        assert status == "RED"

    def test_azure_key_placeholder_is_red(self):
        status, _, _ = run_check({"AZURE_OPENAI_API_KEY": "${PLACEHOLDER}"}, "AZURE_OPENAI_API_KEY", "PROVIDER", "azure")
        assert status == "RED"
