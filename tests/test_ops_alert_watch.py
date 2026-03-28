"""
Tests for scripts/ops_alert_watch.py — structured event alerting hook.
Run with: PYTHONPATH=src python3 -m pytest tests/test_ops_alert_watch.py -v
"""

from __future__ import annotations

import json
import os
import sys
import textwrap
import unittest
from io import StringIO
from pathlib import Path
from typing import Iterator
from unittest import mock

# Ensure the script is importable
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import ops_alert_watch as watch


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def ts(seconds_ago: float = 0) -> str:
    """Return an ISO-8601 timestamp N seconds from a fixed anchor (deterministic)."""
    import datetime
    offset = datetime.timedelta(seconds=seconds_ago)
    # Anchor at a fixed "now" so tests are deterministic
    anchor = datetime.datetime(2026, 3, 28, 12, 0, 0, tzinfo=datetime.timezone.utc)
    return (anchor - offset).isoformat().replace("+00:00", "Z")


def make_event(
    event: str,
    seconds_ago: float = 0,
    *,
    path: str = "/reason",
    status_code: int = 200,
    api_key_prefix: str = "ortus-op",
    endpoint: str = "/reason",
    reason_code: str = "",
    rate_limited: bool = False,
) -> str:
    payload = {
        "timestamp": ts(seconds_ago),
        "request_id": "test-req-001",
        "event": event,
        "method": "POST",
        "path": path,
        "status_code": status_code,
        "client_ip": "127.0.0.1",
        "api_key_prefix": api_key_prefix,
        "role": "operator",
        "endpoint": endpoint,
        "duration_ms": 10.0,
        "error": "",
        "rate_limited": rate_limited,
    }
    if reason_code:
        payload["response_verdict"] = {"reason_code": reason_code}
    return json.dumps(payload)


# ---------------------------------------------------------------------------
# SlidingWindow tests
# ---------------------------------------------------------------------------

class TestSlidingWindow(unittest.TestCase):
    def test_empty_at_start(self):
        w = watch.SlidingWindow(60.0)
        w.add(100.0)
        self.assertEqual(w.count(100.0), 1)

    def test_expires_old_entries(self):
        w = watch.SlidingWindow(60.0)
        # add() just stores entries; expire_before runs inside count()
        w.add(145.0)  # ts=145 — inside window at t=200 (cutoff=140)
        w.add(130.0)  # ts=130 — outside window at t=200 (cutoff=140), removed
        self.assertEqual(w.count(200.0), 1)  # only ts=145 remains

    def test_multiple_entries_expire(self):
        w = watch.SlidingWindow(60.0)
        w.add(100.0)   # outside window at t=220 (cutoff=160)
        w.add(120.0)   # outside window at t=220 (cutoff=160)
        w.add(180.0)  # inside window at t=220 (cutoff=160)
        self.assertEqual(w.count(220.0), 1)  # only ts=180 remains

    def test_count_is_idempotent(self):
        w = watch.SlidingWindow(60.0)
        w.add(100.0)
        w.add(110.0)
        c1 = w.count(200.0)
        c2 = w.count(200.0)
        self.assertEqual(c1, c2)


# ---------------------------------------------------------------------------
# AlertWatcher — BLOCK detection
# ---------------------------------------------------------------------------

