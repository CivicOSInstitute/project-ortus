"""Tests for src.permits.webhooks.dispatcher."""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from src.permits.webhooks import dispatcher as dispatcher_module
from src.permits.webhooks.dispatcher import (
    MIN_SECRET_LENGTH,
    WebhookDispatcher,
    WebhookSubscription,
    _build_signature,
    _canonical_envelope,
    verify_webhook_signature,
)


# A test secret that meets the MIN_SECRET_LENGTH (32) floor.
STRONG_SECRET = "s" * 40


@pytest.fixture
def dispatcher() -> WebhookDispatcher:
    return WebhookDispatcher()


@pytest.fixture(autouse=True)
def _no_sleep_no_dns(monkeypatch):
    """Collapse retry backoff and stub DNS so tests don't touch the network.

    Individual tests that need different DNS behavior (rebind, failure, etc.)
    re-monkeypatch ``_resolve`` after this fixture runs.
    """
    monkeypatch.setattr(dispatcher_module, "_sleep", lambda s: None)
    monkeypatch.setattr(dispatcher_module, "_resolve", lambda host: ["93.184.216.34"])


# ---------------------------------------------------------------------------
# Registry basics
# ---------------------------------------------------------------------------

def test_subscribe_and_list(dispatcher):
    sub = dispatcher.subscribe(
        municipality_id="springfield-il",
        url="https://api.example.com/webhook",
        events=["decision"],
        secret=STRONG_SECRET,
    )
    assert isinstance(sub, WebhookSubscription)
    subs = dispatcher.get_subscriptions("springfield-il")
    assert len(subs) == 1
    assert subs[0].url == "https://api.example.com/webhook"
    assert subs[0].is_active is True


def test_unsubscribe(dispatcher):
    dispatcher.subscribe(
        "springfield-il",
        "https://api.example.com/webhook",
        ["decision"],
        STRONG_SECRET,
    )
    removed = dispatcher.unsubscribe("springfield-il", "https://api.example.com/webhook")
    assert removed is True
    assert dispatcher.get_subscriptions("springfield-il") == []


def test_dispatch_matches_event_type(dispatcher, monkeypatch):
    # Short-circuit actual HTTP so the match-routing test doesn't network.
    monkeypatch.setattr(
        dispatcher_module, "_attempt_delivery",
        lambda *a, **kw: {"status": "delivered", "status_code": 200},
    )
    dispatcher.subscribe(
        "springfield-il",
        "https://api.example.com/webhook",
        ["decision"],
        STRONG_SECRET,
    )
    decision_records = dispatcher.dispatch(
        "springfield-il", "decision", {"case_id": "c-1"},
    )
    assert len(decision_records) == 1

    status_records = dispatcher.dispatch(
        "springfield-il", "status_change", {"case_id": "c-1"},
    )
    assert status_records == []


def test_dispatch_inactive_subscription_skipped(dispatcher):
    sub = dispatcher.subscribe(
        "springfield-il",
        "https://api.example.com/webhook",
        ["decision"],
        STRONG_SECRET,
    )
    sub.is_active = False
    records = dispatcher.dispatch("springfield-il", "decision", {"x": 1})
    assert records == []


# ---------------------------------------------------------------------------
# URL validation (SSRF)
# ---------------------------------------------------------------------------

def test_url_validation_rejects_localhost(dispatcher):
    with pytest.raises(ValueError):
        dispatcher.subscribe(
            "springfield-il",
            "https://localhost:8080/webhook",
            ["decision"],
            STRONG_SECRET,
        )


def test_url_validation_rejects_private_ip(dispatcher):
    with pytest.raises(ValueError):
        dispatcher.subscribe(
            "springfield-il",
            "https://10.0.0.1/webhook",
            ["decision"],
            STRONG_SECRET,
        )


def test_url_validation_accepts_public(dispatcher, monkeypatch):
    # Inject a deterministic DNS answer so the test doesn't depend on
    # the environment being online.
    monkeypatch.setattr(
        dispatcher_module, "_resolve",
        lambda host: ["93.184.216.34"],
    )
    sub = dispatcher.subscribe(
        "springfield-il",
        "https://api.seeclickfix.com/webhook",
        ["decision"],
        STRONG_SECRET,
    )
    assert sub.url == "https://api.seeclickfix.com/webhook"


