# Platform Baseline — Project Ortus

## Purpose

Defines the cross-platform production-readiness contract for Ortus core modules.
Post-MVP portability posture: Linux-primary runtime, Windows-compatible where feasible,
without broad architectural rewrite.

---

## 1. Target Runtimes

| OS       | Priority   | Notes |
|----------|------------|-------|
| Linux    | Primary    | Primary deployment target (CI/CD, server, cloud) |
| macOS    | Supported  | Developer environment; compatible with Linux paths |
| Windows  | Compatible | WSL2 recommended; pure Windows path handling needs care |

---

## 2. Path Assumptions (Red Flags)

The following patterns indicate platform coupling and must be reviewed before cross-platform deployment:

| Pattern | Risk | Safer alternative |
|---------|------|-------------------|
| `Path("/tmp/...")` | Unix-only | `tempfile` module or env-var-driven path |
| `Path("/var/...")` | Unix-only | Config-driven path, no hard assumptions |
| `Path.home()` / `~` | Platform-dependent | Config-driven workspace path |
| `os.getcwd()` at module level | Fragile | Passed-in or injected at runtime |
| `/usr/bin/...` | Unix-only | Tool name only, resolved via `shutil.which()` |
| `\\` in paths | Windows-only | Use `pathlib.Path` with `/` separator |
| `os.name == "nt"` | Windows-only | `sys.platform` or `platform.system()` |
| `subprocess` with `shell=True` | Security + portability risk | Avoid; use `shell=False` with list args |

---

## 3. Module Portability Quick-Check

Core modules (`src/*.py`) must not contain any Red Flag patterns above.
Run the platform scanner to verify:

```bash
# From ortus/ directory
python3 scripts/check_platform.py

# With verbose output
python3 scripts/check_platform.py --verbose

# From repo root (ortus parent)
cd /Users/AI-OPS/.openclaw/workspace-burt
python3 ortus/scripts/check_platform.py --verbose
```

Exit code 0 = clean. Exit code 1 = issues found.

---

## 4. Path Handling Rules

- Use `pathlib.Path` throughout; never concatenate strings with `/`
- Use `/` separator in Path() calls; Path handles OS conversion internally
- Use `os.sep` only when interoperating with legacy APIs
- Workspace root must be configurable, not hardcoded
- Temp files must use `tempfile.mkdtemp()` or `tempfile.NamedTemporaryFile`

---

## 5. Tool Discovery

External tool dependencies must be locatable via `shutil.which()`.
No hardcoded absolute paths to tools (e.g., `/usr/local/bin/...`).

---

## 6. Encoding and Newlines

- Always open files with explicit encoding (`encoding="utf-8"`)
- Never rely on system default encoding
- Text mode (`"r"`, `"w"`) always specify `newline=""` when using CSV; use binary mode for non-text

---

## 7. Environment Variables

- All OS-level env var reads must have a fallback
- Never assume a specific env var exists without a check or default

---

## 8. Known Gaps (see KNOWN_GAPS.md)

- `tmp/` and `artifacts/` paths are relative and workspace-driven; deployment root not yet parameterized
- Some test fixtures use hardcoded `Path(".")` resolution; may need adjustment for non-dev environments
- WSL2 / Windows CI path not yet validated in CI pipeline