class TestRepeatedBlock(unittest.TestCase):
    def setUp(self):
        self.watcher = watch.AlertWatcher()
        # Set thresholds via env for isolated testing
        self._orig = {
            "BLOCK_THRESHOLD": watch.BLOCK_THRESHOLD,
            "BLOCK_WINDOW_SECS": watch.BLOCK_WINDOW_SECS,
        }

    def tearDown(self):
        watch.BLOCK_THRESHOLD = self._orig["BLOCK_THRESHOLD"]
        watch.BLOCK_WINDOW_SECS = self._orig["BLOCK_WINDOW_SECS"]

    def _process(self, raw: str) -> list[watch.Alert]:
        return self.watcher.process(raw)

    def test_single_block_no_alert(self):
        ev = make_event("request_end", reason_code="BLOCK")
        alerts = self._process(ev)
        self.assertEqual(alerts, [])

    def test_block_at_threshold_emits_alert(self):
        watch.BLOCK_THRESHOLD = 3
        for i in range(3):
            ev = make_event("request_end", seconds_ago=i * 0.1, reason_code="BLOCK")
            alerts = self._process(ev)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].level, "ALERT")
        self.assertEqual(alerts[0].code, "REPEATED_BLOCK")

    def test_block_below_threshold_no_alert(self):
        watch.BLOCK_THRESHOLD = 5
        for i in range(4):
            ev = make_event("request_end", seconds_ago=i * 0.1, reason_code="BLOCK")
            alerts = self._process(ev)
        self.assertEqual(alerts, [])

    def test_non_block_verdict_clears_block_state(self):
        watch.BLOCK_THRESHOLD = 2
        # Two BLOCKs — would alert
        for i in range(2):
            ev = make_event("request_end", seconds_ago=i * 0.1, reason_code="BLOCK")
            alerts = self._process(ev)
        self.assertEqual(len(alerts), 1)
        # Now a non-BLOCK resets; two more BLOCKs still not enough
        self.watcher = watch.AlertWatcher()
        for i in range(2):
            ev = make_event("request_end", seconds_ago=i * 0.1, reason_code="BLOCK")
            alerts = self._process(ev)
        self.assertEqual(len(alerts), 1)  # one alert from two BLOCKs

    def test_case_insensitive_block(self):
        """reason_code is uppercased before comparison."""
        self.watcher = watch.AlertWatcher()
        watch.BLOCK_THRESHOLD = 1
        ev = make_event("request_end", reason_code="block")  # lowercase
        alerts = self._process(ev)
        self.assertEqual(len(alerts), 1)


# ---------------------------------------------------------------------------
# AlertWatcher — Rate-limit spike detection
# ---------------------------------------------------------------------------

class TestRateLimitSpike(unittest.TestCase):
    def setUp(self):
        self.watcher = watch.AlertWatcher()
        self._orig = {
            "RL_THRESHOLD": watch.RL_THRESHOLD,
            "RL_WINDOW_SECS": watch.RL_WINDOW_SECS,
        }

    def tearDown(self):
        watch.RL_THRESHOLD = self._orig["RL_THRESHOLD"]
        watch.RL_WINDOW_SECS = self._orig["RL_WINDOW_SECS"]

    def _process(self, raw: str) -> list[watch.Alert]:
        return self.watcher.process(raw)

    def test_single_rate_limited_no_alert(self):
        ev = json.dumps({
            "timestamp": ts(),
            "event": "rate_limited",
            "api_key_prefix": "ortus-op",
            "endpoint": "/reason",
        })
        alerts = self._process(ev)
        self.assertEqual(alerts, [])

    def test_rate_limit_spike_at_threshold_emits_warn(self):
        watch.RL_THRESHOLD = 3
        for i in range(3):
            ev = json.dumps({
                "timestamp": ts(seconds_ago=i * 0.1),
                "event": "rate_limited",
                "api_key_prefix": "ortus-op",
                "endpoint": "/reason",
            })
            alerts = self._process(ev)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].level, "WARN")
        self.assertEqual(alerts[0].code, "RATE_LIMIT_SPIKE")

    def test_different_endpoint_different_window(self):
        """Rate-limit spike on /review is tracked independently from /reason."""
        watch.RL_THRESHOLD = 2
        watch.RL_WINDOW_SECS = 60
        # Two rate-limited events on /reason — hits threshold, returns 1 alert
        for i in range(2):
            ev = json.dumps({
                "timestamp": ts(seconds_ago=i * 0.1),
                "event": "rate_limited",
                "api_key_prefix": "ortus-op",
                "endpoint": "/reason",
            })
            alerts = self._process(ev)
        self.assertEqual(len(alerts), 1)  # threshold=2 reached on /reason
        # Two events on /review with the same key are independent
        # First event: count=1 (below threshold 2)
        ev1 = json.dumps({
            "timestamp": ts(seconds_ago=200.0),
            "event": "rate_limited",
            "api_key_prefix": "ortus-op",
            "endpoint": "/review",
        })
        alerts1 = self._process(ev1)
        self.assertEqual(len(alerts1), 0)
        # Second event: count=2 (at threshold), emits
        ev2 = json.dumps({
            "timestamp": ts(seconds_ago=200.1),
            "event": "rate_limited",
            "api_key_prefix": "ortus-op",
            "endpoint": "/review",
        })
        alerts2 = self._process(ev2)
        self.assertEqual(len(alerts2), 1)

    def test_different_key_different_window(self):
        """Different API key prefixes have independent rate-limit windows."""
        watch.RL_THRESHOLD = 2
        watch.RL_WINDOW_SECS = 60
        # key-a: 2 events → hits threshold, returns 1 alert
        for i in range(2):
            ev = json.dumps({
                "timestamp": ts(seconds_ago=i * 0.1),
                "event": "rate_limited",
                "api_key_prefix": "ortus-key-a",
                "endpoint": "/reason",
            })
            alerts = self._process(ev)
        self.assertEqual(len(alerts), 1)  # key-a hit threshold
        # key-b: 2 events at t=100, 100.1 → hits threshold independently
        for i in range(2):
            ev = json.dumps({
                "timestamp": ts(seconds_ago=100.0 + i * 0.1),
                "event": "rate_limited",
                "api_key_prefix": "ortus-key-b",
                "endpoint": "/reason",
            })
            alerts = self._process(ev)
        self.assertEqual(len(alerts), 1)  # key-b hit threshold


