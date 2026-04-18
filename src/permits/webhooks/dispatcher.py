"""
Webhook dispatcher — outbound event notifications to municipality endpoints.

Each municipality registers one or more HTTPS endpoints that ORTUS notifies
when permit-related events occur (status changes, decisions). Events are
signed with HMAC-SHA256 over the full canonical envelope so the receiver
can verify authenticity and detect tampering of any envelope field.

The dispatcher performs synchronous HTTP delivery via urllib (stdlib only)
with exponential-backoff retry (3 attempts: 1s, 2s, 4s). Delivery failures
are logged but do not raise — a broken municipal endpoint must never block
the permit workflow.

SSRF hardening:
  * only https:// URLs accepted
  * literal-IP hostnames rejected if private / loopback / link-local /
    metadata / reserved / multicast / unspecified (IPv4 and IPv6, including
    IPv4-mapped IPv6 such as ::ffff:127.0.0.1)
  * numeric-encoding bypass forms (decimal integer 2130706433, octal-padded
    0177.0.0.1) rejected
  * DNS is resolved at BOTH subscribe time and dispatch time; if a DNS rebind
    swaps a public answer for a private one between those checks, the
    dispatch is skipped
  * DNS resolution failure at subscribe time is fatal (reject); at dispatch
    time it is logged and the delivery is skipped
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import secrets as _secrets
import socket
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional
from urllib import request as _urllib_request
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_BLOCKED_HOSTNAMES = {"localhost", "ip6-localhost", "ip6-loopback"}

MIN_SECRET_LENGTH = 32
DEFAULT_TIMEOUT = 10
MAX_ATTEMPTS = 3
_BACKOFF_SECONDS = (1, 2, 4)


# ---------------------------------------------------------------------------
# Redirect SSRF protection (P2.2-F1)
#
# Following a 3xx redirect would reopen the SSRF door: an attacker registers
# a public URL whose endpoint 302s to 169.254.169.254/latest/meta-data. The
# subscribe-time and dispatch-time IP checks only validate the *original*
# host, so without an explicit guard urllib would silently chase the Location
# header to the internal target. We install a module-level opener that
# refuses redirects outright and logs the attempted target URL.
# ---------------------------------------------------------------------------

class _NoRedirectHandler(_urllib_request.HTTPRedirectHandler):
    """Refuse every redirect instead of following it."""

    def _refuse(self, req, fp, code, msg, headers):
        target = (headers.get("Location") or headers.get("URI") or "<unknown>") if headers else "<unknown>"
        logger.warning(
            "ortus.webhook.redirect_blocked from=%s to=%s code=%s",
            req.full_url, target, code,
        )
        raise HTTPError(
            req.full_url, code,
            f"Webhook dispatcher refused redirect to {target}",
            headers, fp,
        )

    def http_error_301(self, req, fp, code, msg, headers):  # type: ignore[override]
        return self._refuse(req, fp, code, msg, headers)

    http_error_302 = http_error_301
    http_error_303 = http_error_301
    http_error_307 = http_error_301
    http_error_308 = http_error_301


_opener = _urllib_request.build_opener(_NoRedirectHandler())


# Module-level injection points for tests (monkeypatch-friendly).
def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _resolve(hostname: str) -> list[str]:
    """Return the unique IP strings for ``hostname``.

    Raises OSError if resolution fails or returns no addresses. Tests can
    monkeypatch this module-level hook to inject DNS answers.
    """
    try:
        infos = socket.getaddrinfo(hostname, None)
    except (socket.gaierror, OSError) as exc:
        raise OSError(f"DNS resolution failed for {hostname}: {exc}") from exc
    seen: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip = sockaddr[0]
        if "%" in ip:
            ip = ip.split("%", 1)[0]
        if ip and ip not in seen:
            seen.append(ip)
    if not seen:
        raise OSError(f"DNS resolution for {hostname} returned no addresses")
    return seen


def _is_private_addr(addr) -> bool:
    # IPv4-mapped IPv6 (e.g. ::ffff:127.0.0.1) — inspect the embedded v4.
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return _is_private_addr(addr.ipv4_mapped)
    return (
        addr.is_loopback
        or addr.is_link_local
        or addr.is_private
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _is_private_ip(ip: str) -> bool:
    try:
        return _is_private_addr(ipaddress.ip_address(ip))
    except ValueError:
        return False


def _reject_numeric_ip_encodings(hostname: str) -> None:
    """Reject non-canonical numeric encodings of IPs that bypass naive
    string checks (decimal-integer 2130706433, octal-padded 0177.0.0.1, etc.).

    Canonical dotted-quads / IPv6 literals parse via ``ip_address`` and are
    handled by the caller's private-IP check instead.
    """
    if not hostname:
        return
    try:
        ipaddress.ip_address(hostname)
        return  # canonical IP literal — let the caller validate privacy.
    except ValueError:
        pass
    if hostname.isdigit():
        raise ValueError(
            f"Webhook hostname {hostname!r} looks like a numeric IP encoding"
        )
    parts = hostname.split(".")
    if len(parts) >= 2 and all(p and p.isdigit() for p in parts):
        raise ValueError(
            f"Webhook hostname {hostname!r} looks like a numeric IP encoding"
        )


def _validate_webhook_url(url: str) -> list[str]:
    """Validate a webhook URL. Returns the resolved IP list on success.

    Raises ValueError on any unsafe URL (non-https, blocked hostname,
    private/loopback IP, numeric-encoding bypass, DNS resolution failure,
    or a hostname that resolves to a private/internal address).
    """
    if not url or not isinstance(url, str):
        raise ValueError("Webhook URL must be a non-empty string")

    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise ValueError(f"Webhook URL must use https (got {parsed.scheme!r})")

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise ValueError("Webhook URL must include a hostname")

    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith(".local"):
        raise ValueError(f"Webhook URL hostname is not allowed: {hostname}")

    _reject_numeric_ip_encodings(hostname)

    # Literal canonical IP — validate privacy directly, no DNS lookup needed.
    try:
        addr = ipaddress.ip_address(hostname)
    except ValueError:
        addr = None
    if addr is not None:
        if _is_private_addr(addr):
            raise ValueError(
                f"Webhook URL points to a private/internal address: {hostname}"
            )
        return [str(addr)]

    # Hostname — resolve via DNS and reject if any answer is private.
    try:
        ips = _resolve(hostname)
    except OSError as exc:
        raise ValueError(
            f"Webhook URL hostname {hostname!r} could not be resolved: {exc}"
        ) from exc
    for ip in ips:
        if _is_private_ip(ip):
            raise ValueError(
                f"Webhook URL hostname {hostname} resolves to a "
                f"private/internal address: {ip}"
            )
    return ips


# ---------------------------------------------------------------------------
# Signing
# ---------------------------------------------------------------------------

def _canonical_envelope(envelope: dict) -> str:
    return json.dumps(envelope, sort_keys=True, separators=(",", ":"))


def _build_signature(secret: str, envelope: dict) -> str:
    """Return the ``X-ORTUS-Signature`` header value for ``envelope``.

    Format: ``t=<timestamp>,v1=<hex_hmac>`` (Stripe-style).

    The signed payload is ``f"{timestamp}.{canonical_json}"`` — binding the
    timestamp outside the JSON as well lets receivers reject stale deliveries
    independently of how they parse the body.
    """
    ts = envelope["timestamp"]
    canonical = _canonical_envelope(envelope)
    signed = f"{ts}.{canonical}".encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


def verify_webhook_signature(
    secret: str,
    signature_header: str,
    raw_body: str,
) -> bool:
    """Verify an ORTUS webhook signature on the receiver side.

    Args:
        secret: The shared secret provided at subscription time.
        signature_header: Value of the ``X-ORTUS-Signature`` header,
            formatted as ``t=<timestamp>,v1=<hex>``.
        raw_body: The exact HTTP body received (canonical JSON as sent).

    Returns True iff the signature is well-formed and matches
    ``HMAC-SHA256(secret, f"{t}.{raw_body}")``. Never raises.
    """
    if not secret or not signature_header or raw_body is None:
        return False
    try:
        parts = {}
        for segment in signature_header.split(","):
            if "=" not in segment:
                return False
            k, v = segment.split("=", 1)
            parts[k.strip()] = v.strip()
        ts = parts["t"]
        provided = parts["v1"]
    except (KeyError, ValueError):
        return False
    signed = f"{ts}.{raw_body}".encode("utf-8")
    expected = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided, expected)


# ---------------------------------------------------------------------------
# HTTP delivery
# ---------------------------------------------------------------------------

def _attempt_delivery(
    url: str,
    headers: dict,
    body: str,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """POST ``body`` to ``url`` with ``headers`` via urllib (stdlib).

    Returns a dict with ``status`` (``"delivered"``|``"failed"``),
    ``status_code`` (int, 0 for transport errors), and optionally ``error``.
    Only accepts https:// URLs; http:// is rejected without attempting.
    Never raises.
    """
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return {
            "status": "failed",
            "status_code": 0,
            "error": f"refusing non-https URL at dispatch: {parsed.scheme!r}",
        }

    req = _urllib_request.Request(
        url,
        data=body.encode("utf-8"),
        method="POST",
    )
    req.add_header("Content-Type", "application/json")
    for k, v in headers.items():
        req.add_header(k, v)

    try:
        with _opener.open(req, timeout=timeout) as resp:
            code = resp.getcode()
            if 200 <= code < 300:
                return {"status": "delivered", "status_code": code}
            return {"status": "failed", "status_code": code, "error": f"HTTP {code}"}
    except HTTPError as exc:
        return {"status": "failed", "status_code": exc.code, "error": exc.reason if exc.reason and "refused" in str(exc.reason).lower() else f"HTTP {exc.code}"}
    except (URLError, TimeoutError, OSError) as exc:
        return {"status": "failed", "status_code": 0, "error": str(exc)}
    except Exception as exc:  # pragma: no cover — defensive: never leak to caller
        return {"status": "failed", "status_code": 0, "error": f"{type(exc).__name__}: {exc}"}


@dataclass
class WebhookSubscription:
    """A municipality's registered webhook endpoint."""
    url: str
    municipality_id: str
    secret: str
    events: list = field(default_factory=list)
    is_active: bool = True
    created_at: str = ""
    resolved_ips: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "url": self.url,
            "municipality_id": self.municipality_id,
            "events": list(self.events),
            "is_active": self.is_active,
            "created_at": self.created_at,
        }


