"""Connect Gmail + lead-data sources from inside the app.

The email engine and lead providers read from settings (env vars). This lets the
user connect them at runtime instead — credentials are stored server-side and
applied immediately. Secrets are write-only: the status endpoint returns only
whether each is configured, never the secret itself.
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import runtime_config
from ..database import get_db
from ..security import require_role

router = APIRouter(prefix="/setup", tags=["setup"])


@router.get("")
def get_status(db: Session = Depends(get_db),
              _=Depends(require_role("admin", "operator", "viewer"))):
    """What's connected — booleans + non-secret addresses only."""
    return runtime_config.status(db)


@router.get("/mailbox-health")
def mailbox_health(db: Session = Depends(get_db),
                   _=Depends(require_role("admin", "operator", "viewer"))):
    """Is each mailbox ACTUALLY able to send right now? Does a real auth check
    (no email sent) per account, plus today's sent-count vs the daily cap, so you
    can confirm outreach will go out — not just that a key is saved."""
    runtime_config.apply_to_settings(db)  # use the latest connected creds
    from .. import outreach
    from ..config import settings
    from ..integrations import gmail, resend
    accounts = [("personal", "Personal Gmail"), ("insurance", "Insurance mailbox (primary)"),
                ("insurance_backup", "Insurance mailbox #2 (backup)"),
                ("bnb", "BnB Global mailbox"), ("savorymind", "SavoryMind mailbox")]
    out = []
    # Resend (if connected) is the actual sender — show its health first.
    if resend.has_key():
        configured = resend.is_configured()
        cap = int(settings.gmail_daily_send_cap)
        sent = int(outreach.sent_today_count(db, "personal"))
        out.append({
            "account": "resend", "label": "Resend (delivery)",
            "configured": configured,
            "can_send": configured,
            "method": "resend", "address": resend.from_for("insurance") or None,
            "reason": (None if configured else "Add a verified sender email"),
            "sent_today": sent,
            "daily_cap": cap,
            "remaining_today": max(0, cap - sent),
        })
    for key, label in accounts:
        v = gmail.verify(key)
        sent_today = outreach.sent_today_count(db, key)
        cap = outreach.effective_cap(db, key)
        out.append({
            "account": key, "label": label,
            "configured": gmail.is_configured(key),
            "can_send": bool(v.get("ok")), "method": v.get("method"),
            "address": v.get("address"), "reason": v.get("reason"),
            "sent_today": int(sent_today), "daily_cap": int(cap),
            "remaining_today": max(0, int(cap) - int(sent_today)),
        })
    # Show the EFFECTIVE mode (an invalid value like "15" is treated as "send").
    _m = (settings.gmail_outbound_mode or "send").strip().lower()
    effective_mode = _m if _m in ("send", "send_on_approve", "draft") else "send"
    return {"outbound_mode": effective_mode, "accounts": out}


@router.post("")
def save(body: dict = Body(...), db: Session = Depends(get_db),
         _=Depends(require_role("admin", "operator"))):
    """Save any provided credentials (blank/None fields are ignored).

    The body is a free-form {field: value} map validated against the single source
    of truth — ``runtime_config.FIELDS`` (``save`` rejects unknown fields). This
    replaced a hand-maintained pydantic allowlist that silently dropped any newer
    field (Resend, Plivo, …) that hadn't been mirrored into it — so a connected key
    looked saved but never persisted."""
    # Reject the whole save (nothing persisted) if a value is clearly wrong, with a
    # message that says why — e.g. a password pasted into the OpenAI key field.
    for field, value in (body or {}).items():
        if isinstance(value, str) and value.strip() != "":
            problem = runtime_config.validate(field, value)
            if problem:
                raise HTTPException(status_code=400, detail=problem)
    saved = []
    # The business number goes first: saving it clears the per-channel overrides,
    # so an override typed in the SAME save still lands after it.
    items = sorted((body or {}).items(), key=lambda kv: kv[0] != "business_phone")
    for field, value in items:
        if isinstance(value, str) and value.strip() != "":
            if runtime_config.save(db, field, value):
                saved.append(field)
    return {"ok": True, "saved": saved, "status": runtime_config.status(db)}
