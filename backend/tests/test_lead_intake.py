"""Daily lead intake: staging never sends; release is explicit and admin-only."""
import os
from uuid import uuid4

from .conftest import requires_db


def _lead(**kw):
    base = {"business": "bnb", "source_type": "public_business", "company": "Synthetic Co",
            "name": "Alex Test", "email": f"synthetic-{uuid4()}@example.test"}
    base.update(kw)
    return base


def test_dedupe_key_prefers_email_then_phone_then_company():
    from app.lead_intake import dedupe_key

    assert dedupe_key("A@B.co", "2025550187", "Acme", None) == "email:a@b.co"
    assert dedupe_key(None, "(202) 555-0187", "Acme", None) == "phone:12025550187"
    assert dedupe_key(None, None, "Acme, Inc.", None) == "name:acme inc"
    assert dedupe_key(None, None, None, None) is None


@requires_db
def test_push_needs_cron_token(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "cron_secret", "tok")
    assert client.post("/intake/leads", json={"leads": []}).status_code == 401
    assert client.post("/intake/leads", json={"leads": []},
                       headers={"X-Cron-Token": "wrong"}).status_code == 401
    ok = client.post("/intake/leads", json={"leads": []}, headers={"X-Cron-Token": "tok"})
    assert ok.status_code == 200 and ok.json()["added"] == 0


@requires_db
def test_stage_dedupes_tags_and_rejects_unsafe_sources(client, monkeypatch):
    from app import lead_intake
    from app.database import SessionLocal
    from app.lead_intake_models import LeadIntake
    from app.models import Lead, Message

    db = SessionLocal()
    try:
        monkeypatch.setattr(db, "commit", db.flush)
        leads_before = db.query(Lead).count()
        msgs_before = db.query(Message).count()
        email = f"synthetic-{uuid4()}@example.test"
        result = lead_intake.stage(db, [
            _lead(email=email, address="1 Main St, Boston MA"),
            _lead(email=email.upper(), phone="(202) 555-0111", website="https://x.test"),  # same person
            _lead(source_type="scraped"),                                        # refused
            _lead(business="insurance", segment="personal"),                     # household, no opt-in
            _lead(business="nope"),
            {"business": "bnb", "source_type": "public_business"},               # nothing to key on
        ], source="test")
        assert result["added"] == 1 and result["updated"] == 1
        assert [r["index"] for r in result["rejected"]] == [2, 3, 4, 5]
        row = db.query(LeadIntake).filter(LeadIntake.email == email.lower()).one()
        assert (row.business, row.status, row.source, row.source_type) == ("bnb", "staged", "test", "public_business")
        assert row.address == "1 Main St, Boston MA" and row.website == "https://x.test"
        # Staging never touches the tables the senders/dialer read.
        assert db.query(Lead).count() == leads_before
        assert db.query(Message).count() == msgs_before
    finally:
        db.rollback()
        db.close()


@requires_db
def test_opt_out_is_suppressed_and_added_to_dnc(client, monkeypatch):
    from app import compliance, lead_intake
    from app.database import SessionLocal
    from app.lead_intake_models import LeadIntake

    db = SessionLocal()
    try:
        monkeypatch.setattr(db, "commit", db.flush)
        email = f"synthetic-{uuid4()}@example.test"
        lead_intake.stage(db, [_lead(email=email, status="Replied: no thanks")])
        row = db.query(LeadIntake).filter(LeadIntake.email == email).one()
        assert row.status == "suppressed" and row.do_not_contact is True
        assert compliance.is_dnc(db, email=email)
        out = lead_intake.release(db, "bnb", ids=[row.id])
        assert out["released"] == 0
    finally:
        db.rollback()
        db.close()


@requires_db
def test_existing_crm_contact_is_marked_duplicate(client, monkeypatch):
    from app import lead_intake
    from app.database import SessionLocal
    from app.lead_intake_models import LeadIntake
    from app.models import Lead

    db = SessionLocal()
    try:
        monkeypatch.setattr(db, "commit", db.flush)
        email = f"synthetic-{uuid4()}@example.test"
        db.add(Lead(segment="consulting", email=email, status="Sent"))
        db.flush()
        res = lead_intake.stage(db, [_lead(email=email)])
        assert res["already_in_crm"] == 1
        assert db.query(LeadIntake).filter(LeadIntake.email == email).one().status == "duplicate"
    finally:
        db.rollback()
        db.close()