def test_ssrf_url_rejected(dispatcher):
    with pytest.raises(ValueError):
        dispatcher.subscribe(
            "springfield-il",
            "https://169.254.169.254/latest/meta-data/",
            ["decision"],
            STRONG_SECRET,
        )


def test_https_only(dispatcher):
    with pytest.raises(ValueError, match="https"):
        dispatcher.subscribe(
            "springfield-il",
            "http://api.example.com/webhook",
            ["decision"],
            STRONG_SECRET,
        )


def test_numeric_decimal_ip_rejected(dispatcher):
    # 2130706433 == 127.0.0.1
    with pytest.raises(ValueError, match="numeric IP encoding"):
        dispatcher.subscribe(
            "springfield-il",
            "https://2130706433/webhook",
            ["decision"],
            STRONG_SECRET,
        )


def test_numeric_octal_ip_rejected(dispatcher):
    # 0177.0.0.1 is an octal-padded encoding of 127.0.0.1
    with pytest.raises(ValueError, match="numeric IP encoding"):
        dispatcher.subscribe(
            "springfield-il",
            "https://0177.0.0.1/webhook",
            ["decision"],
            STRONG_SECRET,
        )


def test_ipv6_loopback_rejected(dispatcher):
    with pytest.raises(ValueError, match="private/internal"):
        dispatcher.subscribe(
            "springfield-il",
            "https://[::1]/webhook",
            ["decision"],
            STRONG_SECRET,
        )


def test_ipv6_mapped_ipv4_loopback_rejected(dispatcher):
    with pytest.raises(ValueError, match="private/internal"):
        dispatcher.subscribe(
            "springfield-il",
            "https://[::ffff:127.0.0.1]/webhook",
            ["decision"],
            STRONG_SECRET,
        )


def test_dns_rebind_rejected_at_subscribe(dispatcher, monkeypatch):
    monkeypatch.setattr(dispatcher_module, "_resolve", lambda host: ["127.0.0.1"])
    with pytest.raises(ValueError, match="private/internal"):
        dispatcher.subscribe(
            "springfield-il",
            "https://evil-but-innocent-looking.example/webhook",
            ["decision"],
            STRONG_SECRET,
        )


def test_dns_resolution_failure_rejects_at_subscribe(dispatcher, monkeypatch):
    def _boom(host):
        raise OSError("NXDOMAIN")
    monkeypatch.setattr(dispatcher_module, "_resolve", _boom)
    with pytest.raises(ValueError, match="could not be resolved"):
        dispatcher.subscribe(
            "springfield-il",
            "https://nowhere.invalid/webhook",
            ["decision"],
            STRONG_SECRET,
        )


def test_dns_rebind_skipped_at_dispatch(dispatcher, monkeypatch):
    # Pass subscribe with a public answer.
    monkeypatch.setattr(dispatcher_module, "_resolve", lambda host: ["93.184.216.34"])
    dispatcher.subscribe(
        "springfield-il",
        "https://rebinder.example/webhook",
        ["decision"],
        STRONG_SECRET,
    )
    # Then flip DNS to a private answer at dispatch time.
    monkeypatch.setattr(dispatcher_module, "_resolve", lambda host: ["10.0.0.5"])
    posted = []
    monkeypatch.setattr(
        dispatcher_module, "_attempt_delivery",
        lambda *a, **kw: posted.append(a) or {"status": "delivered", "status_code": 200},
    )
    records = dispatcher.dispatch("springfield-il", "decision", {"x": 1})
    assert len(records) == 1
    assert records[0]["status"] == "skipped"
    assert "private address" in (records[0]["last_error"] or "")
    assert posted == []  # no HTTP attempt must have been made


# ---------------------------------------------------------------------------
# Secret policy
# ---------------------------------------------------------------------------

def test_secret_too_short_rejected(dispatcher):
    with pytest.raises(ValueError, match=str(MIN_SECRET_LENGTH)):
        dispatcher.subscribe(
            "springfield-il",
            "https://api.example.com/webhook",
            ["decision"],
            "abc",
        )


def test_default_secret_generated(dispatcher):
    sub = dispatcher.subscribe(
        "springfield-il",
        "https://api.example.com/webhook",
        ["decision"],
        secret=None,
    )
    assert sub.secret  # generated
    assert len(sub.secret) >= MIN_SECRET_LENGTH
    # Two successive default-generated secrets must differ (CSPRNG, not static).
    sub2 = dispatcher.subscribe(
        "springfield-il",
        "https://api.example.com/webhook2",
        ["decision"],
        secret=None,
    )
    assert sub.secret != sub2.secret


