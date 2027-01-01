"""Daily lead intake — stage leads from the outside world, release them on a yes.

The daily feed (``scripts/lead-feed``) pushes each business's new leads here.
``stage()`` only writes the ``lead_intake`` table: deduped, tagged with business
and source, opt-outs added to the Do-Not-Contact list. Nothing is emailed,
texted or dialed from this table.

``release()`` is the deliberate switch: it hands staged leads to the existing,
paced pipelines (``importer.process_*_csv``), where the normal send cap,
warmup, real-email guard and compliance gate apply. Phones are NOT carried over
unless the caller asks, because any lead with a phone joins the auto-dial list.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import compliance, importer
from .import_phone_key import import_phone_key
from .lead_intake_models import LeadIntake
from .models import Lead, Restaurant

log = logging.getLogger("bruno.lead_intake")

# business key → the pipeline a release hands it to (None = tracked here only;
# Workforce has no sending path for that business yet).
RELEASE_PATH = {
    "insurance": "leads",
    "bnb": "bnb",
    "savorymind": "restaurants",
    "foundation": None,
    "lovera": None,
    "learnnoelia": None,
    "brunod": None,
}
BUSINESSES = tuple(RELEASE_PATH)
SOURCE_TYPES = ("public_business", "opted_in")
MAX_BATCH = 500
# Released leads get the first email, then two follow-ups: a useful note a week
# later (step 1) and a warm close-the-loop at two weeks (step 7, the "breakup"
# touch). Follow-ups stop on any reply, opt-out, bounce or Do-Not-Contact match.
INTAKE_FOLLOW_UPS = {1: 7, 7: 14}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_OPT_OUT_RE = re.compile(
    r"\b(opt(ed)?[ -]?out|unsubscribe[d]?|do[ _]not[ _]contact|no thanks|remove me|stop)\b", re.I)


def _clean(v) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def _email(v) -> str | None:
    s = _clean(v)
    return s.lower() if s and _EMAIL_RE.match(s) else None


def dedupe_key(email: str | None, phone: str | None, company: str | None, name: str | None) -> str | None:
    if email:
        return f"email:{email.lower()}"
    key = import_phone_key(phone)
    if key:
        return f"phone:{key}"
    who = (company or name or "").strip().lower()
    return f"name:{re.sub(r'[^a-z0-9]+', ' ', who).strip()}" if who else None


def _in_crm(db: Session, business: str, email: str | None, phone: str | None) -> bool:
    """Already a prospect of THIS business family in the CRM: insurance leads are
    every non-consulting lead, B&B leads are consulting leads, SavoryMind leads are
    restaurant prospects (same split as the importers). Businesses with no CRM
    pipeline yet never count as duplicates."""
    if business == "savorymind":
        return bool(email and db.query(Restaurant.id).filter(
            Restaurant.kind == "prospect", func.lower(Restaurant.email) == email).first())
    if business not in ("insurance", "bnb"):
        return False
    consulting = business == "bnb"
    if email:
        q = db.query(Lead.id).filter(func.lower(func.trim(Lead.email)) == email)
        q = q.filter(Lead.segment == "consulting") if consulting else q.filter(Lead.segment != "consulting")
        if q.first():
            return True
    if not consulting and import_phone_key(phone):
        # Exact phone identity, insurance family only (see importer).
        return importer._existing_lead_by_phone(db, phone) is not None
    return False


def _opted_out(row: dict) -> bool:
    if row.get("do_not_contact") in (True, "true", "True", "yes", "1", 1):
        return True
    return bool(_OPT_OUT_RE.search(_clean(row.get("status")) or ""))


def stage(db: Session, rows: list[dict], *, source: str | None = None) -> dict:
    """Stage a batch. Returns counts plus per-row rejections (index + reason)."""
    if len(rows) > MAX_BATCH:
        raise ValueError(f"Batch too large: send at most {MAX_BATCH} leads per request")
    added = updated = suppressed = duplicates = 0
    rejected: list[dict] = []
    for i, raw in enumerate(rows):
        row = raw if isinstance(raw, dict) else {}
        business = (_clean(row.get("business")) or "").lower()
        source_type = (_clean(row.get("source_type")) or "").lower()
        segment = (_clean(row.get("segment")) or "").lower() or None
        if business not in BUSINESSES:
            rejected.append({"index": i, "reason": f"unknown business '{business}'"})
            continue
        # Only business contact details from public business sources, or people
        # who opted in. Anything else (scraped household data) is refused here.
        if source_type not in SOURCE_TYPES:
            rejected.append({"index": i, "reason": "source_type must be public_business or opted_in"})
            continue
        if source_type == "public_business" and segment == "personal":
            rejected.append({"index": i, "reason": "personal (household) leads need an opt-in"})
            continue
        email = _email(row.get("email"))
        phone = _clean(row.get("phone"))
        if phone and not import_phone_key(phone):
            phone = None  # never store a number we can't read as a real one
        name, company = _clean(row.get("name")), _clean(row.get("company"))
        key = dedupe_key(email, phone, company, name)
        if not key:
            rejected.append({"index": i, "reason": "needs an email, phone or company name"})
            continue
        opted_out = _opted_out(row)
        fields = {
            "segment": segment, "source": _clean(row.get("source")) or source or "api",
            "source_type": source_type, "source_url": _clean(row.get("source_url")),
            "external_id": _clean(row.get("external_id")), "name": name, "company": company,
            "title": _clean(row.get("title")), "email": email, "phone": phone,
            "address": _clean(row.get("address")), "website": _clean(row.get("website")),
            "category": _clean(row.get("category")), "notes": _clean(row.get("notes")),
        }
        existing = (db.query(LeadIntake)
                    .filter(LeadIntake.business == business, LeadIntake.dedupe_key == key).first())
        if existing:
            for k, v in fields.items():
                if v is not None:
                    setattr(existing, k, v)  # refresh, never clobber with blanks
            item, created = existing, False
        else:
            item, created = LeadIntake(business=business, dedupe_key=key, **fields), True
            db.add(item)
        if opted_out or compliance.is_dnc(db, phone=phone, email=email):
            item.do_not_contact = True
            if item.status != "released":
                item.status, item.status_reason = "suppressed", "opt-out / do-not-contact"
            for kind, value in (("email", email), ("phone", phone)):
                if value:
                    compliance.add_dnc(db, value=value, kind=kind, reason="Opt-out from lead feed",
                                       source="lead_intake", commit=False)
            suppressed += 1
        elif created and _in_crm(db, business, email, phone):
            item.status, item.status_reason = "duplicate", "already in the CRM"
            duplicates += 1
        if created:
            added += 1
        else:
            updated += 1
        db.flush()
    db.commit()
    log.info("Lead intake: %d added, %d updated, %d suppressed, %d already in CRM, %d rejected",
             added, updated, suppressed, duplicates, len(rejected))
    return {"added": added, "updated": updated, "suppressed": suppressed,
            "already_in_crm": duplicates, "rejected": rejected}


def summary(db: Session) -> dict:
    out: dict[str, dict] = {b: {"releasable": RELEASE_PATH[b] is not None} for b in BUSINESSES}
    for business, status, n in (db.query(LeadIntake.business, LeadIntake.status, func.count())
                                .group_by(LeadIntake.business, LeadIntake.status).all()):
        out.setdefault(business, {"releasable": False})[status] = n
    return out


def _as_row(item: LeadIntake, include_phone: bool) -> dict:
    return {
        "email": item.email, "phone": item.phone if include_phone else None,
        "company_name": item.company, "owner_name": item.name, "name": item.company or item.name,
        "owner_manager": item.name, "website": item.website, "industry": item.category,
        "category": item.category, "segment": item.segment,
    }


def release(db: Session, business: str, *, ids: list | None = None, limit: int = 50,
            include_phone: bool = False) -> dict:
    """Hand staged leads for one business to its outreach pipeline.

    This is the step that starts outreach, so it is admin-only and explicit.
    Leads without an email are left staged unless ``include_phone`` (they would
    only be reachable by phone, and phones join the auto-dial list)."""
    path = RELEASE_PATH.get(business)
    if business not in RELEASE_PATH:
        raise ValueError(f"unknown business '{business}'")
    if path is None:
        return {"released": 0, "reason": f"Workforce has no outreach path for '{business}' yet; "
                                          "its leads stay tracked here."}
    q = db.query(LeadIntake).filter(LeadIntake.business == business, LeadIntake.status == "staged",
                                    LeadIntake.do_not_contact.is_(False))
    if ids:
        q = q.filter(LeadIntake.id.in_(ids))
    if not include_phone:
        q = q.filter(LeadIntake.email.isnot(None))
    items = q.order_by(LeadIntake.created_at.asc()).limit(max(0, min(limit, MAX_BATCH))).all()
    # Re-check suppression at the moment of release (an opt-out may have landed since),
    # and only hand over rows the pipeline can take: B&B and SavoryMind need an email;
    # insurance needs an email, or a phone when phones are included. Anything else
    # stays staged instead of being marked released with no CRM record.
    ready = []
    for item in items:
        reachable = bool(item.email) or (path == "leads" and include_phone and bool(item.phone))
        if not reachable:
            continue
        if compliance.is_dnc(db, phone=item.phone, email=item.email):
            item.status, item.status_reason, item.do_not_contact = "suppressed", "do-not-contact", True
            continue
        ready.append(item)
    rows = [_as_row(i, include_phone) for i in ready]
    if path == "leads":
        result = importer.process_leads_csv(db, rows, default_category="Commercial",
                                            default_segment="commercial",
                                            followup_offsets=INTAKE_FOLLOW_UPS)
    elif path == "bnb":
        result = importer.process_bnb_csv(db, rows, followup_offsets=INTAKE_FOLLOW_UPS)
    else:
        result = importer.process_restaurants_csv(db, rows, followup_offsets=INTAKE_FOLLOW_UPS)
    now = datetime.now(timezone.utc)
    for item in ready:
        item.status, item.status_reason, item.released_at = "released", f"sent to {path}", now
    db.commit()
    return {"released": len(ready), "pipeline": path, "result": result}