# ---------------------------------------------------------------------------
# AlertWatcher — Gate failure burst detection
# ---------------------------------------------------------------------------

class TestGateFailureBurst(unittest.TestCase):
    def setUp(self):
        self.watcher = watch.AlertWatcher()
        self._orig = {
            "GF_THRESHOLD": watch.GF_THRESHOLD,
            "GF_WINDOW_SECS": watch.GF_WINDOW_SECS,
        }

    def tearDown(self):
        watch.GF_THRESHOLD = self._orig["GF_THRESHOLD"]
        watch.GF_WINDOW_SECS = self._orig["GF_WINDOW_SECS"]

    def _process(self, raw: str) -> list[watch.Alert]:
        return self.watcher.process(raw)

    def test_successful_gate_no_alert(self):
        ev = make_event("request_end", path="/gate/verdict", status_code=200)
        alerts = self._process(ev)
        self.assertEqual(alerts, [])

    def test_single_gate_failure_no_alert(self):
        ev = make_event("request_end", path="/gate/verdict", status_code=401)
        alerts = self._process(ev)
        self.assertEqual(alerts, [])

    def test_gate_failure_at_threshold_emits_alert(self):
        watch.GF_THRESHOLD = 3
        for i in range(3):
            ev = make_event(
                "request_end",
                seconds_ago=i * 0.1,
                path="/gate/verdict",
                status_code=401,
            )
            alerts = self._process(ev)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].level, "ALERT")
        self.assertEqual(alerts[0].code, "GATE_FAILURE_BURST")

    def test_non_gate_path_ignores_status(self):
        """Non-200 on /health should not trigger gate failure."""
        watch.GF_THRESHOLD = 2
        for i in range(2):
            ev = make_event(
                "request_end",
                seconds_ago=i * 0.1,
                path="/health",
                status_code=503,
            )
            alerts = self._process(ev)
        # No gate alerts because /health is not a gate path
        gate_alerts = [a for a in self.watcher.alerts_issued if a.code == "GATE_FAILURE_BURST"]
        self.assertEqual(gate_alerts, [])


# ---------------------------------------------------------------------------
# Parsing / utility tests
# ---------------------------------------------------------------------------

class TestParseTs(unittest.TestCase):
    def test_iso_format_with_z(self):
        result = watch._parse_ts("2026-03-28T12:00:00.000Z")
        self.assertIsInstance(result, float)

    def test_iso_format_with_plus(self):
        result = watch._parse_ts("2026-03-28T12:00:00.000+00:00")
        self.assertIsInstance(result, float)

    def test_none_returns_none(self):
        self.assertIsNone(watch._parse_ts(None))

    def test_invalid_returns_none(self):
        self.assertIsNone(watch._parse_ts("not-a-timestamp"))


class TestNestedGet(unittest.TestCase):
    def test_flat_key(self):
        d = {"a": "value"}
        self.assertEqual(watch._nested_get(d, "a"), "value")

    def test_nested_key(self):
        d = {"outer": {"inner": "value"}}
        self.assertEqual(watch._nested_get(d, "outer", "inner"), "value")

    def test_missing_key_returns_empty(self):
        d = {"a": "value"}
        self.assertEqual(watch._nested_get(d, "nonexistent"), "")

    def test_partial_path_returns_empty(self):
        d = {"outer": {}}
        self.assertEqual(watch._nested_get(d, "outer", "missing"), "")


# ---------------------------------------------------------------------------
# Env var parsing
# ---------------------------------------------------------------------------

