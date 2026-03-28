#!/usr/bin/env python3
"""
rotate_keys_reminder.py
========================
Parse a rotation policy YAML (or JSON) file and report which keys are due for
rotation, approaching their warning window, or overdue.

Exit codes:
  0 — no keys overdue; warnings printed if any approaching keys found
  1 — one or more keys are overdue
  2 — policy file not found or parse error

Usage:
  python scripts/rotate_keys_reminder.py --policy ops/rotation_policy.example.yaml
  python scripts/rotate_keys_reminder.py --policy ops/rotation_policy.example.yaml --json
  python scripts/rotate_keys_reminder.py --policy ops/rotation_policy.example.yaml --env-var ORTUS_API_KEY

The script reads the last-rotated date from a companion JSON state file
(default: `ops/rotation_state.json`) and compares against `cadence_days` and
`warning_days` defined in the policy. It does NOT rotate keys; it only reports.

Override last-rotated date via environment variable:
  ORTUS_LAST_ROTATED_<env_var>=YYYY-MM-DD   e.g. ORTUS_LAST_ROTATED_ORTUS_API_KEY=2026-01-01
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore


# ---------------------------------------------------------------------------
# Policy loading
# ---------------------------------------------------------------------------

def load_policy(policy_path: str) -> dict:
    """Load and parse a YAML or JSON rotation policy file."""
    p = Path(policy_path)
    if not p.exists():
        print(f"ERROR: policy file not found: {policy_path}", file=sys.stderr)
        sys.exit(2)

    raw = p.read_text(encoding="utf-8").strip()

    if yaml is None and p.suffix in (".yaml", ".yml"):
        print(
            "ERROR: PyYAML is not installed. Install it with: pip install pyyaml",
            file=sys.stderr,
        )
        sys.exit(2)

    if p.suffix in (".yaml", ".yml"):
        try:
            return yaml.safe_load(raw)
        except yaml.YAMLError as exc:
            print(f"ERROR: failed to parse YAML policy: {exc}", file=sys.stderr)
            sys.exit(2)
    else:
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            print(f"ERROR: failed to parse JSON policy: {exc}", file=sys.stderr)
            sys.exit(2)


# ---------------------------------------------------------------------------
# State management
# ---------------------------------------------------------------------------

DEFAULT_STATE_PATH = "ops/rotation_state.json"


def load_state(state_path: str) -> dict[str, str]:
    """Load rotation state: {env_var -> last_rotated_date (YYYY-MM-DD)}."""
    p = Path(state_path)
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return {k: str(v) for k, v in raw.items()}
    except (json.JSONDecodeError, OSError):
        return {}


def save_state(state_path: str, state: dict[str, str]) -> None:
    """Write rotation state to JSON file."""
    p = Path(state_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------

def parse_date(s: str) -> date | None:
    """Parse YYYY-MM-DD string to date, or None if unparseable."""
    if not s:
        return None
    try:
        return date.fromisoformat(s.strip())
    except ValueError:
        return None


def days_since(d: date) -> int:
    return (date.today() - d).days


# ---------------------------------------------------------------------------
# Core logic
# ---------------------------------------------------------------------------

RowStatus = str  # "OVERDUE" | "WARNING" | "OK" | "UNKNOWN"


def evaluate_key(entry: dict, state: dict[str, str], env_override: str | None) -> dict:
    """
    Evaluate a single rotation_cadence entry.

    Returns a dict with keys: env_var, status, days_since, days_until_due,
    cadence_days, warning_days, owner, store_path, last_rotated, note.
    """
    env_var: str = entry.get("env_var", "")
    cadence_days: int = int(entry.get("cadence_days", 0))
    warning_days: int = int(entry.get("warning_days", 14))
    owner: str = entry.get("owner", "unknown")
    store_path: str = entry.get("store_path", "")
    note: str = entry.get("notes", "")

    # Priority: explicit --env-var filter > env override > state file
    if env_override and env_override != env_var:
        return {
            "env_var": env_var, "status": "SKIPPED", "days_since": 0,
            "days_until_due": 0, "cadence_days": cadence_days,
            "warning_days": warning_days, "owner": owner,
            "store_path": store_path, "last_rotated": None, "note": note,
        }

    # Check for env-var override of last-rotated date
    override_var = f"ORTUS_LAST_ROTATED_{env_var}"
    raw_date = os.environ.get(override_var) or state.get(env_var)

    if raw_date is None:
        return {
            "env_var": env_var, "status": "UNKNOWN",
            "days_since": 0, "days_until_due": 0,
            "cadence_days": cadence_days, "warning_days": warning_days,
            "owner": owner, "store_path": store_path,
            "last_rotated": None, "note": note,
        }

    last_rotated = parse_date(raw_date)
    if last_rotated is None:
        return {
            "env_var": env_var, "status": "UNKNOWN",
            "days_since": 0, "days_until_due": 0,
            "cadence_days": cadence_days, "warning_days": warning_days,
            "owner": owner, "store_path": store_path,
            "last_rotated": raw_date, "note": note,
        }

    elapsed = days_since(last_rotated)
    remaining = cadence_days - elapsed

    if remaining <= 0:
        return {
            "env_var": env_var, "status": "OVERDUE",
            "days_since": elapsed, "days_until_due": remaining,
            "cadence_days": cadence_days, "warning_days": warning_days,
            "owner": owner, "store_path": store_path,
            "last_rotated": str(last_rotated), "note": note,
        }
    elif remaining <= warning_days:
        return {
            "env_var": env_var, "status": "WARNING",
            "days_since": elapsed, "days_until_due": remaining,
            "cadence_days": cadence_days, "warning_days": warning_days,
            "owner": owner, "store_path": store_path,
            "last_rotated": str(last_rotated), "note": note,
        }
    else:
        return {
            "env_var": env_var, "status": "OK",
            "days_since": elapsed, "days_until_due": remaining,
            "cadence_days": cadence_days, "warning_days": warning_days,
            "owner": owner, "store_path": store_path,
            "last_rotated": str(last_rotated), "note": note,
        }


# ---------------------------------------------------------------------------
# Output formatters
# ---------------------------------------------------------------------------

def format_row(r: dict, verbose: bool = False) -> str:
    status = r["status"]
    env_var = r["env_var"]
    note = r["note"] if verbose else ""

    if status == "OVERDUE":
        days = r["days_since"]
        due = r["cadence_days"]
        return (
            f"[OVERDUE]  {env_var}: rotated {days} days ago "
            f"(cadence {due} days). "
            f"Owner: {r['owner']}. Path: {r['store_path']}. {note}"
        ).rstrip()
    elif status == "WARNING":
        days = r["days_until_due"]
        return (
            f"[WARNING]  {env_var}: due in {days} days "
            f"(cadence {r['cadence_days']} days, warn {r['warning_days']} days). "
            f"Owner: {r['owner']}. Path: {r['store_path']}. {note}"
        ).rstrip()
    elif status == "OK":
        due = r["days_until_due"]
        return (
            f"[OK]       {env_var}: {due} days until rotation "
            f"(last rotated {r['last_rotated']})."
        )
    elif status == "UNKNOWN":
        note_str = f" No rotation date recorded. {note}" if note else " No rotation date recorded."
        return f"[UNKNOWN]  {env_var}: last-rotated date not available.{note_str}"
    else:  # SKIPPED
        return f"[SKIPPED]  {env_var}: filtered out by --env-var"


def format_json(rows: list[dict]) -> str:
    return json.dumps(rows, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Report ORTUS key rotation status from a policy YAML/JSON file.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--policy",
        default="ops/rotation_policy.example.yaml",
        help="Path to rotation policy YAML or JSON file (default: ops/rotation_policy.example.yaml)",
    )
    p.add_argument(
        "--state",
        default=DEFAULT_STATE_PATH,
        help=f"Path to rotation state JSON file (default: {DEFAULT_STATE_PATH})",
    )
    p.add_argument(
        "--env-var",
        dest="env_var",
        default=None,
        help="Report only this specific env var",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Output machine-readable JSON",
    )
    p.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Include store path and owner in text output",
    )
    p.add_argument(
        "--update-state",
        metavar="ENV_VAR=DATE",
        action="append",
        default=[],
        dest="updates",
        help="Record a last-rotated date (e.g. --update-state ORTUS_API_KEY=2026-03-28). "
             "Can be specified multiple times.",
    )
    return p


def main() -> int:
    args = build_parser().parse_args()

    policy = load_policy(args.policy)
    rotation_cadence = policy.get("rotation_cadence", [])

    if not rotation_cadence:
        print("WARNING: no rotation_cadence entries found in policy.", file=sys.stderr)
        return 0

    state = load_state(args.state)

    # Apply any --update-state overrides before evaluation
    for upd in args.updates:
        if "=" in upd:
            key, val = upd.split("=", 1)
            state[key.strip()] = val.strip()
            print(
                f"[update-state] {key.strip()} -> {val.strip()}",
                file=sys.stderr,
            )

    rows = [evaluate_key(e, state, args.env_var) for e in rotation_cadence]

    if args.updates:
        save_state(args.state, state)
        print(f"[update-state] state saved to {args.state}", file=sys.stderr)

    overdue = [r for r in rows if r["status"] == "OVERDUE"]
    warnings = [r for r in rows if r["status"] == "WARNING"]
    ok = [r for r in rows if r["status"] == "OK"]
    unknown = [r for r in rows if r["status"] == "UNKNOWN"]
    skipped = [r for r in rows if r["status"] == "SKIPPED"]

    if args.json:
        print(format_json(rows))
    else:
        print(f"=== ORTUS Key Rotation Reminder ===")
        print(f"Policy: {args.policy}")
        print(f"Today:  {date.today().isoformat()}")
        print()

        if overdue:
            print("-- KEYS OVERDUE -------------------------------------------")
            for r in overdue:
                print(format_row(r, verbose=args.verbose))
            print()

        if warnings:
            print("-- KEYS DUE SOON -----------------------------------------")
            for r in warnings:
                print(format_row(r, verbose=args.verbose))
            print()

        if ok:
            print(f"-- OK ({len(ok)}) ---------------------------------------------")
            for r in ok:
                print(format_row(r, verbose=args.verbose))
            print()

        if unknown:
            print(f"-- UNKNOWN ({len(unknown)}) ---------------------------------------")
            for r in unknown:
                print(format_row(r, verbose=args.verbose))
            print()

        if skipped:
            print(f"-- SKIPPED ({len(skipped)}) ---------------------------------------")
            for r in skipped:
                print(format_row(r, verbose=args.verbose))
            print()

        # Summary line
        summary = []
        if overdue:   summary.append(f"OVERDUE={len(overdue)}")
        if warnings:  summary.append(f"WARNING={len(warnings)}")
        if ok:        summary.append(f"OK={len(ok)}")
        if unknown:   summary.append(f"UNKNOWN={len(unknown)}")
        print(f"Summary: {', '.join(summary)}")

    if overdue:
        print("FATAL: overdue keys detected.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