# ---------------------------------------------------------------------------
# Signing & verification
# ---------------------------------------------------------------------------

def test_signature_signs_full_envelope():
    envelope = {
        "event": "decision",
        "municipality_id": "springfield-il",
        "timestamp": "2026-04-18T12:00:00+00:00",
        "version": "v1",
        "data": {"case_id": "c-1", "decision": "approved"},
    }
    sig_header = _build_signature(STRONG_SECRET, envelope)
    canonical = _canonical_envelope(envelope)

    assert sig_header.startswith(f"t={envelope['timestamp']},v1=")
    assert verify_webhook_signature(STRONG_SECRET, sig_header, canonical) is True


def test_signature_rejects_tampered_payload():
    envelope = {
        "event": "decision",
        "municipality_id": "springfield-il",
        "timestamp": "2026-04-18T12:00:00+00:00",
        "version": "v1",
        "data": {"case_id": "c-1", "decision": "approved"},
    }
    sig_header = _build_signature(STRONG_SECRET, envelope)
    canonical = _canonical_envelope(envelope)
    tampered = canonical.replace("approved", "deniedX", 1)
    assert verify_webhook_signature(STRONG_SECRET, sig_header, tampered) is False


def test_signature_rejects_wrong_secret():
    envelope = {
        "event": "decision",
        "municipality_id": "springfield-il",
        "timestamp": "2026-04-18T12:00:00+00:00",
        "version": "v1",
        "data": {"x": 1},
    }
    sig_header = _build_signature(STRONG_SECRET, envelope)
    canonical = _canonical_envelope(envelope)
    assert verify_webhook_signature("z" * 40, sig_header, canonical) is False


def test_verify_rejects_malformed_header():
    assert verify_webhook_signature(STRONG_SECRET, "", "body") is False
    assert verify_webhook_signature(STRONG_SECRET, "nope", "body") is False
    assert verify_webhook_signature(STRONG_SECRET, "t=1", "body") is False
    assert verify_webhook_signature(STRONG_SECRET, "v1=abc", "body") is False


def test_dispatch_record_carries_canonical_and_signature(dispatcher, monkeypatch):
    monkeypatch.setattr(
        dispatcher_module, "_attempt_delivery",
        lambda *a, **kw: {"status": "delivered", "status_code": 200},
    )
    dispatcher.subscribe(
        "springfield-il",
        "https://api.example.com/webhook",
        ["decision"],
        STRONG_SECRET,
    )
    data = {"case_id": "c-123", "decision": "approved"}
    records = dispatcher.dispatch("springfield-il", "decision", data)
    assert len(records) == 1

    rec = records[0]
    # Signature verifies against the recorded canonical body.
    assert verify_webhook_signature(STRONG_SECRET, rec["signature"], rec["payload"]) is True
    # Envelope fields are actually in the canonical body.
    envelope = json.loads(rec["payload"])
    assert envelope["event"] == "decision"
    assert envelope["municipality_id"] == "springfield-il"
    assert envelope["version"] == "v1"
    assert envelope["data"] == data


# ---------------------------------------------------------------------------
# HTTP delivery, retry, error-swallowing
# ---------------------------------------------------------------------------

def _make_fake_response(status_code: int):
    class _Resp:
        def __enter__(self_inner):
            return self_inner
        def __exit__(self_inner, *a):
            return False
        def getcode(self_inner):
            return status_code
    return _Resp()


def test_delivery_makes_http_post(dispatcher, monkeypatch):
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append({
            "url": req.full_url,
            "method": req.get_method(),
            "data": req.data,
            "headers": dict(req.header_items()),
            "timeout": timeout,
        })
        return _make_fake_response(200)

    monkeypatch.setattr(dispatcher_module._opener, "open", fake_urlopen)

    dispatcher.subscribe(
        "springfield-il",
        "https://api.example.com/webhook",
        ["decision"],
        STRONG_SECRET,
    )
    records = dispatcher.dispatch("springfield-il", "decision", {"case_id": "c-1"})

    assert len(calls) == 1
    assert calls[0]["url"] == "https://api.example.com/webhook"
    assert calls[0]["method"] == "POST"
    # Body must be the exact canonical JSON bytes that were signed.
    assert calls[0]["data"] == records[0]["payload"].encode("utf-8")
    headers = {k.lower(): v for k, v in calls[0]["headers"].items()}
    assert headers["x-ortus-signature"] == records[0]["signature"]
    assert headers["x-ortus-event"] == "decision"
    assert "x-ortus-timestamp" in headers
    assert headers["content-type"] == "application/json"
    assert records[0]["status"] == "delivered"
    assert records[0]["attempts"] == 1


