"""Opt-in proof of consent uses the server's wording, and admin sign-in is throttled."""
import re
from pathlib import Path

import pytest

from app import login_throttle
from app.routers import opt_in

from .conftest import requires_db

FORM = Path(__file__).resolve().parents[2] / "frontend" / "app" / "opt-in" / "page.tsx"


def _form_constant(source: str, name: str) -> str:
    match = re.search(rf"const {name} =(.*?);", source, re.S)
    assert match, f"{name} not found in the opt-in form"
    return "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', match.group(1)))


@pytest.mark.skipif(not FORM.exists(), reason="frontend not checked out")
def test_form_wording_matches_a_server_version():
    source = FORM.read_text(encoding="utf-8")
    version = _form_constant(source, "CONSENT_VERSION")
    assert version in opt_in.CONSENT_WORDING, "add the form's consent version to CONSENT_WORDING"
    assert _form_constant(source, "CONSENT_TEXT") == opt_in.CONSENT_WORDING[version]


@requires_db
def test_opt_in_stores_server_wording_not_browser_text(client):
    from app.database import SessionLocal
    from app.models import SmsOptIn

    phone = "+16175550177"
    resp = client.post("/opt-in", json={
        "name": "Consent Test", "phone": phone, "consent": True,
        "consent_text": "I agree to anything you like", "consent_version": opt_in.CURRENT_CONSENT_VERSION})
    assert resp.status_code == 200, resp.text
    with SessionLocal() as db:
        row = db.query(SmsOptIn).filter(SmsOptIn.phone == phone).order_by(SmsOptIn.created_at.desc()).first()
        assert row.consent_version == opt_in.CURRENT_CONSENT_VERSION
        assert row.consent_text == opt_in.CONSENT_WORDING[opt_in.CURRENT_CONSENT_VERSION]


@requires_db
def test_opt_in_rejects_unknown_wording_version(client):
    resp = client.post("/opt-in", json={"name": "X", "phone": "+16175550178", "consent": True,
                                        "consent_version": "made-up"})
    assert resp.status_code == 400


def test_login_throttle_per_account_and_per_ip():
    login_throttle.reset()
    try:
        t = 1000.0
        for _ in range(login_throttle.MAX_FAILURES_PER_ACCOUNT):
            assert login_throttle.retry_after("198.51.100.1", "admin@example.com", t) == 0
            login_throttle.record_failure("198.51.100.1", "Admin@Example.com", t)
        # Account locked even from a different IP.
        assert login_throttle.retry_after("203.0.113.9", "admin@example.com", t) > 0
        # Same IP spraying other accounts is stopped at the per-IP limit.
        extra = login_throttle.MAX_FAILURES_PER_IP - login_throttle.MAX_FAILURES_PER_ACCOUNT
        for i in range(extra):
            login_throttle.record_failure("198.51.100.1", f"user{i}@example.com", t)
        assert login_throttle.retry_after("198.51.100.1", "someone@example.com", t) > 0
        # Both clear once the window has passed.
        later = t + login_throttle.WINDOW_SECONDS + 1
        assert login_throttle.retry_after("198.51.100.1", "admin@example.com", later) == 0
    finally:
        login_throttle.reset()


@requires_db
def test_login_endpoint_returns_429_after_repeated_failures(client):
    login_throttle.reset()
    try:
        bad = {"username": "nobody@example.com", "password": "wrong-password"}
        for _ in range(login_throttle.MAX_FAILURES_PER_ACCOUNT):
            assert client.post("/auth/token", data=bad).status_code == 401
        resp = client.post("/auth/token", data=bad)
        assert resp.status_code == 429 and int(resp.headers["Retry-After"]) > 0
    finally:
        login_throttle.reset()


@pytest.mark.skipif(not FORM.exists(), reason="frontend not checked out")
def test_form_sms_consent_is_optional_and_unticked():
    """Twilio error 30923: texting consent can't be required to submit the form."""
    source = FORM.read_text(encoding="utf-8")
    assert "useState(false)" in source, "the SMS box must start unticked"
    assert "if (!consent)" not in source, "the form must submit without the SMS box ticked"
    assert "By submitting you agree" not in source, "don't bundle SMS consent with accepting the Terms"


@requires_db
def test_opt_in_without_sms_consent_saves_request_but_no_consent(client):
    from app.database import SessionLocal
    from app.models import ManualContact, SmsOptIn

    phone = "+16175550179"
    resp = client.post("/opt-in", json={"name": "No Texts", "phone": phone, "consent": False,
                                        "message": "Auto quote please"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["sms_consent"] is False
    with SessionLocal() as db:
        assert db.query(SmsOptIn).filter(SmsOptIn.phone == phone).count() == 0
        contact = db.query(ManualContact).filter(ManualContact.phone == phone).first()
        assert contact is not None and contact.status != "opted_in"
        assert "Did NOT opt in to texts" in (contact.notes or "")
