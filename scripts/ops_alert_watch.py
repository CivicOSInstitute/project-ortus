#!/usr/bin/env python3
"""
ops_alert_watch — Structured event alerting hook for ORTUS API observability logs.

Reads a stream of StructuredLogger JSON lines (from stdin or a log file) and
emits ALERT or WARN lines when configurable thresholds are breached:

  (a) Repeated diagnostic BLOCK  — same reason code appears ≥ N times in a window
  (b) Rate-limit spikes           — rate_limited events for a given key exceed N/minute
  (c) Gate failure bursts         — /gate/verdict responses with non-200 status appear
                                    ≥ N times in a window

Exit codes:
  0  — no alerts emitted
  1  — one or more ALERT or WARN lines were emitted

Usage:
  # Watch a live log stream (API stdout/stderr)
  python3 scripts/ops_alert_watch.py < /var/log/ortus-api.log

  # Tail a rotating log file
  tail -f /var/log/ortus-api.log | python3 scripts/ops_alert_watch.py

  # Process an existing log file
  python3 scripts/ops_alert_watch.py /var/log/ortus-api.log

Environment variables (all optional):

  ORTUS_ALERT_BLOCK_THRESHOLD     int  ≥3   Repeated BLOCK threshold (default: 3)
  ORTUS_ALERT_BLOCK_WINDOW_SECS    int  ≥60  Block window in seconds        (default: 300)
  ORTUS_ALERT_RATELIMIT_THRESHOLD  int  ≥2   Rate-limit spike threshold     (default: 3)
  ORTUS_ALERT_RATELIMIT_WINDOW_SECS int ≥30  Rate-limit window in seconds   (default: 60)
  ORTUS_ALERT_GATEFAIL_THRESHOLD   int  ≥2   Gate failure burst threshold   (default: 3)
  ORTUS_ALERT_GATEFAIL_WINDOW_SECS int  ≥60  Gate-fail window in seconds    (default: 300)
  ORTUS_ALERT_SUMMARY              int  0|1  Print summary on EOF           (default: 1)
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterator, TextIO

# ---------------------------------------------------------------------------
# Env helper (must be defined before use below)
# ---------------------------------------------------------------------------

def _env_int(name: str, default: int, *, min_val: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        sys.stderr.write(f"[ops_alert_watch] {name}={raw!r} is not an integer; using default {default}\n")
        return default
    if val < min_val:
        sys.stderr.write(f"[ops_alert_watch] {name}={val} is below minimum {min_val}; using {min_val}\n")
        return min_val
    return val


# ---------------------------------------------------------------------------
# Configuration (from env, with safe defaults)
# ---------------------------------------------------------------------------

BLOCK_THRESHOLD: int = _env_int("ORTUS_ALERT_BLOCK_THRESHOLD", 3, min_val=1)
BLOCK_WINDOW_SECS: int = _env_int("ORTUS_ALERT_BLOCK_WINDOW_SECS", 300, min_val=1)

RL_THRESHOLD: int = _env_int("ORTUS_ALERT_RATELIMIT_THRESHOLD", 3, min_val=1)
RL_WINDOW_SECS: int = _env_int("ORTUS_ALERT_RATELIMIT_WINDOW_SECS", 60, min_val=1)

GF_THRESHOLD: int = _env_int("ORTUS_ALERT_GATEFAIL_THRESHOLD", 3, min_val=1)
GF_WINDOW_SECS: int = _env_int("ORTUS_ALERT_GATEFAIL_WINDOW_SECS", 300, min_val=1)

PRINT_SUMMARY: bool = os.environ.get("ORTUS_ALERT_SUMMARY", "1") != "0"


# ---------------------------------------------------------------------------
# Event structures
# ---------------------------------------------------------------------------

@dataclass
class Alert:
    level: str          # "ALERT" or "WARN"
    code: str           # short alert code
    message: str
    detail: dict | None = None

    def render(self) -> str:
        body = f"[{self.level}] {self.code} — {self.message}"
        if self.detail:
            body += f" | {json.dumps(self.detail)}"
        return body


@dataclass
class BlockEntry:
    reason_code: str
    ts: float


@dataclass
class RLEntry:
    api_key_prefix: str
    endpoint: str
    ts: float


@dataclass
class GFEntry:
    status_code: int
    path: str
    ts: float


# ---------------------------------------------------------------------------
# Sliding-window state
# ---------------------------------------------------------------------------

class SlidingWindow:
    """Keeps entries within a rolling time window, discards expired ones on query."""

    def __init__(self, window_secs: float):
        self.window_secs = window_secs
        self.entries: list[float] = []

    def add(self, ts: float) -> None:
        self.entries.append(ts)

    def expire_before(self, now: float) -> None:
        cutoff = now - self.window_secs
        # discard expired from the front (list is append-only, oldest first)
        self.entries = [e for e in self.entries if e >= cutoff]

    def count(self, now: float) -> int:
        self.expire_before(now)
        return len(self.entries)


# ---------------------------------------------------------------------------
# Core watcher
# ---------------------------------------------------------------------------

class AlertWatcher:
    def __init__(self) -> None:
        # reason_code -> SlidingWindow
        self.block_windows: dict[str, SlidingWindow] = defaultdict(
            lambda: SlidingWindow(BLOCK_WINDOW_SECS)
        )
        # (api_key_prefix, endpoint) -> SlidingWindow
        self.rl_windows: dict[tuple[str, str], SlidingWindow] = defaultdict(
            lambda: SlidingWindow(RL_WINDOW_SECS)
        )
        # status_code -> SlidingWindow
        self.gf_windows: dict[int, SlidingWindow] = defaultdict(
            lambda: SlidingWindow(GF_WINDOW_SECS)
        )

        self.alerts_issued: list[Alert] = []

    # ------------------------------------------------------------------
    # Processing
    # ------------------------------------------------------------------

    def process(self, raw: str) -> list[Alert]:
        """Parse one JSON log line and return any triggered alerts."""
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            return []

        now = _parse_ts(ev.get("timestamp"))
        if now is None:
            return []

        event_type = ev.get("event", "")
        alerts: list[Alert] = []

        if event_type == "request_end":
            alerts += self._check_request_end(ev, now)
        elif event_type == "rate_limited":
            alerts += self._check_rate_limited(ev, now)

        return alerts

    def _check_request_end(self, ev: dict, now: float) -> list[Alert]:
        """Emit ALERT if reason_code BLOCK repeats within the block window."""
        alerts: list[Alert] = []

        # Extract reason_code from DRK verdict in response or from status code
        # DRK verdict embedded by api_server in response for /reason, /review
        reason_code = _nested_get(ev, "response_verdict", "reason_code") or ""
        status_code = ev.get("status_code", 200)

        # Check gate failure: non-200 on /gate/verdict
        path = ev.get("path", "")
        if path.startswith("/gate/") and status_code != 200:
            key = status_code
            self.gf_windows[key].add(now)
            count = self.gf_windows[key].count(now)
            if count >= GF_THRESHOLD:
                alert = Alert(
                    level="ALERT",
                    code="GATE_FAILURE_BURST",
                    message=(
                        f"Gate failure burst: {count} /gate/ responses with status={key} "
                        f"in the last {GF_WINDOW_SECS}s (threshold: {GF_THRESHOLD})"
                    ),
                    detail={"status_code": key, "count": count, "window_secs": GF_WINDOW_SECS},
                )
                alerts.append(alert)

        if reason_code.upper() == "BLOCK":
            key = reason_code  # same reason_code groups all BLOCKs together
            self.block_windows[key].add(now)
            count = self.block_windows[key].count(now)
            if count >= BLOCK_THRESHOLD:
                alert = Alert(
                    level="ALERT",
                    code="REPEATED_BLOCK",
                    message=(
                        f"Repeated diagnostic BLOCK: {count} BLOCK verdicts "
                        f"in the last {BLOCK_WINDOW_SECS}s (threshold: {BLOCK_THRESHOLD})"
                    ),
                    detail={
                        "reason_code": reason_code,
                        "count": count,
                        "window_secs": BLOCK_WINDOW_SECS,
                    },
                )
                alerts.append(alert)

        return alerts

    def _check_rate_limited(self, ev: dict, now: float) -> list[Alert]:
        """Emit WARN if rate_limited events spike for the same (key, endpoint)."""
        alerts: list[Alert] = []

        api_key_prefix = ev.get("api_key_prefix", "")
        endpoint = ev.get("endpoint", "")
        if not api_key_prefix and not endpoint:
            # Try to extract from nested structure used by RateLimiter
            api_key_prefix = ev.get("key", "")
            endpoint = ev.get("endpoint", "")

        if not api_key_prefix and not endpoint:
            return []

        key = (api_key_prefix, endpoint)
        self.rl_windows[key].add(now)
        count = self.rl_windows[key].count(now)
        if count >= RL_THRESHOLD:
            alert = Alert(
                level="WARN",
                code="RATE_LIMIT_SPIKE",
                message=(
                    f"Rate-limit spike: {count} rate-limited events for key-prefix "
                    f"'{api_key_prefix}' endpoint '{endpoint}' "
                    f"in the last {RL_WINDOW_SECS}s (threshold: {RL_THRESHOLD})"
                ),
                detail={
                    "api_key_prefix": api_key_prefix,
                    "endpoint": endpoint,
                    "count": count,
                    "window_secs": RL_WINDOW_SECS,
                },
            )
            alerts.append(alert)

        return alerts

    # ------------------------------------------------------------------
    # Output helpers
    # ------------------------------------------------------------------

    def emit(self, alerts: list[Alert]) -> None:
        for a in alerts:
            print(a.render(), flush=True)
            self.alerts_issued.append(a)

    def summary(self) -> int:
        """Print summary, return total alert count."""
        total = len(self.alerts_issued)
        if PRINT_SUMMARY:
            level_counts: dict[str, int] = defaultdict(int)
            for a in self.alerts_issued:
                level_counts[a.level] += 1
            sys.stderr.write(
                f"[ops_alert_watch] Summary: {total} alert(s) issued "
                f"({dict(level_counts)}) — exiting.\n"
            )
        return total


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

def _parse_ts(ts_raw: str | None) -> float | None:
    """Parse ISO-8601-ish timestamp to epoch float."""
    if not ts_raw:
        return None
    try:
        # ISO format with Z suffix
        if ts_raw.endswith("Z"):
            ts_raw = ts_raw[:-1] + "+00:00"
        import datetime

        dt = datetime.datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
        return dt.timestamp()
    except Exception:
        return None


def _nested_get(d: dict, *keys: str) -> str:
    """Navigate nested dict with dot-keys like 'a.b.c' or sequential keys."""
    result: dict | str = d
    for k in keys:
        if isinstance(result, dict):
            result = result.get(k, {})
        else:
            return ""
    return str(result) if result else ""


# ---------------------------------------------------------------------------
# Stream / file reader
# ---------------------------------------------------------------------------

def lines_from_file(path: str) -> Iterator[str]:
    """Yield lines from a file path or '-' for stdin."""
    if path == "-":
        yield from sys.stdin
    else:
        with open(path) as fh:
            yield from fh


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    watcher = AlertWatcher()

    # Accept a file path as first positional arg, otherwise read stdin
    target: str | None = None
    if len(sys.argv) > 1:
        target = sys.argv[1]
        if not target.startswith("-"):
            sys.stderr.write(f"[ops_alert_watch] Reading from file: {target}\n")
        else:
            target = None

    source: TextIO | Iterator[str]
    if target:
        source = lines_from_file(target)
    else:
        source = sys.stdin

    for line in source:
        line = line.rstrip("\n")
        if not line:
            continue
        alerts = watcher.process(line)
        if alerts:
            watcher.emit(alerts)

    return 1 if watcher.alerts_issued else 0


if __name__ == "__main__":
    sys.exit(main())
