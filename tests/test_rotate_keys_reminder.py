"""
tests/test_rotate_keys_reminder.py
==================================
Determinism and parser tests for rotate_keys_reminder.py.

Tests cover:
  - YAML and JSON policy file parsing
  - Status classification: OVERDUE / WARNING / OK / UNKNOWN
  - Env-var filter selectivity
  - State file read/write
  - JSON output determinism (stable sort, no random noise)
  - --update-state
  - CLI exit codes
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

# Path to the script under test
SCRIPT = Path(__file__).parent.parent / "scripts" / "rotate_keys_reminder.py"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def minimal_policy(tmp_path: Path) -> Path:
    """A minimal valid YAML policy with one key, 90-day cadence, 14-day warning."""
    p = tmp_path / "policy.yaml"
    p.write_text(
        yaml.dump({
            "version": "1.0",
            "rotation_cadence": [
                {
                    "env_var": "TEST_API_KEY",
                    "cadence_days": 90,
                    "warning_days": 14,
                    "owner": "platform-ops",
                    "store": "vault",
                    "store_path": "secret/ortus/test",
                    "enabled": True,
                    "notes": "Test key",
                }
            ],
        }),
        encoding="utf-8",
    )
    return p


@pytest.fixture
def multi_key_policy(tmp_path: Path) -> Path:
    """Policy with four keys spanning OVERDUE, WARNING, OK, UNKNOWN states."""
    p = tmp_path / "policy_multi.yaml"
    p.write_text(
        yaml.dump({
            "version": "1.0",
            "rotation_cadence": [
                {
                    "env_var": "OVERDUE_KEY",
                    "cadence_days": 90,
                    "warning_days": 14,
                    "owner": "ops",
                    "store": "vault",
                    "store_path": "secret/ortus/overdue",
                    "enabled": True,
                    "notes": "Overdue key",
                },
                {
                    "env_var": "WARNING_KEY",
                    "cadence_days": 90,
                    "warning_days": 14,
                    "owner": "ops",
                    "store": "vault",
                    "store_path": "secret/ortus/warning",
                    "enabled": True,
                    "notes": "Warning key",
                },
                {
                    "env_var": "OK_KEY",
                    "cadence_days": 90,
                    "warning_days": 14,
                    "owner": "ops",
                    "store": "vault",
                    "store_path": "secret/ortus/ok",
                    "enabled": True,
                    "notes": "OK key",
                },
                {
                    "env_var": "UNKNOWN_KEY",
                    "cadence_days": 90,
                    "warning_days": 14,
                    "owner": "ops",
                    "store": "vault",
                    "store_path": "secret/ortus/unknown",
                    "enabled": True,
                    "notes": "Unknown key",
                },
            ],
        }),
        encoding="utf-8",
    )
    return p


@pytest.fixture
def empty_state(tmp_path: Path) -> Path:
    """An empty rotation state file."""
    s = tmp_path / "state.json"
    s.write_text(json.dumps({}), encoding="utf-8")
    return s


@pytest.fixture
def populated_state(tmp_path: Path) -> Path:
    """State file with keys rotated far in the past."""
    past = (date.today() - timedelta(days=200)).isoformat()
    ok_date = (date.today() - timedelta(days=10)).isoformat()
    warning_date = (date.today() - timedelta(days=80)).isoformat()
    s = tmp_path / "state.json"
    s.write_text(
        json.dumps({
            "OVERDUE_KEY": past,
            "WARNING_KEY": warning_date,
            "OK_KEY": ok_date,
        }),
        encoding="utf-8",
    )
    return s


# ---------------------------------------------------------------------------
# Helper: invoke script
# ---------------------------------------------------------------------------

def run_script(
    policy: Path,
    *extra_args: str,
    state: Path | None = None,
    env: dict | None = None,
) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(SCRIPT), "--policy", str(policy)]
    if state:
        cmd.extend(["--state", str(state)])
    cmd.extend(extra_args)
    merged_env = {**os.environ, **(env or {})}
    return subprocess.run(cmd, capture_output=True, text=True, env=merged_env)


# ---------------------------------------------------------------------------
# Parser tests
# ---------------------------------------------------------------------------

class TestPolicyParsing:
    def test_yaml_policy_loads(self, minimal_policy: Path) -> None:
        """Script exits 0 when given a valid YAML policy with no overdue keys."""
        # Set last rotated to today so nothing is overdue
        env = {"ORTUS_LAST_ROTATED_TEST_API_KEY": date.today().isoformat()}
        result = run_script(minimal_policy, state=Path("/dev/null"), env=env)
        assert result.returncode == 0
        assert "[OK]" in result.stdout

    def test_json_policy_loads(self, tmp_path: Path) -> None:
        """Script can load a JSON-formatted policy file and emit valid JSON."""
        p = tmp_path / "policy.json"
        p.write_text(json.dumps({
            "version": "1.0",
            "rotation_cadence": [
                {
                    "env_var": "JSON_KEY",
                    "cadence_days": 30,
                    "warning_days": 7,
                    "owner": "ops",
                    "store": "vault",
                    "store_path": "secret/ortus/json",
                    "enabled": True,
                    "notes": "JSON policy test",
                }
            ],
        }), encoding="utf-8")
        env = {"ORTUS_LAST_ROTATED_JSON_KEY": (date.today() - timedelta(days=5)).isoformat()}
        result = run_script(p, "--json", state=Path("/dev/null"), env=env)
        assert result.returncode == 0
        parsed = json.loads(result.stdout)
        assert len(parsed) == 1
        assert parsed[0]["env_var"] == "JSON_KEY"
        assert parsed[0]["status"] == "OK"

    def test_missing_policy_file_exits_2(self) -> None:
        """Script exits with code 2 when policy file does not exist."""
        result = run_script(Path("/nonexistent/policy.yaml"))
        assert result.returncode == 2
        assert "not found" in result.stderr

    def test_empty_cadence_list(self, tmp_path: Path) -> None:
        """Script exits 0 (no fatal) when rotation_cadence is empty."""
        p = tmp_path / "policy_empty.yaml"
        p.write_text(yaml.dump({"version": "1.0", "rotation_cadence": []}), encoding="utf-8")
        result = run_script(p, "--json", state=Path("/dev/null"))
        assert result.returncode == 0
        assert "no rotation_cadence" in result.stderr


# ---------------------------------------------------------------------------
# Status classification tests
# ---------------------------------------------------------------------------

class TestStatusClassification:
    def test_overdue_key(self, multi_key_policy: Path, populated_state: Path) -> None:
        """OVERDUE_KEY rotated 200 days ago on a 90-day cadence is overdue."""
        result = run_script(multi_key_policy, state=populated_state)
        assert result.returncode == 1, f"Expected exit 1, got: {result.stderr}"
        assert "[OVERDUE]" in result.stdout
        assert "OVERDUE_KEY" in result.stdout

    def test_warning_key(self, multi_key_policy: Path, populated_state: Path) -> None:
        """WARNING_KEY rotated 80 days ago on a 90-day cadence is in warning window."""
        result = run_script(multi_key_policy, state=populated_state)
        assert "[WARNING]" in result.stdout
        assert "WARNING_KEY" in result.stdout

    def test_ok_key(self, multi_key_policy: Path, populated_state: Path) -> None:
        """OK_KEY rotated 10 days ago on a 90-day cadence is OK."""
        result = run_script(multi_key_policy, state=populated_state)
        assert "[OK]" in result.stdout
        assert "OK_KEY" in result.stdout

    def test_unknown_key_no_state(self, multi_key_policy: Path, empty_state: Path) -> None:
        """UNKNOWN_KEY with no state entry and no env override is UNKNOWN."""
        result = run_script(multi_key_policy, state=empty_state)
        assert "[UNKNOWN]" in result.stdout
        assert "UNKNOWN_KEY" in result.stdout

    def test_overdue_with_env_override(self, minimal_policy: Path) -> None:
        """ORTUS_LAST_ROTATED_<VAR> env var overrides state file."""
        # Set last rotated to 200 days ago (definitely overdue)
        env = {"ORTUS_LAST_ROTATED_TEST_API_KEY": (date.today() - timedelta(days=200)).isoformat()}
        result = run_script(minimal_policy, state=Path("/dev/null"), env=env)
        assert result.returncode == 1
        assert "[OVERDUE]" in result.stdout


# ---------------------------------------------------------------------------
# Output determinism tests
# ---------------------------------------------------------------------------

class TestDeterminism:
    def test_json_output_is_deterministic(self, multi_key_policy: Path, populated_state: Path) -> None:
        """Running with --json multiple times produces byte-identical output."""
        runs = [
            run_script(multi_key_policy, "--json", state=populated_state)
            for _ in range(5)
        ]
        outputs = [r.stdout for r in runs]
        # All outputs must be identical
        assert len(set(outputs)) == 1, "JSON output is not deterministic across runs"
        # Return code must also be stable
        codes = [r.returncode for r in runs]
        assert len(set(codes)) == 1

    def test_json_output_order_matches_policy(self, multi_key_policy: Path, populated_state: Path) -> None:
        """JSON output list order matches rotation_cadence order in policy."""
        result = run_script(multi_key_policy, "--json", state=populated_state)
        parsed = json.loads(result.stdout)
        env_vars = [item["env_var"] for item in parsed]
        assert env_vars == ["OVERDUE_KEY", "WARNING_KEY", "OK_KEY", "UNKNOWN_KEY"]

    def test_text_output_is_deterministic(self, multi_key_policy: Path, populated_state: Path) -> None:
        """Running text output multiple times produces identical stdout."""
        runs = [run_script(multi_key_policy, state=populated_state) for _ in range(5)]
        outputs = [r.stdout for r in runs]
        assert len(set(outputs)) == 1, "Text output is not deterministic across runs"

    def test_json_output_contains_required_fields(self, minimal_policy: Path) -> None:
        """JSON output for each row includes all required fields."""
        env = {"ORTUS_LAST_ROTATED_TEST_API_KEY": date.today().isoformat()}
        result = run_script(minimal_policy, "--json", state=Path("/dev/null"), env=env)
        parsed = json.loads(result.stdout)
        assert len(parsed) == 1
        row = parsed[0]
        required_fields = [
            "env_var", "status", "days_since", "days_until_due",
            "cadence_days", "warning_days", "owner", "store_path",
        ]
        for field in required_fields:
            assert field in row, f"Missing required field: {field}"


# ---------------------------------------------------------------------------
# Env-var filter tests
# ---------------------------------------------------------------------------

class TestEnvVarFilter:
    def test_env_var_filter_shows_only_matching_key(
        self, multi_key_policy: Path, populated_state: Path,
    ) -> None:
        """--env-var shows the matching key with its real status, others as SKIPPED."""
        result = run_script(
            multi_key_policy,
            "--env-var", "OVERDUE_KEY",
            state=populated_state,
        )
        # The filtered key shows its real OVERDUE status
        assert "[OVERDUE]" in result.stdout
        assert "OVERDUE_KEY" in result.stdout
        # Other keys do not appear with their real status tags (they appear as SKIPPED)
        assert "[WARNING]" not in result.stdout
        assert "[OK]" not in result.stdout
        assert "[UNKNOWN]" not in result.stdout

    def test_env_var_filter_nonmatching_returns_zero(
        self, multi_key_policy: Path, populated_state: Path,
    ) -> None:
        """--env-var with no state for that key exits 0 (UNKNOWN is not OVERDUE)."""
        result = run_script(
            multi_key_policy,
            "--env-var", "NONEXISTENT_KEY",
            state=populated_state,
        )
        assert result.returncode == 0
        assert "NONEXISTENT_KEY" not in result.stdout

    def test_env_var_filter_overdue_still_exits_1(
        self, multi_key_policy: Path, populated_state: Path,
    ) -> None:
        """--env-var filtering to an overdue key still exits 1."""
        result = run_script(
            multi_key_policy,
            "--env-var", "OVERDUE_KEY",
            state=populated_state,
        )
        assert result.returncode == 1


# ---------------------------------------------------------------------------
# State management tests
# ---------------------------------------------------------------------------

class TestStateManagement:
    def test_update_state_writes_file(self, minimal_policy: Path, tmp_path: Path) -> None:
        """--update-state writes the new date to the state file."""
        state = tmp_path / "state.json"
        state.write_text(json.dumps({}), encoding="utf-8")
        result = run_script(
            minimal_policy,
            "--update-state", "TEST_API_KEY=2026-03-28",
            state=state,
        )
        assert result.returncode == 0
        loaded = json.loads(state.read_text(encoding="utf-8"))
        assert loaded["TEST_API_KEY"] == "2026-03-28"

    def test_update_state_preserves_other_keys(self, minimal_policy: Path, tmp_path: Path) -> None:
        """--update-state only writes the specified key; others are preserved."""
        other_date = (date.today() - timedelta(days=5)).isoformat()
        state = tmp_path / "state.json"
        state.write_text(json.dumps({"OTHER_KEY": other_date}), encoding="utf-8")
        result = run_script(
            minimal_policy,
            "--update-state", "TEST_API_KEY=2026-03-28",
            state=state,
        )
        assert result.returncode == 0
        loaded = json.loads(state.read_text(encoding="utf-8"))
        assert loaded["OTHER_KEY"] == other_date
        assert loaded["TEST_API_KEY"] == "2026-03-28"


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_malformed_state_treated_as_empty(self, minimal_policy: Path, tmp_path: Path) -> None:
        """A corrupt state JSON file is treated as empty (no crash)."""
        state = tmp_path / "state.json"
        state.write_text("NOT VALID JSON {{{", encoding="utf-8")
        env = {"ORTUS_LAST_ROTATED_TEST_API_KEY": date.today().isoformat()}
        result = run_script(minimal_policy, "--json", state=state, env=env)
        # Should not crash; status should reflect env override (OK)
        assert result.returncode == 0

    def test_malformed_date_treated_as_unknown(self, minimal_policy: Path, tmp_path: Path) -> None:
        """A state file entry that isn't a valid YYYY-MM-DD date is treated as UNKNOWN."""
        state = tmp_path / "state.json"
        state.write_text(json.dumps({"TEST_API_KEY": "not-a-date"}), encoding="utf-8")
        result = run_script(minimal_policy, state=state)
        assert "[UNKNOWN]" in result.stdout
        assert "last-rotated date not available" in result.stdout

    def test_zero_cadence_is_overdue(self, tmp_path: Path) -> None:
        """A key with cadence_days=0 is immediately overdue if a date is set."""
        p = tmp_path / "policy_zero.yaml"
        p.write_text(yaml.dump({
            "rotation_cadence": [
                {
                    "env_var": "ZERO_KEY",
                    "cadence_days": 0,
                    "warning_days": 0,
                    "owner": "ops",
                    "store": "vault",
                    "store_path": "secret/ortus/zero",
                    "enabled": True,
                    "notes": "Zero cadence",
                }
            ],
        }), encoding="utf-8")
        env = {"ORTUS_LAST_ROTATED_ZERO_KEY": date.today().isoformat()}
        result = run_script(p, state=Path("/dev/null"), env=env)
        assert "[OVERDUE]" in result.stdout

    def test_future_last_rotated_date_not_overdue(self, minimal_policy: Path) -> None:
        """A future last-rotated date (clock skew) is treated as 0 elapsed days."""
        env = {"ORTUS_LAST_ROTATED_TEST_API_KEY": "2099-12-31"}
        result = run_script(minimal_policy, state=Path("/dev/null"), env=env)
        # Status should be OK (not OVERDUE) since elapsed = 0
        assert "[OVERDUE]" not in result.stdout


# ---------------------------------------------------------------------------
# Verbose output
# ---------------------------------------------------------------------------

class TestVerboseOutput:
    def test_verbose_includes_owner_and_path(
        self, multi_key_policy: Path, populated_state: Path,
    ) -> None:
        """--verbose text output includes owner and store_path."""
        result = run_script(multi_key_policy, "--verbose", state=populated_state)
        # Overdue row should include the owner and path fields
        assert "ops" in result.stdout
        assert "secret/ortus/" in result.stdout
