"""FOLLOWUPS_PAUSED holds follow-ups and referral asks without consuming anything."""
from unittest.mock import MagicMock, patch

from app import followups, referrals
from app.config import Settings, settings


def test_pause_defaults_off(monkeypatch):
    monkeypatch.delenv("FOLLOWUPS_PAUSED", raising=False)
    assert Settings.model_fields["followups_paused"].default is False


def test_paused_followups_touch_nothing(monkeypatch):
    monkeypatch.setattr(settings, "followups_paused", True)
    db = MagicMock()
    with patch.object(followups.outreach, "dispatch_email") as send:
        result = followups.process_due_followups(db)
    assert result["paused"] is True and result["sent"] == 0
    send.assert_not_called()
    assert db.mock_calls == []


def test_paused_referrals_touch_nothing(monkeypatch):
    monkeypatch.setattr(settings, "followups_paused", True)
    db = MagicMock()
    with patch.object(referrals.outreach, "dispatch_email") as send:
        result = referrals.run(db)
    assert result == {"candidates": 0, "asked": 0, "paused": True}
    send.assert_not_called()
    assert db.mock_calls == []
