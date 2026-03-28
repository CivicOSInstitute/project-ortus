"""Smoke test for schema_registry CLI entry points.

# Run command:
#   pytest tests/test_schema_registry_cli_smoke.py -v
"""

import json
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "src" / "schema_registry.py"


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_schema_registry_cli_smoke_check_refs_preflight_manifest(tmp_path):
    repo_root = tmp_path / "mini_repo"

    # Referenced schema.
    _write_json(
        repo_root / "schemas" / "base.schema.json",
        {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/base.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "name": {"type": "string"},
            },
        },
    )

    # Schema with valid cross-schema $ref.
    _write_json(
        repo_root / "schemas" / "derived.schema.json",
        {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://ortus.local/schemas/derived.schema.json",
            "version": "1.0.0",
            "type": "object",
            "properties": {
                "base": {"$ref": "https://ortus.local/schemas/base.schema.json"},
            },
        },
    )

    checks = [
        (["--check-refs"], "PASS: All $ref values resolve correctly"),
        (["--preflight"], "PASS: All schemas have valid semver versions"),
        (["--manifest"], "Written:"),
    ]

    for args, expected in checks:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--repo-root", str(repo_root), *args],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )

        assert result.returncode == 0, (
            f"command failed: {args}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
        assert expected in (result.stdout + result.stderr)

    manifest_path = repo_root / "schemas" / "meta" / "schema_manifest.json"
    assert manifest_path.exists()
