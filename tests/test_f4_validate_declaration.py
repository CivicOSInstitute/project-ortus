from pathlib import Path
import importlib.util


REPO_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = REPO_ROOT / "artifacts" / "F4" / "validate_declaration.py"

spec = importlib.util.spec_from_file_location("f4_validate_declaration", MODULE_PATH)
mod = importlib.util.module_from_spec(spec)
assert spec is not None and spec.loader is not None
spec.loader.exec_module(mod)


def test_extract_phase_proof_links_parses_paths_only():
    text = """
**A phase proof links:**
- Source: `src/drk_validator.py`
- Tests: `tests/test_drk_validator.py`
- Docs: `docs/A1_DRK_VERDICT_AND_REASON_CODES.md`
- Command: `pytest tests/test_drk_validator.py -q`

---
"""
    links = mod.extract_phase_proof_links(text)
    assert "A" in links
    assert "src/drk_validator.py" in links["A"]
    assert "tests/test_drk_validator.py" in links["A"]
    assert "docs/A1_DRK_VERDICT_AND_REASON_CODES.md" in links["A"]
    # command-like token with spaces must be excluded
    assert "pytest tests/test_drk_validator.py -q" not in links["A"]


def test_expected_phase_paths_includes_src_tests_docs_and_e3_dir():
    expected = mod.expected_phase_paths(
        "E",
        ["schema_registry", "e3_ledger"],
        ["test_schema_registry", "test_e3_ledger"],
        ["E1_SCHEMA_REGISTRY", "E3_EVIDENCE_LEDGER"],
    )
    assert "src/schema_registry.py" in expected
    assert "src/e3_ledger/" in expected
    assert "tests/test_schema_registry.py" in expected
    assert "tests/test_e3_ledger.py" in expected
    assert "docs/E1_SCHEMA_REGISTRY.md" in expected
    assert "docs/E3_EVIDENCE_LEDGER.md" in expected


def test_check_module_importable_detects_valid_module(tmp_path):
    (tmp_path / "okmod.py").write_text("VALUE = 1\n", encoding="utf-8")
    ok, detail = mod.check_module_importable("okmod", src_dir=tmp_path)
    assert ok is True
    assert detail == "importable"


def test_check_module_importable_reports_import_failure(tmp_path):
    (tmp_path / "badmod.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    ok, detail = mod.check_module_importable("badmod", src_dir=tmp_path)
    assert ok is False
    assert "boom" in detail
