"""Public SMS opt-in — the consent capture carriers require for A2P 10DLC.

A single public (no-auth) endpoint behind the website opt-in form. It records a
proof-of-consent row (who, number, the server's copy of the wording they agreed to
and its version id, time, IP)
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

# The consent wording shown on the public opt-in form, by version. The stored
# proof-of-consent uses THIS copy (and its version id), never text sent by the
# browser, which anyone could alter. When the form's wording changes, add a new
# version here (keep the old ones for existing records) and send it from the form;
# tests/test_opt_in_consent.py checks the form and this table agree.
CONSENT_WORDING: dict[str, str] = {
    "thrust-customer-care-v1": (
        "I agree to receive account and customer-care text messages from Thrust Insurance at the number I provided. "
        "Message frequency varies. Message and data rates may apply. Reply STOP to opt out, HELP for help. "
        "Consent is not a condition of any purchase."
    ),
}
CURRENT_CONSENT_VERSION = "thrust-customer-care-v1"


class OptInIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    phone: str = Field(min_length=7, max_length=32)
    email: str | None = Field(default=None, max_length=200)
    message: str | None = Field(default=None, max_length=1000)
    consent: bool = False
    consent_text: str | None = Field(default=None, max_length=1000)  # ignored; see CONSENT_WORDING
    consent_version: str | None = Field(default=None, max_length=100)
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
    # A form cached from before versioning sends no version; it showed the current
    # wording. An unknown version means the page is out of step with the server, so
    # don't record consent to wording we can't vouch for.
    version = body.consent_version or CURRENT_CONSENT_VERSION
    if version not in CONSENT_WORDING:
        raise HTTPException(400, "This form is out of date. Please reload the page and try again.")
    # The real client IP: the backend runs uvicorn with --proxy-headers behind
    # Render's proxy, so this is the visitor's address, not the proxy's.
    ip = (request.client.host if request.client else None)
    row = SmsOptIn(
        name=name, phone=phone,
        email=(body.email or "").strip() or None,
        message=(body.message or "").strip() or None,
        consent=True,
        consent_text=CONSENT_WORDING[version],
        consent_version=version,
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