def test_delivery_retries_on_failure(dispatcher, monkeypatch):
    attempts = {"n": 0}

    def fake_urlopen(req, timeout=None):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise dispatcher_module.URLError("connection refused")
        return _make_fake_response(200)

    monkeypatch.setattr(dispatcher_module._opener, "open", fake_urlopen)

    dispatcher.subscribe(
        "springfield-il",
        "https://api.example.com/webhook",
        ["decision"],
        STRONG_SECRET,
    )
    records = dispatcher.dispatch("springfield-il", "decision", {"case_id": "c-1"})
    assert attempts["n"] == 3
    assert records[0]["attempts"] == 3
    assert records[0]["status"] == "delivered"


def test_delivery_logs_but_doesnt_raise_on_total_failure(dispatcher, monkeypatch, caplog):
    def fake_urlopen(req, timeout=None):
        raise dispatcher_module.URLError("unreachable")

    monkeypatch.setattr(dispatcher_module._opener, "open", fake_urlopen)
    dispatcher.subscribe(
        "springfield-il",
        "https://api.example.com/webhook",
        ["decision"],
        STRONG_SECRET,
    )
    with caplog.at_level("WARNING"):
        # Must not raise even though every attempt fails.
        records = dispatcher.dispatch("springfield-il", "decision", {"case_id": "c-1"})
    assert records[0]["status"] == "failed"
    assert records[0]["attempts"] == 3
    # A warning log entry names the event/url so oncall can grep for it.
    assert any("ortus.webhook.failed" in r.getMessage() for r in caplog.records)


def test_delivery_http_error_bubbles_status_code(dispatcher, monkeypatch):
    def fake_urlopen(req, timeout=None):
        raise dispatcher_module.HTTPError(
            req.full_url, 503, "Service Unavailable", hdrs=None, fp=None,
        )
    monkeypatch.setattr(dispatcher_module._opener, "open", fake_urlopen)
    dispatcher.subscribe(
        "springfield-il",
        "https://api.example.com/webhook",
        ["decision"],
        STRONG_SECRET,
    )
    records = dispatcher.dispatch("springfield-il", "decision", {"case_id": "c-1"})
    assert records[0]["status"] == "failed"
    assert records[0]["last_status_code"] == 503


def test_webhook_redirect_blocked(dispatcher, monkeypatch, caplog):
    """P2.2-F1: a 302 redirect must fail (not follow) and log the target URL.

    Without this guard, an attacker could register a public URL whose
    endpoint redirects to an internal resource (169.254.169.254, etc.),
    bypassing the subscribe- and dispatch-time IP checks.
    """
    redirect_target = "http://169.254.169.254/latest/meta-data/"
    followed_urls: list[str] = []

    def fake_urlopen(req, timeout=None):
        # Simulate a 302 exactly the way urllib's HTTPRedirectHandler would
        # invoke our NoRedirectHandler — deliver the HTTPError to it and
        # observe the result.
        followed_urls.append(req.full_url)
        # Fabricate minimal headers containing a Location.
        import email.message
        hdrs = email.message.Message()
        hdrs["Location"] = redirect_target
        handler = dispatcher_module._NoRedirectHandler()
        handler.http_error_302(req, None, 302, "Found", hdrs)

    # Install at the opener level — the real NoRedirectHandler is exercised
    # by invoking http_error_302 directly above, which is what the opener
    # would have done had it received a real 302. We still need to
    # short-circuit the actual network, so route opener.open to fake_urlopen.
    monkeypatch.setattr(dispatcher_module._opener, "open", fake_urlopen)

    dispatcher.subscribe(
        "springfield-il",
        "https://api.example.com/webhook",
        ["decision"],
        STRONG_SECRET,
    )
    with caplog.at_level("WARNING"):
        records = dispatcher.dispatch(
            "springfield-il", "decision", {"case_id": "c-1"},
        )

    # Only the original URL was contacted — no redirect was followed.
    assert followed_urls == [
        "https://api.example.com/webhook",
        "https://api.example.com/webhook",
        "https://api.example.com/webhook",
    ]
    assert records[0]["status"] == "failed"
    # Every attempt bubbled a 302 with the blocked-redirect error message.
    assert records[0]["last_status_code"] == 302
    assert "refused redirect" in (records[0]["last_error"] or "")
    # The target URL is visible in the warning log stream.
    assert any(
        "redirect_blocked" in r.getMessage() and redirect_target in r.getMessage()
        for r in caplog.records
    )


