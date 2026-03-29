#!/usr/bin/env python3
"""
Runtime environment validator for ORTUS.

Checks that required environment variables are set and not placeholder values.
Prints one line per variable with a colour-coded status:
  GREEN  — present and acceptable
  YELLOW — present but has a known warning pattern
  RED    — missing or critically misconfigured

Exit code: 0 if no RED rows, 1 if any RED rows.

Run:
    python scripts/validate_runtime_env.py
"""

from __future__ import annotations

import os
import sys

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# (env_var, category, description)
# category: REQUIRED | PROVIDER | INTERNAL | OPTIONAL
REQUIRED_VARS: list[tuple[str, str, str]] = [
    # Core ORTUS keys
    ("ORTUS_API_KEY",          "REQUIRED",  "Primary orchestration bearer token"),
    ("ORTUS_API_KEY_AUDIT",    "OPTIONAL",  "Read-only audit and ledger queries"),
    ("ORTUS_API_KEY_PROVISION","OPTIONAL",  "Provisioning citizens, scenarios, artifacts"),
    ("ORTUS_API_KEY_REVOKE",   "OPTIONAL",  "Emergency revoke and gate override"),
    # Provider keys
    ("OPENAI_API_KEY",         "PROVIDER",  "OpenAI model adapter"),
    ("ANTHROPIC_API_KEY",      "PROVIDER",  "Anthropic model adapter"),
    ("MINIMAX_API_KEY",        "PROVIDER",  "MiniMax model adapter"),
    ("ZAI_API_KEY",            "PROVIDER",  "ZAI model adapter"),
    ("ZAI_MODEL",             "OPTIONAL",  "ZAI model variant (default: zpgpt)"),
    ("X_BEARER_TOKEN",         "PROVIDER",  "X API app-only bearer (SME/Scout ingestion)"),
    ("X_ACCESS_TOKEN",         "OPTIONAL",  "X API user access token (actions/posting lane)"),
    ("X_ACCESS_TOKEN_SECRET",  "OPTIONAL",  "X API user access token secret"),
    ("X_API_KEY",              "OPTIONAL",  "X API consumer key"),
    ("X_API_KEY_SECRET",       "OPTIONAL",  "X API consumer key secret"),
    ("GOOGLE_API_KEY",         "PROVIDER",  "Google model adapter"),
    ("AZURE_OPENAI_API_KEY",   "PROVIDER",  "Azure OpenAI adapter"),
    # Internal service keys
    ("E3_LEDGER_API_KEY",      "REQUIRED",  "Evidence Ledger service"),
    ("E4_GATE_API_KEY",        "REQUIRED",  "Gate CLI service"),
    ("SEAM_ADAPTER_API_KEY",   "REQUIRED",  "Seam Adapter service"),
]

# Values that are always misconfigured regardless of context
PLACEHOLDER_VALUES: set[str] = {
    "",
    "CHANGE_ME",
    "${PLACEHOLDER}",
    "TODO",
    "FIXME",
    "YOUR_KEY_HERE",
    "your-api-key-here",
    "none",
    "null",
}

# Values that trigger a YELLOW warning but are not fatal
WARNING_PATTERNS: set[str] = {
    "dev",
    "test",
    "staging",
    "local",
}


# ---------------------------------------------------------------------------
# Validation logic
# ---------------------------------------------------------------------------

def check_var(name: str, category: str, description: str) -> tuple[str, str, str]:
    """
    Returns (status, name, detail) where status is GREEN / YELLOW / RED.
    """
    raw = os.environ.get(name, None)
    # Treat empty string as a critical misconfiguration for REQUIRED/INTERNAL
    if raw is None or (raw == "" and category in ("REQUIRED", "INTERNAL")):
        if category == "REQUIRED":
            return ("RED", name, f"[{category}] {description} — not set")
        return ("YELLOW", name, f"[{category}] {description} — not set (optional)")

    value = raw or ""

    # Placeholder / empty-string sentinel (only reached when empty is not fatal)
    if value.strip().upper() in {v.upper() for v in PLACEHOLDER_VALUES}:
        return ("RED", name, f"[{category}] {description} — placeholder value detected: {value!r}")

    # Warning patterns (non-production patterns)
    val_lower = value.lower()
    warnings = [p for p in WARNING_PATTERNS if p in val_lower]
    if warnings and category in ("REQUIRED", "INTERNAL"):
        return ("YELLOW", name, f"[{category}] {description} — contains warning pattern: {warnings}")

    return ("GREEN", name, f"[{category}] {description} — set")


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

COLOUR_RESET  = "\033[0m"
COLOUR_RED    = "\033[31m"
COLOUR_GREEN  = "\033[32m"
COLOUR_YELLOW = "\033[33m"

TTY = sys.stdout.isatty()


def colourise(status: str, line: str) -> str:
    if not TTY:
        return f"[{status}] {line}"
    cmap = {"RED": COLOUR_RED, "YELLOW": COLOUR_YELLOW, "GREEN": COLOUR_GREEN}
    if status not in cmap:
        return f"[{status}] {line}"
    return f"{cmap[status]}[{status}]{COLOUR_RESET} {line}"


def main() -> int:
    results: list[tuple[str, str, str]] = []
    for var, category, description in REQUIRED_VARS:
        results.append(check_var(var, category, description))

    red_rows = [r for r in results if r[0] == "RED"]
    yellow_rows = [r for r in results if r[0] == "YELLOW"]
    green_rows = [r for r in results if r[0] == "GREEN"]

    for status, name, detail in results:
        print(colourise(status, detail))

    print()
    summary = []
    if green_rows:  summary.append(f"GREEN={len(green_rows)}")
    if yellow_rows: summary.append(f"YELLOW={len(yellow_rows)}")
    if red_rows:    summary.append(f"RED={len(red_rows)}")
    print(f"Summary: {', '.join(summary)}")

    if red_rows:
        print(f"{COLOUR_RED}FATAL: {len(red_rows)} required variable(s) misconfigured.{COLOUR_RESET}" if TTY
              else f"FATAL: {len(red_rows)} required variable(s) misconfigured.")
        return 1
    if yellow_rows:
        print("WARNING: non-fatal issues detected. Review and resolve before production deployment." if TTY
              else "WARNING: non-fatal issues detected.")
        return 0
    print(colourise("GREEN", "All checks passed.") if TTY else "All checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
