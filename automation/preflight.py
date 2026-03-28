#!/usr/bin/env python3
"""Compatibility wrapper for strict repository preflight checks.

Public-facing docs can call this neutral entrypoint while preserving
existing nsf_preflight implementation behavior.
"""

from nsf_preflight import main


if __name__ == "__main__":
    raise SystemExit(main())
