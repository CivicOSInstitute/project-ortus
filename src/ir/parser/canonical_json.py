"""
Canonical JSON serialization for deterministic hashing.

All IR artifacts are serialized through this module to guarantee:
- Same logical content always produces the same byte representation
- Key ordering is deterministic (sorted lexicographically)
- No whitespace, no trailing newline
- UTF-8 encoding
- Integer floats are preserved as integers (1.0 → 1)
"""

import json
import hashlib
from typing import Any


def canonicalize(obj: Any) -> bytes:
    """Convert a Python object to canonical JSON bytes.

    Rules:
    1. Keys sorted lexicographically at every nesting level
    2. No whitespace (separators=(',', ':'))
    3. UTF-8 encoded
    4. No trailing newline
    5. Integer-valued floats stored as integers (1.0 → 1)
    6. ensure_ascii=False (preserve Unicode)
    7. sort_keys=True

    Args:
        obj: Any JSON-serializable Python object.

    Returns:
        Canonical JSON as UTF-8 bytes.
    """
    normalized = _normalize(obj)
    return json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def compute_hash(obj: Any) -> str:
    """Compute SHA-256 hash of canonical JSON representation.

    Args:
        obj: Any JSON-serializable Python object.

    Returns:
        Lowercase hex digest of SHA-256 hash.
    """
    canon = canonicalize(obj)
    return hashlib.sha256(canon).hexdigest()


def verify_hash(obj: Any, expected_hash: str) -> bool:
    """Verify that an object's canonical hash matches expected.

    Args:
        obj: Any JSON-serializable Python object.
        expected_hash: Expected SHA-256 hex digest.

    Returns:
        True if hashes match, False otherwise.
    """
    return compute_hash(obj) == expected_hash


def _normalize(obj: Any) -> Any:
    """Recursively normalize a Python object for canonical serialization.

    - float with integer value → int
    - dict → sorted keys, normalized values
    - list → normalized elements (order preserved)
    - everything else → passthrough
    """
    if isinstance(obj, float) and obj.is_integer():
        return int(obj)
    if isinstance(obj, dict):
        return {k: _normalize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_normalize(item) for item in obj]
    return obj
