"""
PRAESIDIUM MVP — CLI entry point.

Invoked as:
    python -m ortus --artifact <path> [--policy-context <path>] [...]

Run:
    python -m ortus --help
"""

from praesidium_cli import main

if __name__ == "__main__":
    raise SystemExit(main())
