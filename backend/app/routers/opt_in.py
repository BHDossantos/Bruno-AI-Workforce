"""Public quote request with OPTIONAL SMS consent — A2P 10DLC consent capture.

A single public (no-auth) endpoint behind the website quote / opt-in form. Texting
consent is optional (carriers reject forms where SMS consent is required to submit,
Twilio error 30923): the request goes through either way. Only when the visitor
ticks the separate, unticked SMS box does it record a proof-of-consent row (who,
number, the server's copy of the wording they agreed to and its version id, time,
IP). Every request also drops the person into the CRM as a hand-added contact so
the owner can follow up; the contact is marked opted_in only if they ticked the box. It NEVER triggers an automated text or call — outreach only happens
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
    """Record a public quote request; record SMS consent only if the box was ticked."""
    if body.company_website:  # honeypot tripped — silently accept, store nothing
        return {"ok": True}
    name = body.name.strip()
    phone = body.phone.strip()
    if not name or not phone:
        raise HTTPException(400, "Name and phone are required.")
    email = (body.email or "").strip() or None
    message = (body.message or "").strip() or None
    if body.consent:
        # A form cached from before versioning sends no version; it showed the current
        # wording. An unknown version means the page is out of step with the server, so
        # don't record consent to wording we can't vouch for.
        version = body.consent_version or CURRENT_CONSENT_VERSION
        if version not in CONSENT_WORDING:
            raise HTTPException(400, "This form is out of date. Please reload the page and try again.")
        # The real client IP: the backend runs uvicorn with --proxy-headers behind
        # Render's proxy, so this is the visitor's address, not the proxy's.
        ip = (request.client.host if request.client else None)
        db.add(SmsOptIn(
            name=name, phone=phone, email=email, message=message,
            consent=True,
            consent_text=CONSENT_WORDING[version],
            consent_version=version,
            source="web_opt_in_form", ip=ip))
    # Also surface them in the CRM as a hand-added contact (no auto-outreach). The
    # request itself is kept here, so it is visible whether or not they opted in.
    notes = ("Opted in to texts via the public form." if body.consent
             else "Requested contact via the public form. Did NOT opt in to texts: call or email only.")
    if message:
        notes += f" Request: {message}"
    try:
        db.add(ManualContact(name=name, phone=phone, email=email,
                             kind="lead", status="opted_in" if body.consent else "new",
                             notes=notes))
    except Exception:  # contact mirror is best-effort
        pass
    db.commit()
    if not body.consent:
        return {"ok": True, "sms_consent": False,
                "message": "Thanks, we got your request. We'll call or email you; we won't text you."}
    return {"ok": True, "sms_consent": True,
            "message": "Thanks, we got your request. We'll be in touch by text or call."}
