"""Inbound-webhook auto-provisioning — the hands-free 'two-way texting' fix.

No network: the carrier Compatibility API (GET list + POST update) is monkeypatched,
so these assert our LOGIC — which numbers get which webhook, idempotency, and that an
already-correct number is left untouched.
"""
import httpx
import pytest


class _Resp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload


@pytest.fixture
def cfg(monkeypatch):
    """Twilio connected, one business number used for both SMS and voice."""
    from app.config import settings
    monkeypatch.setattr(settings, "public_base_url", "https://app.example.com", raising=False)
    monkeypatch.setattr(settings, "twilio_account_sid", "ACxxxxxxxx", raising=False)
    monkeypatch.setattr(settings, "twilio_auth_token", "token", raising=False)
    monkeypatch.setattr(settings, "sms_provider", "twilio", raising=False)
    monkeypatch.setattr(settings, "voice_provider", "twilio", raising=False)
    monkeypatch.setattr(settings, "twilio_from_number", "+18573801011", raising=False)
    monkeypatch.setattr(settings, "twilio_insurance_number", "", raising=False)
    monkeypatch.setattr(settings, "twilio_voice_number", "+18573801011", raising=False)
    monkeypatch.setattr(settings, "signalwire_api_token", "", raising=False)
    return settings


def test_points_unconfigured_number_at_app(cfg, monkeypatch):
    from app.integrations import telco_provisioning as tp

    posted = {}

    def fake_get(url, params=None, auth=None, timeout=None):
        # Carrier owns the number, but its webhooks point at the demo responder.
        return _Resp(payload={"incoming_phone_numbers": [{
            "sid": "PN1", "phone_number": "+18573801011",
            "sms_url": "https://demo.twilio.com/welcome/sms/reply",
            "voice_url": "https://demo.twilio.com/docs/voice.xml",
            "sms_method": "POST", "voice_method": "POST"}]})

    def fake_post(url, data=None, auth=None, timeout=None):
        posted.update(url=url, data=data)
        return _Resp(payload={"sid": "PN1"})

    monkeypatch.setattr(httpx, "get", fake_get)
    monkeypatch.setattr(httpx, "post", fake_post)

    res = tp.ensure_inbound_webhooks()
    assert res["ok"] and res["updated"] == 1
    # Both the inbound SMS and Voice webhooks were set, in ONE update call.
    assert posted["data"]["SmsUrl"] == "https://app.example.com/sms/inbound"
    assert posted["data"]["VoiceUrl"] == "https://app.example.com/calls/twiml/inbound"
    assert "PN1" in posted["url"]


def test_idempotent_when_already_correct(cfg, monkeypatch):
    from app.integrations import telco_provisioning as tp

    def fake_get(url, params=None, auth=None, timeout=None):
        return _Resp(payload={"incoming_phone_numbers": [{
            "sid": "PN1", "phone_number": "+18573801011",
            "sms_url": "https://app.example.com/sms/inbound",
            "voice_url": "https://app.example.com/calls/twiml/inbound",
            "sms_method": "POST", "voice_method": "POST"}]})

    def fail_post(*a, **k):
        pytest.fail("should not re-write an already-correct number")

    monkeypatch.setattr(httpx, "get", fake_get)
    monkeypatch.setattr(httpx, "post", fail_post)

    res = tp.ensure_inbound_webhooks()
    assert res["ok"] and res["updated"] == 0
    assert all(n["status"] == "already_set" for n in res["numbers"])


def test_noops_without_carrier(monkeypatch):
    from app.config import settings
    from app.integrations import telco_provisioning as tp
    monkeypatch.setattr(settings, "public_base_url", "https://app.example.com", raising=False)
    monkeypatch.setattr(settings, "twilio_account_sid", "", raising=False)
    monkeypatch.setattr(settings, "twilio_auth_token", "", raising=False)
    monkeypatch.setattr(settings, "signalwire_api_token", "", raising=False)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: pytest.fail("no carrier → no API call"))
    res = tp.ensure_inbound_webhooks()
    assert res["ok"] and res["updated"] == 0 and res["numbers"] == []
