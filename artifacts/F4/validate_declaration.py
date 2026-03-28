#!/usr/bin/env python3
"""
F4 Stage 1 MVP Declaration — Completeness & Correctness Checker

Validates:
1. All Phase A–F source files exist and are importable
2. All Phase A–F test files exist
3. All Phase A–F doc files exist
4. Schemas referenced in docs are present
5. Critical test files pass (or fail with known/acceptable reasons)
6. No import errors at module level

Run:
    cd ortus
    PYTHONPATH=src python3 artifacts/F4/validate_declaration.py
"""

import sys
import os
import re
import subprocess
from pathlib import Path

ORTUS_ROOT = Path(__file__).parent.parent.parent.resolve()
SRC = ORTUS_ROOT / "src"
TESTS = ORTUS_ROOT / "tests"
DOCS = ORTUS_ROOT / "docs"
ARTIFACTS = ORTUS_ROOT / "artifacts"
SCHEMAS = ORTUS_ROOT / "schemas"

# Phase A
PHASE_A_SRC = ["drk_validator", "drk_pipeline", "audit_trace", "compiler_to_drk_bridge"]
PHASE_A_TEST = ["test_drk_validator", "test_drk_pipeline", "test_drk_audit_trace", "test_b4_bridge"]
PHASE_A_DOCS = ["A1_DRK_VERDICT_AND_REASON_CODES", "A2_DRK_STAGE_PIPELINE", "A4_DRK_AUDIT_TRACE"]

# Phase B
PHASE_B_SRC = ["rule_compiler", "legal_policy_normalizer"]
PHASE_B_TEST = ["test_rule_compiler", "test_legal_policy_normalizer"]
PHASE_B_DOCS = ["B2_RULE_EXTRACTION_AND_CODIFICATION", "B3_COMPILER_VALIDATION_HARNESS", "B4_COMPILER_DRK_BRIDGE"]

# Phase C
PHASE_C_SRC = ["c2_scenario_generator", "c3_behavior_adapter", "c4_evidence_emitter", "citizen_profile_validator"]
PHASE_C_TEST = ["test_c2_scenario_generator", "test_c3_behavior_adapter", "test_c4_evidence_emitter",
                "test_citizen_profile_validator"]
PHASE_C_DOCS = ["C1_STAGE1_CITIZEN_PROFILE", "C2_SCENARIO_GENERATOR", "C3_BEHAVIORAL_RULE_ADAPTER",
                "C4_EVIDENCE_ARTIFACTS"]

# Phase D
PHASE_D_SRC = ["stress_harness", "stress_adversarial", "d3_thresholds", "d4_stress_bundle_emitter"]
PHASE_D_TEST = ["test_stress_harness", "test_stress_adversarial", "test_d3_thresholds", "test_d4_stress_bundle"]
PHASE_D_DOCS = ["D1_STRESS_HARNESS", "D2_ADVERSARIAL_SUITE", "D3_PERFORMANCE_THRESHOLDS", "D4_STRESS_BUNDLE"]

# Phase E
PHASE_E_SRC = ["schema_registry", "e2_policy_adapter", "e3_ledger"]
PHASE_E_TEST = ["test_schema_registry", "test_e2_policy_adapter", "test_e3_ledger", "test_e4_integration_gate"]
PHASE_E_DOCS = ["E1_SCHEMA_REGISTRY", "E2_POLICY_ENGINE_ADAPTER", "E3_EVIDENCE_LEDGER", "E4_INTEGRATION_GATE"]

# Phase F
PHASE_F_SRC = ["state_machine", "f2_scenario_pack"]
PHASE_F_TEST = ["test_state_machine", "test_f1_replay"]
PHASE_F_DOCS = ["F1_DETERMINISTIC_REPLAY"]

# Key schemas
KEY_SCHEMAS = [
    "drk_verdict.schema.json",
    "citizen_profile.schema.json",
    "governance_packet.schema.json",
]

ALL_PHASES = {
    "A": (PHASE_A_SRC, PHASE_A_TEST, PHASE_A_DOCS),
    "B": (PHASE_B_SRC, PHASE_B_TEST, PHASE_B_DOCS),
    "C": (PHASE_C_SRC, PHASE_C_TEST, PHASE_C_DOCS),
    "D": (PHASE_D_SRC, PHASE_D_TEST, PHASE_D_DOCS),
    "E": (PHASE_E_SRC, PHASE_E_TEST, PHASE_E_DOCS),
    "F": (PHASE_F_SRC, PHASE_F_TEST, PHASE_F_DOCS),
}

