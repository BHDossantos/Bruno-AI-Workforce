"""Daily lead intake API.

``POST /intake/leads`` is called by the daily feed with ``X-Cron-Token`` and only
stages leads. Listing needs a signed-in user; releasing staged leads into
outreach is admin-only, because that is the step that starts emailing them.
"""
import uuid

from fastapi import APIRouter, Body, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import lead_intake
from ..database import get_db
from ..lead_intake_models import LeadIntake
from ..security import require_role
from .cron import _auth as _cron_auth

router = APIRouter(prefix="/intake", tags=["intake"])


@router.post("/leads")
def push_leads(payload: dict = Body(...), x_cron_token: str | None = Header(default=None),
               db: Session = Depends(get_db)):
    """Stage a batch: ``{"source": "...", "leads": [{business, source_type, name,
    company, email, phone, address, website, category, notes, source_url,
    external_id, segment, do_not_contact}]}``. Never sends anything."""
    _cron_auth(x_cron_token)
    leads = payload.get("leads")
    if not isinstance(leads, list):
        raise HTTPException(status_code=422, detail="Body needs a 'leads' list")
    try:
        return lead_intake.stage(db, leads, source=payload.get("source"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/leads/summary")
def intake_summary(db: Session = Depends(get_db),
                   _=Depends(require_role("admin", "operator", "viewer"))):
    return lead_intake.summary(db)


@router.get("/leads")
def list_leads(business: str | None = None, status: str | None = "staged", limit: int = 200,
               db: Session = Depends(get_db),
               _=Depends(require_role("admin", "operator", "viewer"))):
    q = db.query(LeadIntake)
    if business:
        q = q.filter(LeadIntake.business == business)
    if status:
        q = q.filter(LeadIntake.status == status)
    rows = q.order_by(LeadIntake.created_at.desc()).limit(max(1, min(limit, 1000))).all()
    return [{
        "id": str(r.id), "business": r.business, "status": r.status, "status_reason": r.status_reason,
        "name": r.name, "company": r.company, "title": r.title, "email": r.email, "phone": r.phone,
        "address": r.address, "website": r.website, "category": r.category, "segment": r.segment,
        "source": r.source, "source_type": r.source_type, "source_url": r.source_url,
        "do_not_contact": r.do_not_contact, "created_at": r.created_at,
    } for r in rows]


class ReleaseIn(BaseModel):
    business: str
    ids: list[uuid.UUID] | None = None
    limit: int = Field(default=50, ge=1, le=lead_intake.MAX_BATCH)
    include_phone: bool = False


@router.post("/leads/release")
def release_leads(body: ReleaseIn, db: Session = Depends(get_db), _=Depends(require_role("admin"))):
    """Hand staged leads to the business's outreach pipeline (starts outreach)."""
    try:
        return lead_intake.release(db, body.business, ids=body.ids, limit=body.limit,
                                   include_phone=body.include_phone)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
