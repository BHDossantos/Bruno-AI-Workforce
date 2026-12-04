"""`/sms/mark-consent` — the compliant bridge that lets a cold-list lead be texted
only after a human logs their positive consent (e.g. captured verbally on a call)."""
import pytest

from .conftest import requires_db


@requires_db
def test_mark_consent_records_proof_and_can_send(client, auth_headers, monkeypatch):
    from app.integrations import sms as sms_int
    from app.database import SessionLocal
    from app.models import SmsOptIn

    sent = {}

    def fake_send(to, body, account="personal"):
        sent.update(to=to, body=body, account=account)
        return ("SM123", None)

    monkeypatch.setattr(sms_int, "send_with_error", fake_send)

    resp = client.post("/sms/mark-consent", headers=auth_headers, json={
        "phone": "(617) 555-0142", "name": "Trucker Joe",
        "source": "verbal_call", "send": "Hi Joe, here's that quote link you asked for."})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"] and data["sent"] and data["sent_sid"] == "SM123"
    # Normalized to E.164 on the way out.
    assert data["phone"] == "+16175550142" and sent["to"] == "+16175550142"

    db = SessionLocal()
    try:
        row = db.query(SmsOptIn).filter(SmsOptIn.phone == "+16175550142").first()
        assert row is not None and row.consent is True
        assert row.source == "verbal_call" and row.consent_text  # audit wording stored
    finally:
        db.close()


@requires_db
def test_mark_consent_refuses_opted_out_number(client, auth_headers, monkeypatch):
    from app.routers import sms as sms_router
    monkeypatch.setattr(sms_router.sms_engine, "is_opted_out", lambda db, phone: True)
    # Must not even attempt a send for a STOP'd number.
    monkeypatch.setattr(sms_router.sms, "send_with_error",
                        lambda *a, **k: pytest.fail("must not text a STOP'd number"))
    resp = client.post("/sms/mark-consent", headers=auth_headers,
                       json={"phone": "+16175550199", "send": "hello"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False and body["consent_id"] is None