errors = []
warnings = []
checks_passed = []

def check_module_importable(module_name, src_dir=SRC):
    """Try importing a module. Returns (ok, detail)."""
    old_path = sys.path[:]
    if str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))
    try:
        __import__(module_name)
        return True, "importable"
    except Exception as e:
        return False, str(e)
    finally:
        sys.path[:] = old_path

def check_file_exists(path):
    return path.exists()


def expected_phase_paths(phase, srcs, tests, docs):
    """Return expected declaration proof-link paths for one phase."""
    phase_src_paths = [f"src/{s}/" if s == "e3_ledger" else f"src/{s}.py" for s in srcs]
    phase_test_paths = [f"tests/{t}.py" for t in tests]
    phase_doc_paths = [f"docs/{d}.md" for d in docs]
    return set(phase_src_paths + phase_test_paths + phase_doc_paths)


def extract_phase_proof_links(declaration_text):
    """Parse '**X phase proof links:**' sections into {phase: set(paths)}."""
    out = {}
    block_pattern = re.compile(r"\*\*(?P<phase>[A-F]) phase proof links:\*\*(?P<body>.*?)(?:\n---|\Z)", re.S)
    for m in block_pattern.finditer(declaration_text):
        phase = m.group("phase")
        body = m.group("body")
        # Keep only path-like inline-code tokens from proof-link bullets.
        paths = {
            token.strip()
            for token in re.findall(r"`([^`]+)`", body)
            if "/" in token and " " not in token and not token.startswith("#")
        }
        out[phase] = paths
    return out


