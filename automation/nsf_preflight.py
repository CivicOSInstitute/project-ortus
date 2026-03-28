#!/usr/bin/env python3
"""NSF cleanliness preflight for Project Ortus.

Checks:
1) No staged files that match runtime/cache/temp junk patterns
2) Optional strict mode: fail if working tree contains junk artifacts
"""

from __future__ import annotations
import argparse
import fnmatch
import subprocess
import sys
from pathlib import Path

FORBIDDEN_PATTERNS = [
    "*.pyc",
    "*.pyo",
    "__pycache__/*",
    ".pytest_cache/*",
    ".DS_Store",
    "tmp/*",
]


def run(cmd: list[str]) -> str:
    return subprocess.check_output(cmd, text=True).strip()


def matches_forbidden(path: str) -> bool:
    p = path.replace('\\', '/')
    for pat in FORBIDDEN_PATTERNS:
        if fnmatch.fnmatch(p, pat) or fnmatch.fnmatch('/' + p, '*/' + pat):
            return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--strict", action="store_true", help="also scan unstaged/untracked files")
    args = parser.parse_args()

    repo = Path(run(["git", "rev-parse", "--show-toplevel"]))
    scope = Path(__file__).resolve().parents[1]  # .../ortus
    scope_prefix = scope.relative_to(repo).as_posix().rstrip("/") + "/"
    print(f"[preflight] repo: {repo}")
    print(f"[preflight] scope: {scope_prefix}")

    staged_all = run(["git", "diff", "--cached", "--name-only"]).splitlines()
    staged = [p for p in staged_all if p.startswith(scope_prefix)]
    scoped_rel = [p[len(scope_prefix):] for p in staged]
    bad_staged = [p for p in scoped_rel if matches_forbidden(p)]

    if bad_staged:
      print("[preflight] FAIL: forbidden staged paths:")
      for p in bad_staged:
          print(f" - {p}")
      return 1

    if args.strict:
        status = run(["git", "status", "--porcelain"]).splitlines()
        changed_all = [line[3:] for line in status if len(line) > 3]
        changed = [p for p in changed_all if p.startswith(scope_prefix)]
        changed_rel = [p[len(scope_prefix):] for p in changed]
        bad_changed = [p for p in changed_rel if matches_forbidden(p)]
        if bad_changed:
            print("[preflight] FAIL: forbidden working-tree paths (ortus scope):")
            for p in bad_changed:
                print(f" - {scope_prefix}{p}")
            return 1

    print("[preflight] PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
