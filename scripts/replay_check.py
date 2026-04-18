#!/usr/bin/env python3
"""Replay determinism check: compile same input multiple times, verify identical output."""
import sys, os, json

# Ensure src is importable
_project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, _project_root)

from src.ir.schemas.legal_ir_schema import LegalIRDocument
from src.ir.passes.legal_to_rule import LegalToRuleTransform

corpus = os.path.join(_project_root, "tests", "ir", "fixtures", "corpus")
errors = []
pending = 0

for name in sorted(os.listdir(corpus)):
    path = os.path.join(corpus, name, "input.json")
    if not os.path.exists(path):
        pending += 1
        continue
    data = json.load(open(path))
    legal_ir = LegalIRDocument.from_dict(data)
    transform = LegalToRuleTransform()

    hashes = set()
    doc_ids = set()
    trace_ids = set()

    for _ in range(10):
        result = transform.transform(legal_ir)
        hashes.add(result.rule_ir.compute_hash())
        doc_ids.add(result.rule_ir.document_id)
        trace_ids.add(result.transformation_artifact["trace_id"])

    if len(hashes) != 1:
        errors.append(f"{name}: {len(hashes)} different hashes from 10 runs")
    if len(doc_ids) != 1:
        errors.append(f"{name}: {len(doc_ids)} different doc_ids from 10 runs")
    if len(trace_ids) != 1:
        errors.append(f"{name}: {len(trace_ids)} different trace_ids from 10 runs")

    h = list(hashes)[0]
    did = list(doc_ids)[0]
    tid = list(trace_ids)[0]

    if not did.startswith("rule_ir:"):
        errors.append(f"{name}: bad doc_id format: {did}")
    if not tid.startswith("trace:"):
        errors.append(f"{name}: bad trace_id format: {tid}")

    print(f"  [OK] {name}: hash={h[:16]}... doc_id={did} trace_id={tid}")

if pending:
    print(f"  ( {pending} fixture dirs pending )")
if errors:
    print("FAILURES:")
    for e in errors:
        print(f"  [FAIL] {e}")
    sys.exit(1)
else:
    print("All replay checks passed (determinism confirmed).")