@requires_db
def test_release_hands_email_leads_to_pipeline_without_phones(client, monkeypatch):
    from app import lead_intake
    from app.database import SessionLocal
    from app.lead_intake_models import LeadIntake
    from app.models import Lead

    db = SessionLocal()
    try:
        monkeypatch.setattr(db, "commit", db.flush)
        email = f"synthetic-{uuid4()}@example.test"
        lead_intake.stage(db, [
            _lead(business="insurance", email=email, phone="(202) 555-0142", category="Contractor"),
            _lead(business="insurance", email=None, phone="(202) 555-0143", company="Phone Only"),
            _lead(business="foundation", email=f"synthetic-{uuid4()}@example.test"),
        ])
        out = lead_intake.release(db, "insurance")
        assert out["released"] >= 1 and out["pipeline"] == "leads"
        lead = db.query(Lead).filter(Lead.email == email).one()
        assert lead.phone is None          # phones stay out of the auto-dial list
        from datetime import date, timedelta
        from app.models import FollowUp
        fus = db.query(FollowUp).filter(FollowUp.entity_id == lead.id).order_by(FollowUp.due_date).all()
        today = date.today()
        assert [(f.step, f.due_date) for f in fus] == [(1, today + timedelta(days=7)),
                                                       (7, today + timedelta(days=14))]
        assert lead.status == "New"
        assert db.query(LeadIntake).filter(LeadIntake.email == email).one().status == "released"
        phone_only = db.query(LeadIntake).filter(LeadIntake.company == "Phone Only").one()
        assert phone_only.status == "staged"
        assert lead_intake.release(db, "foundation")["released"] == 0
    finally:
        db.rollback()
        db.close()


@requires_db
def test_release_is_admin_only_and_listing_needs_login(client, auth_headers):
    assert client.get("/intake/leads").status_code == 401
    assert client.get("/intake/leads/summary", headers=auth_headers).status_code == 200
    assert client.post("/intake/leads/release", json={"business": "bnb"}).status_code == 401
    assert client.post("/intake/leads/release", json={"business": "lovera"},
                       headers=auth_headers).json()["released"] == 0
    assert os.environ["ADMIN_EMAIL"]


@requires_db
def test_duplicate_check_stays_within_the_business(client, monkeypatch):
    from app import lead_intake
    from app.database import SessionLocal
    from app.lead_intake_models import LeadIntake
    from app.models import Lead

    db = SessionLocal()
    try:
        monkeypatch.setattr(db, "commit", db.flush)
        email = f"synthetic-{uuid4()}@example.test"
        db.add(Lead(segment="commercial", email=email, status="Sent"))   # an insurance lead
        db.flush()
        lead_intake.stage(db, [_lead(business="bnb", email=email), _lead(business="insurance", email=email)])
        statuses = {r.business: r.status for r in db.query(LeadIntake).filter(LeadIntake.email == email)}
        assert statuses == {"bnb": "staged", "insurance": "duplicate"}
    finally:
        db.rollback()
        db.close()


@requires_db
def test_rows_a_pipeline_cannot_take_stay_staged(client, monkeypatch):
    from app import lead_intake
    from app.database import SessionLocal
    from app.lead_intake_models import LeadIntake

    db = SessionLocal()
    try:
        monkeypatch.setattr(db, "commit", db.flush)
        tag = uuid4().hex[:8]
        lead_intake.stage(db, [
            _lead(business="bnb", email=None, phone="(202) 555-0177", company=f"PhoneOnly {tag}"),
            _lead(business="insurance", email=None, phone=None, company=f"NameOnly {tag}"),
        ])
        lead_intake.release(db, "bnb", include_phone=True)
        lead_intake.release(db, "insurance", include_phone=True)
        rows = db.query(LeadIntake).filter(LeadIntake.company.like(f"%{tag}")).all()
        assert sorted(r.status for r in rows) == ["staged", "staged"]
    finally:
        db.rollback()
        db.close()
