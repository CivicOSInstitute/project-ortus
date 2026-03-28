#!/usr/bin/env python3
"""Platform portability scanner for Ortus core modules.

Scans src/ and automation/ for common platform-coupled path/tool assumptions.
Exits 0 if clean, 1 if issues found.

Usage:
    python3 scripts/check_platform.py [--verbose] [paths...]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import NamedTuple


class Issue(NamedTuple):
    file: str
    line: int
    col: int
    pattern: str
    text: str


# Patterns to detect — (regex, description, severity)
PATTERNS: list[tuple[str, str, str]] = [
    # Hardcoded Unix tmp/var paths
    (r'Path\(["\']/\.tmp', "hardcoded /.tmp path", "error"),
    (r'Path\(["\']/tmp', "hardcoded /tmp path", "error"),
    (r'Path\(["\']/var', "hardcoded /var path", "error"),
    (r'["\']/tmp/', "literal /tmp/ path in string", "error"),
    (r'["\']/var/', "literal /var/ path in string", "error"),
    # Hardcoded home
    (r'Path\(["\']~/', "hardcoded ~/ path — use config-driven workspace", "error"),
    (r'expanduser\(', "expanduser call — verify fallback exists", "warning"),
    # Subprocess shell
    (r'subprocess\..*shell\s*=\s*True', "shell=True in subprocess — security + portability risk", "error"),
    # os.name / platform.system checks
    (r'os\.name\s*==\s*["\']nt["\']', "os.name=='nt' — Windows-only check", "warning"),
    (r'os\.name\s*==\s*["\']posix["\']', "os.name=='posix' — Unix-only check", "warning"),
    (r'platform\.system\(\)\s*==\s*["\']Windows["\']', "platform.system()=='Windows' check", "warning"),
    (r'platform\.system\(\)\s*==\s*["\']Linux["\']', "platform.system()=='Linux' check", "warning"),
    (r'platform\.system\(\)\s*==\s*["\']Darwin["\']', "platform.system()=='Darwin' check", "warning"),
    # sys.platform checks
    (r'sys\.platform\s*==\s*["\']win32["\']', "sys.platform=='win32' — Windows-only", "warning"),
    (r'sys\.platform\s*==\s*["\']linux["\']', "sys.platform=='linux' — Unix-only", "warning"),
    (r'sys\.platform\s*==\s*["\']darwin["\']', "sys.platform=='darwin' — macOS-only", "warning"),
    # Backslash Windows paths — only match if preceded by a drive letter or looks like a file path
    # Excludes regex raw strings (r"...") and Python escape sequences
    (r'(?:^|[^a-zA-Z0-9_])([A-Za-z]:\\[^"\']+|["\']\\\\[^"\']+(?:\\\\[^"\']+)+)', "Windows backslash path — use pathlib /", "warning"),
    # Hardcoded absolute /usr paths
    (r'["\']/usr/bin/', "hardcoded /usr/bin/ path", "warning"),
    (r'["\']/usr/local/bin/', "hardcoded /usr/local/bin/ path", "warning"),
    # chdir at module level
    (r'os\.chdir\(', "os.chdir call — verify no module-level side effects", "warning"),
    # Hardcoded cwd
    (r'os\.getcwd\(\)(?!\s*\))', "os.getcwd() — verify context is intentional", "warning"),
]


def scan_file(path: Path) -> list[Issue]:
    issues = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception:
        return issues

    for lineno, line in enumerate(lines, 1):
        for regex, desc, _ in PATTERNS:
            if re.search(regex, line):
                issues.append(Issue(str(path), lineno, 0, desc, line.strip()))
    return issues


def scan_paths(paths: list[Path], verbose: bool = False) -> list[Issue]:
    all_issues = []
    for base in paths:
        if base.is_file():
            all_issues.extend(scan_file(base))
        elif base.is_dir():
            for ext in ("*.py",):
                for f in base.rglob(ext):
                    if "__pycache__" not in str(f):
                        all_issues.extend(scan_file(f))
    return all_issues


def main() -> int:
    parser = argparse.ArgumentParser(description="Ortus platform portability scanner")
    parser.add_argument("--verbose", "-v", action="store_true")
    parser.add_argument("paths", nargs="*", default=None)
    args = parser.parse_args()

    ortus_root = Path(__file__).resolve().parents[1]
    scan_dirs = [
        ortus_root / "src",
        ortus_root / "automation",
    ]

    if args.paths:
        paths = [Path(p) for p in args.paths]
    else:
        paths = scan_dirs

    issues = scan_paths(paths, verbose=args.verbose)

    error_issues = [i for i in issues if "error" in i.pattern or "Error" in i.pattern or "error" in i.pattern.lower()]
    warn_issues = [i for i in issues if i not in error_issues]

    print(f"[platform] scanning: {' '.join(str(p) for p in paths)}")
    print(f"[platform] issues found: {len(issues)} ({len(error_issues)} errors, {len(warn_issues)} warnings)")

    if args.verbose and issues:
        for issue in issues:
            print(f"  {issue.file}:{issue.line}  [{issue.pattern}]  {issue.text}")

    if issues:
        print("[platform] FAIL — platform assumptions detected")
        return 1

    print("[platform] PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