# ---------------------------------------------------------------------------
# Workflow integration
# ---------------------------------------------------------------------------

def test_webhook_fired_on_workflow_transition(dispatcher, monkeypatch):
    """End-to-end: approve() must trigger a ``decision`` dispatch and its
    failure must not surface to the caller.
    """
    from src.permits.models.permit import (
        ApplicantInfo, PermitApplication, PermitDetails, PermitStatus,
        PermitType, PropertyInfo,
    )
    from src.permits.webhooks import dispatcher as dispatcher_module_ws
    from src.permits.workflow.engine import PermitWorkflow

    # Replace the module-level singleton with our test dispatcher so the
    # engine's get_dispatcher() returns the instance whose delivery we mock.
    dispatcher_module_ws._dispatcher = dispatcher

    dispatched: list[tuple[str, dict]] = []

    def fake_attempt(url, headers, body, timeout=dispatcher_module_ws.DEFAULT_TIMEOUT):
        dispatched.append((headers.get(dispatcher_module_ws.WebhookDispatcher.EVENT_HEADER), json.loads(body)))
        return {"status": "delivered", "status_code": 200}

    monkeypatch.setattr(dispatcher_module_ws, "_attempt_delivery", fake_attempt)

    dispatcher.subscribe(
        "springfield-il",
        "https://api.example.com/webhook",
        ["status_change", "decision"],
        STRONG_SECRET,
    )

    app = PermitApplication(
        case_id="c-1",
        permit_type=PermitType.FENCE,
        status=PermitStatus.NEW,
        applicant=ApplicantInfo(
            applicant_id="a-1", full_name="Test", address="1 Main St",
            email="t@example.com",
        ),
        property=PropertyInfo(parcel_id="p-1", address="1 Main St"),
        details=PermitDetails(permit_type=PermitType.FENCE, description="Test fence"),
        municipality_id="springfield-il",
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )

    app = PermitWorkflow.submit_for_review(app, actor="a-1")
    app = PermitWorkflow.approve(app, staff_id="staff-1", rationale="compliant")

    events = [e for e, _ in dispatched]
    # transition to IN_REVIEW, transition to APPROVED, plus decision event.
    assert "status_change" in events
    assert "decision" in events
    # The decision envelope carries the permit decision data.
    decision_payload = next(d for e, d in dispatched if e == "decision")
    assert decision_payload["event"] == "decision"
    assert decision_payload["data"]["decision"] == "approved"

    # Cleanup: reset the shared singleton so other tests aren't poisoned.
    dispatcher_module_ws._dispatcher = None


def test_workflow_survives_webhook_failure(dispatcher, monkeypatch):
    """If the dispatcher raises unexpectedly, the workflow must still return."""
    from src.permits.models.permit import (
        ApplicantInfo, PermitApplication, PermitDetails, PermitStatus,
        PermitType, PropertyInfo,
    )
    from src.permits.webhooks import dispatcher as dispatcher_module_ws
    from src.permits.workflow.engine import PermitWorkflow

    class Broken:
        def dispatch(self, *a, **kw):
            raise RuntimeError("simulated webhook explosion")

    monkeypatch.setattr(
        dispatcher_module_ws, "get_dispatcher", lambda: Broken(),
    )

    app = PermitApplication(
        case_id="c-2",
        permit_type=PermitType.FENCE,
        status=PermitStatus.NEW,
        applicant=ApplicantInfo(applicant_id="a-1", full_name="Test", address="1 Main St", email="t@example.com"),
        property=PropertyInfo(parcel_id="p-1", address="1 Main St"),
        details=PermitDetails(permit_type=PermitType.FENCE, description="Test fence"),
        municipality_id="springfield-il",
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )

    # Must not raise despite the dispatcher blowing up.
    moved = PermitWorkflow.submit_for_review(app, actor="a-1")
    assert moved.status == PermitStatus.IN_REVIEW
