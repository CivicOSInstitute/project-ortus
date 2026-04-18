"""Tests for canonical JSON serialization and hashing."""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from src.ir.parser.canonical_json import canonicalize, compute_hash, verify_hash


class TestCanonicalize:
    """Canonical JSON serialization tests."""

    def test_sorted_keys(self):
        result = canonicalize({"z": 1, "a": 2, "m": 3})
        assert result == b'{"a":2,"m":3,"z":1}'

    def test_no_whitespace(self):
        result = canonicalize({"key": "value"})
        assert b" " not in result
        assert b"\n" not in result

    def test_integer_float_normalized(self):
        """1.0 -> 1 in canonical form."""
        a = canonicalize({"x": 1.0})
        b = canonicalize({"x": 1})
        assert a == b

    def test_nested_sorted_keys(self):
        result = canonicalize({"z": {"b": 1, "a": 2}})
        assert result == b'{"z":{"a":2,"b":1}}'

    def test_list_order_preserved(self):
        result = canonicalize({"list": [3, 1, 2]})
        assert result == b'{"list":[3,1,2]}'

    def test_unicode_preserved(self):
        result = canonicalize({"city": "São Paulo"})
        assert "São Paulo".encode("utf-8") in result

    def test_empty_dict(self):
        result = canonicalize({})
        assert result == b"{}"

    def test_empty_list(self):
        result = canonicalize({"items": []})
        assert result == b'{"items":[]}'


class TestComputeHash:
    """SHA-256 hash tests."""

    def test_deterministic(self):
        """Same input always produces same hash."""
        obj = {"key": "value", "num": 42}
        hashes = [compute_hash(obj) for _ in range(100)]
        assert len(set(hashes)) == 1

    def test_differs_on_change(self):
        ha = compute_hash({"key": "a"})
        hb = compute_hash({"key": "b"})
        assert ha != hb

    def test_hex_digest_format(self):
        h = compute_hash({"x": 1})
        assert len(h) == 64
        assert all(c in "0123456789abcdef" for c in h)

    def test_key_order_irrelevant(self):
        """Different key ordering, same logical content -> same hash."""
        ha = compute_hash({"a": 1, "b": 2})
        hb = compute_hash({"b": 2, "a": 1})
        assert ha == hb


class TestVerifyHash:
    """Hash verification tests."""

    def test_match(self):
        obj = {"key": "value"}
        h = compute_hash(obj)
        assert verify_hash(obj, h) is True

    def test_mismatch(self):
        obj = {"key": "value"}
        assert verify_hash(obj, "0" * 64) is False

    def test_tamper_detection(self):
        original = {"amount": 1000}
        h = compute_hash(original)
        tampered = {"amount": 999}
        assert verify_hash(tampered, h) is False