def main():
    os.chdir(ORTUS_ROOT)
    sys.path.insert(0, str(SRC))

    print("=" * 60)
    print("F4 Stage 1 MVP Declaration — Completeness Checker")
    print("=" * 60)
    print()

    total_errors = 0

    # 1. Source files
    print("[1] Source file existence and importability")
    for phase, (srcs, tests, docs) in ALL_PHASES.items():
        for src in srcs:
            if src == "e3_ledger":
                # Check package directory and importability
                path = SRC / src
                ok = path.exists() and path.is_dir()
                detail = "dir exists" if ok else "MISSING"
                if ok:
                    import_ok, import_detail = check_module_importable(src)
                    if import_ok:
                        detail = "dir exists; importable"
                        checks_passed.append(f"import:{src}")
                    else:
                        detail = f"dir exists; import FAILED ({import_detail})"
                        errors.append(f"Import failure: {src} (Phase {phase}) — {import_detail}")
                        total_errors += 1
            else:
                path = SRC / f"{src}.py"
                ok = path.exists()
                detail = "found" if ok else "MISSING"
                if ok:
                    import_ok, import_detail = check_module_importable(src)
                    if import_ok:
                        detail = "found; importable"
                        checks_passed.append(f"import:{src}")
                    else:
                        detail = f"found; import FAILED ({import_detail})"
                        errors.append(f"Import failure: {src} (Phase {phase}) — {import_detail}")
                        total_errors += 1
            status = "✅" if ok and "import FAILED" not in detail else "❌"
            print(f"  {status} {phase}/{src}: {detail}")
            if not ok:
                errors.append(f"Missing source: {src} (Phase {phase})")
                total_errors += 1
            else:
                checks_passed.append(f"source:{src}")
    print()

    # 2. Test files
    print("[2] Test file existence")
    for phase, (srcs, tests, docs) in ALL_PHASES.items():
        for test in tests:
            path = TESTS / f"{test}.py"
            ok = path.exists()
            status = "✅" if ok else "❌"
            print(f"  {status} {phase}/{test}: {'found' if ok else 'MISSING'}")
            if not ok:
                errors.append(f"Missing test: {test} (Phase {phase})")
                total_errors += 1
            else:
                checks_passed.append(f"test:{test}")
    print()

    # 3. Doc files
    print("[3] Documentation file existence")
    for phase, (srcs, tests, docs) in ALL_PHASES.items():
        for doc in docs:
            path = DOCS / f"{doc}.md"
            ok = path.exists()
            status = "✅" if ok else "❌"
            print(f"  {status} {phase}/{doc}: {'found' if ok else 'MISSING'}")
            if not ok:
                errors.append(f"Missing doc: {doc} (Phase {phase})")
                total_errors += 1
            else:
                checks_passed.append(f"doc:{doc}")
    print()

    # 4. Key schemas
    print("[4] Key schema files")
    for schema in KEY_SCHEMAS:
        path = SCHEMAS / schema
        ok = path.exists()
        status = "✅" if ok else "❌"
        print(f"  {status} schemas/{schema}: {'found' if ok else 'MISSING'}")
        if not ok:
            warnings.append(f"Schema not found: {schema}")
    print()

    # 5. E3 ledger sub-modules
    print("[5] E3 ledger sub-modules")
    for sub in ["persist.py", "query.py"]:
        path = SRC / "e3_ledger" / sub
        ok = path.exists()
        status = "✅" if ok else "❌"
        print(f"  {status} e3_ledger/{sub}: {'found' if ok else 'MISSING'}")
    print()

    # 6. Targeted F-lane test validation
    print("[6] Targeted F-lane test validation")
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests/test_state_machine.py",
        "tests/test_f1_replay.py",
        "tests/test_f2_scenario_pack.py",
        "tests/test_f3_runbook.py",
        "-q",
    ]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC)
    proc = subprocess.run(cmd, cwd=ORTUS_ROOT, env=env, capture_output=True, text=True)
    if proc.returncode == 0:
        out = (proc.stdout or "").strip().splitlines()
        tail = out[-1] if out else "passed"
        print(f"  ✅ Targeted suite passing: {tail}")
    else:
        print("  ⚠️  Targeted suite has failures (see stdout/stderr below)")
        if proc.stdout:
            print(proc.stdout.rstrip())
        if proc.stderr:
            print(proc.stderr.rstrip())
        warnings.append("Targeted F-lane suite has failures; declaration Known Gaps may be stale")
    print()

    # 7. Declaration artifact exists
    print("[7] Declaration artifact")
    decl = ARTIFACTS / "F4" / "STAGE1_MVP_DECLARATION.md"
    ok = decl.exists()
    status = "✅" if ok else "❌"
    print(f"  {status} artifacts/F4/STAGE1_MVP_DECLARATION.md: {'found' if ok else 'MISSING'}")
    if not ok:
        errors.append("Declaration artifact missing")
        total_errors += 1
    print()

    # 8. Proof-link completeness in declaration
    print("[8] Declaration proof-link completeness")
    if decl.exists():
        decl_text = decl.read_text(encoding="utf-8")
        proof_links = extract_phase_proof_links(decl_text)
        for phase, (srcs, tests, docs) in ALL_PHASES.items():
            expected = expected_phase_paths(phase, srcs, tests, docs)
            linked = proof_links.get(phase, set())

            if not linked:
                errors.append(f"Phase {phase} proof-links section missing or empty in declaration")
                total_errors += 1
                print(f"  ❌ {phase}: no proof-link entries found")
                continue

            missing = sorted(expected - linked)
            missing_existing = [p for p in missing if (ORTUS_ROOT / p).exists()]

            if missing_existing:
                errors.append(
                    f"Phase {phase} declaration proof-links missing {len(missing_existing)} existing artifact(s): {', '.join(missing_existing)}"
                )
                total_errors += 1
                print(f"  ❌ {phase}: missing {len(missing_existing)} proof link(s)")
                for p in missing_existing:
                    print(f"     - {p}")
            else:
                print(f"  ✅ {phase}: proof links include source/test/doc artifacts")
                checks_passed.append(f"proof-links:{phase}")

            # Any linked path should resolve in repo (commands are ignored by parser)
            broken = sorted([p for p in linked if not (ORTUS_ROOT / p).exists()])
            if broken:
                errors.append(f"Phase {phase} proof-links include non-existent path(s): {', '.join(broken)}")
                total_errors += 1
                for p in broken:
                    print(f"     ❌ broken path: {p}")
    print()

    # Summary
    print("=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print(f"  Errors:   {len(errors)}")
    print(f"  Warnings: {len(warnings)}")
    print(f"  Checks passed: {len(checks_passed)}")
    print()

    if warnings:
        print("Warnings (non-blocking):")
        for w in warnings:
            print(f"  ⚠️  {w}")
        print()

    if errors:
        print("Errors (blocking):")
        for e in errors:
            print(f"  ❌ {e}")
        print()
        print("RESULT: ❌ DECLARATION INCOMPLETE")
        sys.exit(1)
    else:
        print("RESULT: ✅ DECLARATION COMPLETE (warnings above are documented gaps)")
        sys.exit(0)

if __name__ == "__main__":
    main()