class WebhookDispatcher:
    """In-memory registry + synchronous HTTP dispatch for outbound webhooks."""

    SIGNATURE_HEADER = "X-ORTUS-Signature"
    EVENT_HEADER = "X-ORTUS-Event"
    TIMESTAMP_HEADER = "X-ORTUS-Timestamp"

    def __init__(self) -> None:
        self._subscriptions: dict[str, list[WebhookSubscription]] = {}

    def subscribe(
        self,
        municipality_id: str,
        url: str,
        events: list,
        secret: Optional[str] = None,
    ) -> WebhookSubscription:
        """Register a new subscription.

        Raises ValueError for invalid/unsafe URLs or secrets shorter than
        ``MIN_SECRET_LENGTH``. If ``secret`` is None, a 32-byte CSPRNG secret
        is generated via ``secrets.token_urlsafe(32)`` and stored on the
        returned subscription.
        """
        if not municipality_id:
            raise ValueError("municipality_id is required")

        resolved_ips = _validate_webhook_url(url)

        if secret is None:
            secret = _secrets.token_urlsafe(32)
        elif not isinstance(secret, str):
            raise ValueError("secret must be a string")
        elif len(secret) < MIN_SECRET_LENGTH:
            raise ValueError(
                f"Webhook secret must be at least {MIN_SECRET_LENGTH} characters "
                f"(use secrets.token_urlsafe(32) or an equivalent CSPRNG value)"
            )

        subscription = WebhookSubscription(
            url=url,
            municipality_id=municipality_id,
            secret=secret,
            events=list(events),
            is_active=True,
            created_at=datetime.now(timezone.utc).isoformat(),
            resolved_ips=resolved_ips,
        )
        self._subscriptions.setdefault(municipality_id, []).append(subscription)
        return subscription

    def unsubscribe(self, municipality_id: str, url: str) -> bool:
        bucket = self._subscriptions.get(municipality_id)
        if not bucket:
            return False
        before = len(bucket)
        bucket[:] = [s for s in bucket if s.url != url]
        return len(bucket) < before

    def get_subscriptions(self, municipality_id: str) -> list:
        return list(self._subscriptions.get(municipality_id, []))

    def dispatch(
        self,
        municipality_id: str,
        event_type: str,
        payload: dict,
    ) -> list:
        """Deliver ``event_type`` to every matching active subscription.

        Each delivery is retried up to ``MAX_ATTEMPTS`` times with
        exponential backoff. DNS is re-resolved per delivery and private
        answers are skipped (DNS-rebind protection). Delivery failures
        are logged but never raised.

        Returns a list of per-subscription delivery records, each shaped::

            {
                "url": str,
                "event": str,
                "payload": str,            # canonical JSON body as sent
                "signature": str,          # X-ORTUS-Signature header value
                "attempts": int,
                "status": "delivered" | "failed" | "skipped",
                "last_status_code": int,
                "last_error": str | None,
            }
        """
        records: list = []
        timestamp = datetime.now(timezone.utc).isoformat()

        for sub in self._subscriptions.get(municipality_id, []):
            if not sub.is_active:
                continue
            if event_type not in sub.events:
                continue

            envelope = {
                "event": event_type,
                "municipality_id": municipality_id,
                "timestamp": timestamp,
                "version": "v1",
                "data": payload,
            }
            canonical = _canonical_envelope(envelope)
            signature = _build_signature(sub.secret, envelope)

            base_record = {
                "url": sub.url,
                "event": event_type,
                "payload": canonical,
                "signature": signature,
            }

            # Dispatch-time SSRF re-validation (DNS rebind protection).
            rebind_error = self._check_dispatch_time_dns(sub.url)
            if rebind_error is not None:
                logger.error(
                    "ortus.webhook.ssrf_skip url=%s event=%s err=%s",
                    sub.url, event_type, rebind_error,
                )
                records.append({
                    **base_record,
                    "attempts": 0,
                    "status": "skipped",
                    "last_status_code": 0,
                    "last_error": f"SSRF check failed: {rebind_error}",
                })
                continue

            headers = {
                self.SIGNATURE_HEADER: signature,
                self.EVENT_HEADER: event_type,
                self.TIMESTAMP_HEADER: timestamp,
            }

            result = self._deliver_with_retry(sub.url, headers, canonical, event_type)

            records.append({
                **base_record,
                "attempts": result["attempts"],
                "status": result["status"],
                "last_status_code": result["status_code"],
                "last_error": result.get("error"),
            })

        return records

    @staticmethod
    def _check_dispatch_time_dns(url: str) -> Optional[str]:
        """Return an error string if the URL's hostname now resolves to a
        private/internal address (or resolution fails); otherwise None.
        """
        parsed = urlparse(url)
        if parsed.scheme != "https":
            return f"non-https URL: {parsed.scheme!r}"
        hostname = (parsed.hostname or "").lower()
        if not hostname:
            return "missing hostname"
        # Literal IP — re-check privacy directly.
        try:
            addr = ipaddress.ip_address(hostname)
            if _is_private_addr(addr):
                return f"literal IP {hostname} is private"
            return None
        except ValueError:
            pass
        try:
            ips = _resolve(hostname)
        except OSError as exc:
            return f"DNS resolution failed: {exc}"
        for ip in ips:
            if _is_private_ip(ip):
                return f"hostname {hostname} now resolves to private address {ip}"
        return None

    @staticmethod
    def _deliver_with_retry(
        url: str,
        headers: dict,
        body: str,
        event_type: str,
    ) -> dict:
        """Attempt delivery up to MAX_ATTEMPTS times with exponential backoff.

        Returns a dict with ``attempts``, ``status``, ``status_code``, ``error``.
        Never raises — webhook failures must not block the permit workflow.
        """
        last: dict = {"status": "failed", "status_code": 0, "error": "no attempts"}
        attempts = 0
        for i in range(MAX_ATTEMPTS):
            attempts += 1
            last = _attempt_delivery(url, headers, body)
            if last["status"] == "delivered":
                break
            if i < MAX_ATTEMPTS - 1:
                _sleep(_BACKOFF_SECONDS[i])

        if last["status"] != "delivered":
            logger.warning(
                "ortus.webhook.failed url=%s event=%s attempts=%d status_code=%s error=%s",
                url, event_type, attempts,
                last.get("status_code"), last.get("error"),
            )

        return {
            "attempts": attempts,
            "status": last["status"],
            "status_code": last.get("status_code", 0),
            "error": last.get("error"),
        }

    def reset(self) -> None:
        """Clear every subscription — for testing."""
        self._subscriptions.clear()


# Module-level singleton for route integration.
_dispatcher: Optional[WebhookDispatcher] = None


def get_dispatcher() -> WebhookDispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = WebhookDispatcher()
    return _dispatcher
