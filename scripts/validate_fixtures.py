#!/usr/bin/env python3
"""Validate all fixture JSON files parse correctly and have expected structure."""
import json, os, sys

corpus = os.path.join(os.path.dirname(__file__), "..", "tests", "ir", "fixtures", "corpus")
errors = []
pending = 0

for name in sorted(os.listdir(corpus)):
    path = os.path.join(corpus, name)
    if not os.path.isdir(path):
        continue
    inp = os.path.join(path, "input.json")
    if not os.path.exists(inp):
        pending += 1
        continue
    try:
        data = json.load(open(inp))
        assert data.get("ir_type") == "legal_ir", f"{name}: wrong ir_type"
        assert "provisions" in data, f"{name}: missing provisions"
        assert "tenant_id" in data, f"{name}: missing tenant_id"
        print(f"  [OK] {name} ({len(data['provisions'])} provisions)")
    except Exception as e:
        errors.append(f"{name}: {e}")

if pending:
    print(f"  ( {pending} fixture dirs pending — no input.json yet )")
if errors:
    print("FAILURES:")
    for e in errors:
        print(f"  [FAIL] {e}")
    sys.exit(1)
else:
    print("All populated fixtures valid.")