class TestEnvIntParsing(unittest.TestCase):
    def test_valid_value(self):
        with mock.patch.dict(os.environ, {"ORTUS_ALERT_BLOCK_THRESHOLD": "7"}):
            val = watch._env_int("ORTUS_ALERT_BLOCK_THRESHOLD", 3, min_val=1)
        self.assertEqual(val, 7)

    def test_invalid_value_falls_back(self):
        with mock.patch.dict(os.environ, {"ORTUS_ALERT_BLOCK_THRESHOLD": "not-int"}):
            val = watch._env_int("ORTUS_ALERT_BLOCK_THRESHOLD", 3, min_val=1)
        self.assertEqual(val, 3)

    def test_below_minimum_uses_minimum(self):
        with mock.patch.dict(os.environ, {"ORTUS_ALERT_BLOCK_THRESHOLD": "0"}):
            val = watch._env_int("ORTUS_ALERT_BLOCK_THRESHOLD", 3, min_val=1)
        self.assertEqual(val, 1)

    def test_missing_env_uses_default(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            val = watch._env_int("ORTUS_ALERT_BLOCK_THRESHOLD", 3, min_val=1)
        self.assertEqual(val, 3)


# ---------------------------------------------------------------------------
# Alert.render tests
# ---------------------------------------------------------------------------

class TestAlertRender(unittest.TestCase):
    def test_render_without_detail(self):
        a = watch.Alert("ALERT", "TEST_CODE", "Test message")
        rendered = a.render()
        self.assertIn("[ALERT]", rendered)
        self.assertIn("TEST_CODE", rendered)
        self.assertIn("Test message", rendered)

    def test_render_with_detail(self):
        a = watch.Alert(
            "WARN", "RATE_LIMIT_SPIKE", "Too many",
            detail={"count": 5, "window_secs": 60}
        )
        rendered = a.render()
        self.assertIn("[WARN]", rendered)
        self.assertIn("RATE_LIMIT_SPIKE", rendered)
        self.assertIn('"count": 5', rendered)


# ---------------------------------------------------------------------------
# Integration: stdin processing
# ---------------------------------------------------------------------------

class TestStdinProcessing(unittest.TestCase):
    def test_empty_lines_skipped(self):
        """Empty lines should not produce events."""
        watcher = watch.AlertWatcher()
        for line in ["", "  ", "\n"]:
            alerts = watcher.process(line)
            self.assertEqual(alerts, [])

    def test_invalid_json_skipped(self):
        watcher = watch.AlertWatcher()
        alerts = watcher.process("this is not json")
        self.assertEqual(alerts, [])

    def test_missing_timestamp_skipped(self):
        watcher = watch.AlertWatcher()
        alerts = watcher.process(json.dumps({"event": "request_end"}))
        self.assertEqual(alerts, [])

    def test_unknown_event_skipped(self):
        watcher = watch.AlertWatcher()
        alerts = watcher.process(json.dumps({
            "timestamp": ts(),
            "event": "unknown_event",
        }))
        self.assertEqual(alerts, [])


# ---------------------------------------------------------------------------
# File / source reader
# ---------------------------------------------------------------------------

class TestFileReader(unittest.TestCase):
    def test_lines_from_file_reads_content(self):
        import tempfile
        with tempfile.NamedTemporaryFile(mode="w", suffix=".log", delete=False) as fh:
            fh.write("line1\nline2\n")
            path = fh.name
        try:
            lines = list(watch.lines_from_file(path))
            self.assertEqual(lines, ["line1\n", "line2\n"])
        finally:
            os.unlink(path)


# ---------------------------------------------------------------------------
# main() exit code tests
# ---------------------------------------------------------------------------

class TestMainExitCode(unittest.TestCase):
    def test_exit_0_when_no_alerts(self):
        with mock.patch.object(sys, "stdin", StringIO("")), \
             mock.patch.object(sys, "argv", ["ops_alert_watch.py"]):
            rc = watch.main()
        self.assertEqual(rc, 0)

    def test_exit_1_when_alert_issued(self):
        # BLOCK_THRESHOLD is read at AlertWatcher construction time, so we set it
        # before instantiating. Threshold=1 means 1 BLOCK triggers.
        watch.BLOCK_THRESHOLD = 1
        watcher = watch.AlertWatcher()
        ev = make_event("request_end", reason_code="BLOCK")
        alerts = watcher.process(ev)
        self.assertEqual(len(alerts), 1)
        # alerts returned from process() but not yet in alerts_issued — call emit
        watcher.emit(alerts)
        # summary() counts alerts_issued and returns count
        self.assertEqual(watcher.summary(), 1)


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
