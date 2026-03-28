"""Tests for platform_checker (scripts/check_platform.py).

Tests scanner behavior with known-positive (clean) and known-negative (dirty) cases.
"""

from __future__ import annotations

import textwrap
import pytest
from pathlib import Path
import sys
import os

# Add scripts dir to path for import
_SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(_SCRIPT_DIR))

from check_platform import scan_file, scan_paths, Issue


# ---------------------------------------------------------------------------
# Known-positive cases: these should NOT produce issues
# ---------------------------------------------------------------------------

POSITIVE_CASES = [
    # Clean pathlib usage — no hardcoded absolute paths, no platform checks
    (
        "clean_pathlib.py",
        textwrap.dedent("""
        from pathlib import Path
        workspace = Path(".") / "artifacts"
        cfg_path = Path("config") / "settings.json"
        # no expanduser, no shell=True, no platform checks
        """),
    ),
    # Clean subprocess without shell
    (
        "clean_subprocess.py",
        textwrap.dedent("""
        import subprocess
        result = subprocess.run(["ls", "-la"], capture_output=True)
        """),
    ),
    # Clean tempfile usage
    (
        "clean_tempfile.py",
        textwrap.dedent("""
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "output.json"
        """),
    ),
    # Clean encoding
    (
        "clean_encoding.py",
        textwrap.dedent("""
        with open("output.txt", "w", encoding="utf-8") as f:
            f.write("hello")
        """),
    ),
]


# ---------------------------------------------------------------------------
# Known-negative cases: these SHOULD produce issues
# ---------------------------------------------------------------------------

NEGATIVE_CASES = [
    # shell=True subprocess
    (
        "dirty_shell.py",
        'import subprocess; subprocess.run("ls -la", shell=True)\n',
        "shell=True",
    ),
    # os.name == 'nt'
    (
        "dirty_os_name.py",
        "import os\nif os.name == 'nt':\n    print('windows')\n",
        "os.name=='nt'",
    ),
    # os.name == 'posix'
    (
        "dirty_posix.py",
        "import os\nif os.name == 'posix':\n    print('unix')\n",
        "os.name=='posix'",
    ),
    # platform.system() == 'Linux'
    (
        "dirty_platform.py",
        "import platform\nif platform.system() == 'Linux':\n    print('linux')\n",
        "platform.system()=='Linux'",
    ),
    # sys.platform == 'win32'
    (
        "dirty_sys_platform.py",
        "import sys\nif sys.platform == 'win32':\n    print('win')\n",
        "sys.platform=='win32'",
    ),
    # Hardcoded /tmp/ path
    (
        "dirty_tmp.py",
        'path = "/tmp/artifact.json"\n',
        "/tmp/",
    ),
    # Hardcoded /var/ path
    (
        "dirty_var.py",
        'path = "/var/log/ortus.log"\n',
        "/var/",
    ),
    # Hardcoded ~/ path
    (
        "dirty_home.py",
        'from pathlib import Path\np = Path("~/ ortus")\n',
        "~/",
    ),
    # Backslash path
    (
        "dirty_backslash.py",
        'path = "C:\\\\Users\\\\ortus\\\\file.txt"\n',
        "backslash",
    ),
    # expanduser call
    (
        "dirty_expanduser.py",
        "from os.path import expanduser\nhome = expanduser('~')\n",
        "expanduser",
    ),
    # os.chdir
    (
        "dirty_chdir.py",
        "import os\nos.chdir('/tmp')\n",
        "os.chdir",
    ),
]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_scan_dir(tmp_path: Path, request):
    """Create a temp file in tmp_path based on test case name."""
    return tmp_path


# ---------------------------------------------------------------------------
# Tests: known-positive — should find ZERO issues
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("filename,content", POSITIVE_CASES, ids=[c[0] for c in POSITIVE_CASES])
def test_known_positive(filename: str, content: str, tmp_path: Path):
    f = tmp_path / filename
    f.write_text(content, encoding="utf-8")
    issues = scan_file(f)
    assert len(issues) == 0, f"expected 0 issues in {filename}, got: {issues}"


# ---------------------------------------------------------------------------
# Tests: known-negative — should find AT LEAST ONE issue
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("filename,content,label", NEGATIVE_CASES, ids=[c[0] for c in NEGATIVE_CASES])
def test_known_negative(filename: str, content: str, label: str, tmp_path: Path):
    f = tmp_path / filename
    f.write_text(content, encoding="utf-8")
    issues = scan_file(f)
    assert len(issues) > 0, f"expected >=1 issue for {label} in {filename}, got 0"
    # Check the issue pattern description contains the expected label
    patterns = [i.pattern for i in issues]
    assert any(label in p for p in patterns), f"expected label '{label}' in patterns: {patterns}"


# ---------------------------------------------------------------------------
# Tests: scan_paths aggregates correctly
# ---------------------------------------------------------------------------

def test_scan_paths_aggregates(tmp_path: Path):
    """scan_paths should find issues across multiple files."""
    # Create one clean and one dirty file
    clean = tmp_path / "clean.py"
    clean.write_text("x = 1\n", encoding="utf-8")
    dirty = tmp_path / "dirty.py"
    dirty.write_text('import subprocess; subprocess.run("ls", shell=True)\n', encoding="utf-8")

    issues = scan_paths([tmp_path])
    assert len(issues) >= 1
    dirty_issues = [i for i in issues if "dirty.py" in i.file]
    assert len(dirty_issues) >= 1


def test_scan_skips_pycache(tmp_path: Path):
    """scan_paths should skip __pycache__ directories."""
    pycache = tmp_path / "__pycache__"
    pycache.mkdir()
    dirty = pycache / "dirty.py"
    dirty.write_text('import subprocess; subprocess.run("ls", shell=True)\n', encoding="utf-8")
    issues = scan_paths([tmp_path])
    assert all("__pycache__" not in i.file for i in issues)


# ---------------------------------------------------------------------------
# Tests: Issue structure
# ---------------------------------------------------------------------------

def test_issue_structure():
    i = Issue("a.py", 5, 10, "test pattern", "x = 1")
    assert i.file == "a.py"
    assert i.line == 5
    assert i.col == 10
    assert i.pattern == "test pattern"
    assert i.text == "x = 1"
