"""Public SMS opt-in — the consent capture carriers require for A2P 10DLC.

A single public (no-auth) endpoint behind the website opt-in form. It records a
proof-of-consent row (who, number, the exact wording they agreed to, time, IP)
and also drops the person into the CRM as a hand-added contact so the owner can
follow up. It NEVER triggers an automated text or call — outreach only happens
when a human acts on the contact. Deliberately minimal and self-contained.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import ManualContact, SmsOptIn

router = APIRouter(tags=["opt-in"])


class OptInIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    phone: str = Field(min_length=7, max_length=32)
    email: str | None = Field(default=None, max_length=200)
    message: str | None = Field(default=None, max_length=1000)
    consent: bool = False
    consent_text: str | None = Field(default=None, max_length=1000)
    # Honeypot: real users leave this blank; bots tend to fill every field.
    company_website: str | None = Field(default=None, max_length=200)


@router.post("/opt-in")
def submit_opt_in(body: OptInIn, request: Request, db: Session = Depends(get_db)):
    """Record a direct SMS consent from the public opt-in form."""
    if body.company_website:  # honeypot tripped — silently accept, store nothing
        return {"ok": True}
    if not body.consent:
        raise HTTPException(400, "Consent is required to receive text messages.")
    name = body.name.strip()
    phone = body.phone.strip()
    if not name or not phone:
        raise HTTPException(400, "Name and phone are required.")
    ip = (request.client.host if request.client else None)
    row = SmsOptIn(
        name=name, phone=phone,
        email=(body.email or "").strip() or None,
        message=(body.message or "").strip() or None,
        consent=True,
        consent_text=(body.consent_text or "").strip() or None,
        source="web_opt_in_form", ip=ip)
    db.add(row)
    # Also surface them in the CRM as a hand-added contact (no auto-outreach).
    try:
        db.add(ManualContact(name=name, phone=phone,
                             email=(body.email or "").strip() or None,
                             kind="lead", status="opted_in",
                             notes="Opted in via public SMS consent form."))
    except Exception:  # contact mirror is best-effort; the consent record is what matters
        pass
    db.commit()
    return {"ok": True, "message": "Thanks — you're on the list. We'll be in touch by text or call."}
