"""SQLAlchemy ORM models — mirror of backend/db/schema.sql."""
import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    JSON,
    LargeBinary,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base

# Canonical lead lifecycle statuses (kept as plain strings for portability).
LEAD_STATUSES = [
    "New", "Drafted", "Sent", "Opened", "Replied",
    "Interested", "Follow-up Needed", "Closed Won", "Closed Lost",
]


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(String, unique=True, nullable=False, index=True)
    full_name: Mapped[str | None] = mapped_column(String)
    hashed_password: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, default="admin")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Agent(Base):
    __tablename__ = "agents"
    id: Mapped[uuid.UUID] = _uuid_pk()
    key: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    schedule_cron: Mapped[str | None] = mapped_column(String)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    tasks: Mapped[list["Task"]] = relationship(back_populates="agent")


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[uuid.UUID] = _uuid_pk()
    agent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agents.id"))
    status: Mapped[str] = mapped_column(String, default="pending")
    summary: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    agent: Mapped["Agent"] = relationship(back_populates="tasks")


class ActionLog(Base):
    __tablename__ = "action_logs"
    id: Mapped[uuid.UUID] = _uuid_pk()
    actor: Mapped[str | None] = mapped_column(String)
    action: Mapped[str] = mapped_column(String, nullable=False)
    entity: Mapped[str | None] = mapped_column(String)
    entity_id: Mapped[str | None] = mapped_column(String)
    detail: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Relationship(Base):
    """An edge in the relationship graph — links two entities (by their memory
    subject, e.g. a name) so the AI reasons across connections rather than isolated
    rows: recruiter → company → hiring manager → interview, 'referred by', etc."""
    __tablename__ = "relationships"
    id: Mapped[uuid.UUID] = _uuid_pk()
    from_subject: Mapped[str] = mapped_column(String, index=True, nullable=False)
    from_type: Mapped[str | None] = mapped_column(String)
    to_subject: Mapped[str] = mapped_column(String, index=True, nullable=False)
    to_type: Mapped[str | None] = mapped_column(String)
    relation: Mapped[str] = mapped_column(String, nullable=False)  # works_at|hiring_manager_for|referred_by|introduced_by|colleague|…
    note: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String, default="manual")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NewsletterSubscriber(Base):
    """A warm reply auto-subscribed to a funnel's newsletter. Only people who
    replied are added (CAN-SPAM friendly); each has a token for one-click
    unsubscribe."""
    __tablename__ = "newsletter_subscribers"
    id: Mapped[uuid.UUID] = _uuid_pk()
    funnel: Mapped[str] = mapped_column(String, index=True)  # insurance|bnbglobal|savorymind|music
    email: Mapped[str] = mapped_column(String, index=True, nullable=False)
    name: Mapped[str | None] = mapped_column(String)
    unsubscribed: Mapped[bool] = mapped_column(Boolean, default=False)
    token: Mapped[str] = mapped_column(String, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NewsletterSend(Base):
    """A record of one newsletter issue sent to a funnel's list (for tracking)."""
    __tablename__ = "newsletter_sends"
    id: Mapped[uuid.UUID] = _uuid_pk()
    funnel: Mapped[str] = mapped_column(String, index=True)
    subject: Mapped[str | None] = mapped_column(String)
    sent_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NewsletterDraft(Base):
    """An AI-written newsletter issue, stored so it's visible and reviewable before
    it goes out. status: draft (written, awaiting you) | sent | dismissed."""
    __tablename__ = "newsletter_drafts"
    id: Mapped[uuid.UUID] = _uuid_pk()
    funnel: Mapped[str] = mapped_column(String, index=True)
    subject: Mapped[str | None] = mapped_column(String)
    body: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, default="draft", index=True)
    sent_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Decision(Base):
    """A logged major decision — what was decided, the reasoning, the expected
    outcome and confidence — later marked with the ACTUAL outcome. Over time the
    journal surfaces patterns (win-rate by category/confidence) so the workforce
    learns how Bruno decides and can calibrate its own recommendations."""
    __tablename__ = "decisions"
    id: Mapped[uuid.UUID] = _uuid_pk()
    title: Mapped[str] = mapped_column(String, nullable=False)
    category: Mapped[str | None] = mapped_column(String, index=True)  # career|business|insurance|music|financial|personal|other
    decision: Mapped[str | None] = mapped_column(Text)            # what was decided
    reasoning: Mapped[str | None] = mapped_column(Text)           # why
    expected_outcome: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[int] = mapped_column(Integer, default=50)  # 0..100 at decision time
    status: Mapped[str] = mapped_column(String, default="Open", index=True)  # Open|Reviewed
    outcome: Mapped[str | None] = mapped_column(String)           # success|failure|mixed
    outcome_note: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CommanderOrder(Base):
    """A direct order the user gives a Commander from the Command Centers page —
    optionally with a target amount. Stored for the record and executed (the
    commander runs its agents now). Lets the user 'pick the amount and give them
    orders' instead of only watching."""
    __tablename__ = "commander_orders"
    id: Mapped[uuid.UUID] = _uuid_pk()
    center: Mapped[str] = mapped_column(String, index=True)  # wealth|business|influence|life_ops
    order: Mapped[str | None] = mapped_column(Text)          # free-text instruction
    amount: Mapped[float | None] = mapped_column(Numeric)    # optional target amount
    status: Mapped[str] = mapped_column(String, default="received")  # received|run|failed
    result: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Opportunity(Base):
    """Any scored opportunity — investor, podcast, collab, speaking slot, brand
    deal, partnership, press. Makes EVERYTHING comparable on one economics formula
    (value × probability ÷ effort × objective_weight × urgency) so it ranks into
    the same daily brief as jobs and leads."""
    __tablename__ = "opportunities"
    id: Mapped[uuid.UUID] = _uuid_pk()
    kind: Mapped[str] = mapped_column(String, index=True)  # investor|podcast|collab|speaking|partnership|brand_deal|press|conference|other
    title: Mapped[str] = mapped_column(String, nullable=False)
    value: Mapped[float] = mapped_column(Numeric(14, 2), default=0)       # expected $ value
    probability: Mapped[float] = mapped_column(Numeric(4, 3), default=0.3)  # 0..1
    urgency: Mapped[float] = mapped_column(Numeric(4, 2), default=1.0)
    effort: Mapped[int] = mapped_column(Integer, default=2)
    objective: Mapped[str | None] = mapped_column(String)   # maps to objective weights
    command_center: Mapped[str] = mapped_column(String, default="business")
    status: Mapped[str] = mapped_column(String, default="Open", index=True)  # Open|Won|Lost|Dismissed
    link: Mapped[str | None] = mapped_column(String)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String, nullable=False)
    industry: Mapped[str | None] = mapped_column(String)
    website: Mapped[str | None] = mapped_column(String)
    city: Mapped[str | None] = mapped_column(String)
    size: Mapped[str | None] = mapped_column(String)
    linkedin: Mapped[str | None] = mapped_column(String)
    extra: Mapped[dict | None] = mapped_column("metadata", JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Contact(Base):
    __tablename__ = "contacts"
    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("companies.id"))
    full_name: Mapped[str | None] = mapped_column(String)
    title: Mapped[str | None] = mapped_column(String)
    email: Mapped[str | None] = mapped_column(String)
    phone: Mapped[str | None] = mapped_column(String)
    linkedin: Mapped[str | None] = mapped_column(String)
    instagram: Mapped[str | None] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="New")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[uuid.UUID] = _uuid_pk()
    title: Mapped[str] = mapped_column(String, nullable=False)
    company: Mapped[str | None] = mapped_column(String)
    location: Mapped[str | None] = mapped_column(String)
    remote: Mapped[bool] = mapped_column(Boolean, default=False)
    salary_min: Mapped[int | None] = mapped_column(Integer)
    salary_max: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str | None] = mapped_column(String)
    url: Mapped[str | None] = mapped_column(String)
    description: Mapped[str | None] = mapped_column(Text)
    score: Mapped[int] = mapped_column(Integer, default=0, index=True)
    score_breakdown: Mapped[dict | None] = mapped_column(JSONB)
    resume_match: Mapped[str | None] = mapped_column(Text)
    cover_letter: Mapped[str | None] = mapped_column(Text)
    recruiter_msg: Mapped[str | None] = mapped_column(Text)
    hiring_msg: Mapped[str | None] = mapped_column(Text)
    found_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Application(Base):
    __tablename__ = "applications"
    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String, default="New")
    notes: Mapped[str | None] = mapped_column(Text)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Lead(Base):
    __tablename__ = "leads"
    id: Mapped[uuid.UUID] = _uuid_pk()
    segment: Mapped[str] = mapped_column(String, nullable=False)  # commercial | personal
    category: Mapped[str | None] = mapped_column(String)
    company_name: Mapped[str | None] = mapped_column(String)
    owner_name: Mapped[str | None] = mapped_column(String)
    email: Mapped[str | None] = mapped_column(String)
    phone: Mapped[str | None] = mapped_column(String)
    website: Mapped[str | None] = mapped_column(String)
    linkedin: Mapped[str | None] = mapped_column(String)
    industry: Mapped[str | None] = mapped_column(String)
    reason: Mapped[str | None] = mapped_column(Text)
    score: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String, default="New", index=True)
    cold_email: Mapped[str | None] = mapped_column(Text)
    call_script: Mapped[str | None] = mapped_column(Text)
    linkedin_msg: Mapped[str | None] = mapped_column(Text)
    pushed_to_crm: Mapped[bool] = mapped_column(Boolean, default=False)
    times_contacted: Mapped[int] = mapped_column(Integer, default=0)
    last_contacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    campaign_id: Mapped[str | None] = mapped_column(String, index=True)  # sourced by a CampaignPlan launch
    # Quote-intake profile: {"quote_type": "personal_auto", "answers": {field_key: value},
    # "updated_at": iso timestamp} — see lead_profile.py.
    intake: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InsuranceProspectReview(Base):
    """Operator-reported research, deliberately separate from dispatch/intake.

    New table only; no alteration of the live leads schema. Evidence does not
    grant calling permission or replace a lead's live contact details.
    """
    __tablename__ = "insurance_prospect_reviews"
    lead_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("leads.id", ondelete="CASCADE"), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    reviewed_by: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Restaurant(Base):
    __tablename__ = "restaurants"
    id: Mapped[uuid.UUID] = _uuid_pk()
    kind: Mapped[str] = mapped_column(String, default="prospect")  # prospect | consumer
    name: Mapped[str] = mapped_column(String, nullable=False)
    owner_manager: Mapped[str | None] = mapped_column(String)
    website: Mapped[str | None] = mapped_column(String)
    menu_url: Mapped[str | None] = mapped_column(String)
    instagram: Mapped[str | None] = mapped_column(String)
    email: Mapped[str | None] = mapped_column(String)
    phone: Mapped[str | None] = mapped_column(String)
    cuisine: Mapped[str | None] = mapped_column(String)
    city: Mapped[str | None] = mapped_column(String)
    pain_points: Mapped[str | None] = mapped_column(Text)
    menu_analysis: Mapped[dict | None] = mapped_column(JSONB)
    pitch_email: Mapped[str | None] = mapped_column(Text)
    linkedin_msg: Mapped[str | None] = mapped_column(Text)
    follow_up: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, default="New")
    times_contacted: Mapped[int] = mapped_column(Integer, default=0)
    last_contacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    campaign_id: Mapped[str | None] = mapped_column(String, index=True)  # sourced by a CampaignPlan launch
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MusicPlaylist(Base):
    __tablename__ = "music_playlists"
    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String, nullable=False)
    curator_name: Mapped[str | None] = mapped_column(String)
    genre: Mapped[str | None] = mapped_column(String)
    submission_link: Mapped[str | None] = mapped_column(String)
    email: Mapped[str | None] = mapped_column(String)
    instagram: Mapped[str | None] = mapped_column(String)
    followers: Mapped[int | None] = mapped_column(Integer)
    genre_match: Mapped[int] = mapped_column(Integer, default=0)
    pitch: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, default="New")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Influencer(Base):
    __tablename__ = "influencers"
    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String, nullable=False)
    niche: Mapped[str | None] = mapped_column(String)
    platform: Mapped[str | None] = mapped_column(String)
    handle: Mapped[str | None] = mapped_column(String)
    followers: Mapped[int | None] = mapped_column(Integer)
    email: Mapped[str | None] = mapped_column(String)
    dm_pitch: Mapped[str | None] = mapped_column(Text)
    collab_pitch: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, default="New")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MusicRelease(Base):
    """A song/single release in the Bruno D era strategy. One release fans out
    into a full content kit (music video, lyric video, sax/acoustic/piano versions,
    behind-the-song, the repeatable TikTok line, reel cuts) on a 4-week cadence."""
    __tablename__ = "music_releases"
    id: Mapped[uuid.UUID] = _uuid_pk()
    title: Mapped[str] = mapped_column(String, nullable=False)      # the song
    era: Mapped[str | None] = mapped_column(String)                # which era it belongs to
    release_date: Mapped[date | None] = mapped_column(Date)        # drives the cadence
    city: Mapped[str | None] = mapped_column(String)               # story location (Rome/Naples/…)
    story: Mapped[str | None] = mapped_column(Text)                # the real story behind it
    key_line: Mapped[str | None] = mapped_column(String)           # the one repeatable line
    language: Mapped[str | None] = mapped_column(String)           # EN / ES / PT / mix
    status: Mapped[str] = mapped_column(String, default="Planned")  # Planned|Kit Built|Released
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InstagramTarget(Base):
    __tablename__ = "instagram_targets"
    id: Mapped[uuid.UUID] = _uuid_pk()
    handle: Mapped[str] = mapped_column(String, nullable=False)
    niche: Mapped[str | None] = mapped_column(String)
    category: Mapped[str | None] = mapped_column(String)
    followers: Mapped[int | None] = mapped_column(Integer)
    comment_idea: Mapped[str | None] = mapped_column(Text)
    dm_opener: Mapped[str | None] = mapped_column(Text)
    story_reply: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, default="New")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Campaign(Base):
    __tablename__ = "campaigns"
    id: Mapped[uuid.UUID] = _uuid_pk()
    channel: Mapped[str | None] = mapped_column(String)  # music | instagram
    title: Mapped[str | None] = mapped_column(String)
    content: Mapped[dict | None] = mapped_column(JSONB)
    scheduled_for: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String, default="draft")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[uuid.UUID] = _uuid_pk()
    channel: Mapped[str | None] = mapped_column(String)
    direction: Mapped[str] = mapped_column(String, default="outbound")
    entity_type: Mapped[str | None] = mapped_column(String)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    to_email: Mapped[str | None] = mapped_column(String, index=True)
    from_account: Mapped[str] = mapped_column(String, default="personal")  # personal | insurance
    subject: Mapped[str | None] = mapped_column(String)
    body: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, default="Drafted")
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    provider_id: Mapped[str | None] = mapped_column(String)  # Gmail message/draft id
    # Real delivery outcome from the provider (Twilio): "delivered" / "undelivered" /
    # "failed" for SMS, or the Dial outcome for calls — plus any error reason. Lets the
    # UI show whether a text/call actually LANDED, not just that we handed it off.
    delivery_status: Mapped[str | None] = mapped_column(String)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FollowUp(Base):
    __tablename__ = "follow_ups"
    id: Mapped[uuid.UUID] = _uuid_pk()
    entity_type: Mapped[str | None] = mapped_column(String)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    step: Mapped[int] = mapped_column(Integer, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    # Channel for this touch in the multi-touch cadence: email | sms | call.
    # Defaults to email so pre-existing rows keep their behavior.
    channel: Mapped[str] = mapped_column(String, nullable=False, default="email")
    body: Mapped[str | None] = mapped_column(Text)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ComplianceEvent(Base):
    """Immutable audit log — one row per compliance decision (allow/block/review).

    Append-only by contract: nothing in the app updates or deletes these rows, so
    there's a permanent record of what every autonomous action was allowed to do,
    what was blocked, and why. This is what makes the automation defensible."""
    __tablename__ = "compliance_events"
    id: Mapped[uuid.UUID] = _uuid_pk()
    channel: Mapped[str | None] = mapped_column(String)          # sms | call | email | …
    outcome: Mapped[str] = mapped_column(String, index=True)     # allow | block | review
    rule: Mapped[str | None] = mapped_column(String)             # opt_out | dnc | contact_hours | …
    reason: Mapped[str | None] = mapped_column(Text)
    target: Mapped[str | None] = mapped_column(String, index=True)  # phone/email acted on
    state: Mapped[str | None] = mapped_column(String)
    entity_type: Mapped[str | None] = mapped_column(String)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor: Mapped[str | None] = mapped_column(String)            # auto_dial | sms_engine | followups | …
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class DoNotContact(Base):
    """Suppression list — phones/emails we must never contact (opt-outs, carrier
    DNC, manual adds). The compliance gate blocks any outbound to a match."""
    __tablename__ = "do_not_contact"
    id: Mapped[uuid.UUID] = _uuid_pk()
    kind: Mapped[str] = mapped_column(String)                    # phone | email
    value: Mapped[str] = mapped_column(String, index=True)       # normalized key
    reason: Mapped[str | None] = mapped_column(String)
    source: Mapped[str | None] = mapped_column(String)           # manual | unsubscribe | carrier
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DailyReport(Base):
    __tablename__ = "daily_reports"
    id: Mapped[uuid.UUID] = _uuid_pk()
    report_date: Mapped[date] = mapped_column(Date, server_default=func.current_date())
    summary: Mapped[str | None] = mapped_column(Text)
    top_actions: Mapped[dict | None] = mapped_column(JSONB)
    metrics: Mapped[dict | None] = mapped_column(JSONB)
    emailed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KpiMetric(Base):
    __tablename__ = "kpi_metrics"
    id: Mapped[uuid.UUID] = _uuid_pk()
    metric_date: Mapped[date] = mapped_column(Date, server_default=func.current_date())
    name: Mapped[str] = mapped_column(String, nullable=False)
    value: Mapped[float | None] = mapped_column(Numeric)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Connection(Base):
    """A user-connected app / social / ad / commerce account.

    Credentials are stored as an encrypted JSON blob (Fernet). The platform reads
    a connection's declared capabilities (from the provider registry) to build and
    run its marketing & sales funnel automatically.
    """
    __tablename__ = "connections"
    id: Mapped[uuid.UUID] = _uuid_pk()
    provider: Mapped[str] = mapped_column(String, nullable=False, index=True)  # registry key
    display_name: Mapped[str] = mapped_column(String, nullable=False)  # user's label
    account_ref: Mapped[str | None] = mapped_column(String)  # handle / email / account id
    credentials_enc: Mapped[str | None] = mapped_column(Text)  # Fernet-encrypted JSON
    status: Mapped[str] = mapped_column(String, default="connected")  # connected|error|disconnected
    funnel_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    goal: Mapped[str | None] = mapped_column(String)  # leads | sales | followers | bookings
    settings: Mapped[dict | None] = mapped_column(JSONB)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CustomConnection(Base):
    """A self-service, user-defined connection — the "New Connection Setup" area.

    Unlike ``Connection`` (which maps to a hardcoded provider in the registry), this
    is fully generic: the user picks a category, names the app themselves ("Facebook",
    "Klaviyo", …), and defines whatever fields it needs. So adding an app is a form
    entry, not a code change. A NEW table — safe under create_all (no ALTER).

    ``fields`` holds field METADATA only ([{label, secret}], preserving order + which
    are secret); ``values_enc`` is the Fernet-encrypted JSON {label: value} for every
    value, so secrets are encrypted at rest and never returned to the client.
    """
    __tablename__ = "custom_connections"
    id: Mapped[uuid.UUID] = _uuid_pk()
    category: Mapped[str] = mapped_column(String, nullable=False, index=True)  # social_media | email | crm | …
    name: Mapped[str] = mapped_column(String, nullable=False)                  # user's app label
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, default="configured")          # configured | error | disabled
    fields: Mapped[list | None] = mapped_column(JSONB)                         # [{label, secret}] — no secret values
    values_enc: Mapped[str | None] = mapped_column(Text)                       # Fernet-encrypted JSON {label: value}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), onupdate=func.now())


class PlacesSearchLog(Base):
    """One row per Google Places Text Search request we actually send — the ledger
    behind the cost guardrails in integrations/places.py. Text Search bills PER
    request at Google's most expensive tier, so we (a) skip a "query in area" already
    searched within places_query_cooldown_days, and (b) hard-stop for the calendar
    month once places_monthly_request_cap requests are logged. A NEW table — safe
    under create_all (no ALTER)."""
    __tablename__ = "places_search_log"
    id: Mapped[uuid.UUID] = _uuid_pk()
    query_key: Mapped[str] = mapped_column(String, nullable=False, index=True)  # normalized "query in area"
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True)


class BrandProfile(Base):
    """Single-row profile of the user's brand/account that tailors ALL AI content
    (Instagram calendar, music package, outreach tone). Editable in the UI."""
    __tablename__ = "brand_profile"
    id: Mapped[uuid.UUID] = _uuid_pk()
    business_name: Mapped[str | None] = mapped_column(String)
    niche: Mapped[str | None] = mapped_column(String)        # what you do / industry
    location: Mapped[str | None] = mapped_column(String)
    audience: Mapped[str | None] = mapped_column(String)     # who you target
    value_prop: Mapped[str | None] = mapped_column(Text)     # your offer / differentiator
    website: Mapped[str | None] = mapped_column(String)
    tone: Mapped[str | None] = mapped_column(String)         # brand voice
    instagram_handle: Mapped[str | None] = mapped_column(String)
    content_pillars: Mapped[str | None] = mapped_column(Text)  # comma-separated themes
    music_artist: Mapped[str | None] = mapped_column(String)
    music_genres: Mapped[str | None] = mapped_column(String)
    music_links: Mapped[str | None] = mapped_column(Text)  # streaming/follow links for fan CTAs
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Account(Base):
    """A financial account or holding. Net worth = assets − liabilities."""
    __tablename__ = "accounts"
    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, default="asset")        # asset|liability
    category: Mapped[str | None] = mapped_column(String)             # checking|savings|investment|credit|loan|cash|property
    balance: Mapped[float] = mapped_column(Numeric(14, 2), default=0)
    currency: Mapped[str] = mapped_column(String, default="USD")
    institution: Mapped[str | None] = mapped_column(String)
    source: Mapped[str] = mapped_column(String, default="manual")    # manual|plaid|import
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Transaction(Base):
    """A money movement. amount > 0 = income, amount < 0 = expense."""
    __tablename__ = "transactions"
    id: Mapped[uuid.UUID] = _uuid_pk()
    date: Mapped[date] = mapped_column(Date, index=True)
    amount: Mapped[float] = mapped_column(Numeric(14, 2), nullable=False)
    category: Mapped[str | None] = mapped_column(String, index=True)
    description: Mapped[str | None] = mapped_column(String)
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    source: Mapped[str] = mapped_column(String, default="manual")    # manual|csv|plaid
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ContentItem(Base):
    """One piece of channel-ready content from the Content Factory, and the
    content-memory record (with an embedding for 'have we covered this?' dedup).
    Status: generated → needs_approval → scheduled → published (per approval mode)."""
    __tablename__ = "content_items"
    id: Mapped[uuid.UUID] = _uuid_pk()
    topic: Mapped[str] = mapped_column(String, index=True)
    business: Mapped[str | None] = mapped_column(String, index=True)   # executive|insurance|savorymind|music|bnbglobal|personal
    channel: Mapped[str] = mapped_column(String, index=True)           # linkedin|instagram|tiktok|youtube|x|facebook|blog|email|podcast
    title: Mapped[str | None] = mapped_column(String)
    body: Mapped[str | None] = mapped_column(Text)
    hashtags: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, default="generated", index=True)
    embedding: Mapped[list | None] = mapped_column(JSONB)              # topic embedding for dedup
    meta: Mapped[dict | None] = mapped_column(JSONB)                   # views/likes/etc + result
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SocialSnapshot(Base):
    """A point-in-time follower/reach reading per platform, for growth charts."""
    __tablename__ = "social_snapshots"
    id: Mapped[uuid.UUID] = _uuid_pk()
    platform: Mapped[str] = mapped_column(String, index=True)
    followers: Mapped[int | None] = mapped_column(Integer)
    reach: Mapped[int | None] = mapped_column(Integer)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BrowserTask(Base):
    """A browser-worker job — e.g. fill a job application form. Holds the prepared
    field map and the run result. Status: prepared → running → needs_review →
    submitted (or failed). Never auto-submits unless explicitly configured."""
    __tablename__ = "browser_tasks"
    id: Mapped[uuid.UUID] = _uuid_pk()
    kind: Mapped[str] = mapped_column(String, default="job_application")
    target_url: Mapped[str | None] = mapped_column(String)
    entity_type: Mapped[str | None] = mapped_column(String)  # e.g. "job"
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String, default="prepared", index=True)
    mode: Mapped[str | None] = mapped_column(String)  # assist|automation
    field_map: Mapped[dict | None] = mapped_column(JSONB)
    result: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ManualContact(Base):
    """A standalone contact (recruiter, advisor, partner) not owned by an agent
    source. Source entities (leads, restaurants, jobs, curators) surface through
    the CRM aggregation; this table holds the people you add by hand."""
    __tablename__ = "manual_contacts"
    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String, nullable=False)
    company: Mapped[str | None] = mapped_column(String)
    title: Mapped[str | None] = mapped_column(String)
    email: Mapped[str | None] = mapped_column(String, index=True)
    phone: Mapped[str | None] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String, default="contact")  # recruiter|advisor|partner|...
    status: Mapped[str | None] = mapped_column(String)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ActionState(Base):
    """State overlay for the Daily-Brief actions (which are derived live).

    Keyed by a deterministic action key (e.g. 'follow_up:lead:<id>') so an
    executed/dismissed action stays out of the brief without a full action table.
    """
    __tablename__ = "action_states"
    id: Mapped[uuid.UUID] = _uuid_pk()
    key: Mapped[str] = mapped_column(String, unique=True, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String, default="open")  # open|done|dismissed
    result: Mapped[dict | None] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Memory(Base):
    """The AI memory / knowledge graph: one fact Bruno's workforce should remember
    (about a person, company, lead, preference, goal, or event). Embeddings are
    stored as a float array (JSONB) and cosine-ranked in Python — no vector
    extension or extra server needed; swappable to Mem0/pgvector at scale."""
    __tablename__ = "memories"
    id: Mapped[uuid.UUID] = _uuid_pk()
    kind: Mapped[str] = mapped_column(String, default="fact", index=True)  # fact|contact|preference|goal|event|note
    subject: Mapped[str | None] = mapped_column(String, index=True)        # who/what it's about
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list | None] = mapped_column(JSONB)                  # float[]; null when offline
    meta: Mapped[dict | None] = mapped_column(JSONB)
    source: Mapped[str | None] = mapped_column(String)                     # agent/user/import
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Objective(Base):
    """An OUTCOME Bruno is driving toward (not a project). Agents/sources feed it,
    and its weight ranks how much attention its actions get in the Daily Brief."""
    __tablename__ = "objectives"
    id: Mapped[uuid.UUID] = _uuid_pk()
    key: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    command_center: Mapped[str] = mapped_column(String, nullable=False, index=True)
    metric: Mapped[str | None] = mapped_column(String)        # income | revenue | followers ...
    target_value: Mapped[float | None] = mapped_column(Numeric)
    current_value: Mapped[float] = mapped_column(Numeric, default=0)
    rank: Mapped[int] = mapped_column(Integer, default=100)
    weight: Mapped[float] = mapped_column(Numeric, default=0.5)  # 0–1, scales priority
    status: Mapped[str] = mapped_column(String, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Grant(Base):
    """A funding opportunity sourced by the Foundation's Grant Research agent —
    scored by how well it fits the foundation's mission/pillars."""
    __tablename__ = "grants"
    id: Mapped[uuid.UUID] = _uuid_pk()
    title: Mapped[str] = mapped_column(String, nullable=False)
    funder: Mapped[str | None] = mapped_column(String)
    source: Mapped[str | None] = mapped_column(String, index=True)  # grants_gov | curated | …
    external_id: Mapped[str | None] = mapped_column(String, index=True)  # dedupe key
    url: Mapped[str | None] = mapped_column(String)
    amount: Mapped[float | None] = mapped_column(Numeric)
    deadline: Mapped[date | None] = mapped_column(Date)
    eligibility: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String)  # matched pillar
    summary: Mapped[str | None] = mapped_column(Text)
    match_score: Mapped[int] = mapped_column(Integer, default=0)  # 0–100 mission fit
    status: Mapped[str] = mapped_column(String, default="New", index=True)  # New|Reviewing|Applying|Submitted|Won|Lost|Skipped
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentBlueprint(Base):
    """An AI sales agent generated from a business URL — the offer, ICP, target
    industries, pain points, outreach angles and message scripts the agent uses.
    (Instantly/Smartlead 'Create Agent from URL'.)"""
    __tablename__ = "agent_blueprints"
    id: Mapped[uuid.UUID] = _uuid_pk()
    url: Mapped[str] = mapped_column(String, nullable=False)
    business: Mapped[str | None] = mapped_column(String)
    offer: Mapped[str | None] = mapped_column(Text)
    icp: Mapped[str | None] = mapped_column(Text)
    industries: Mapped[str | None] = mapped_column(Text)
    pain_points: Mapped[str | None] = mapped_column(Text)
    angles: Mapped[str | None] = mapped_column(Text)
    scripts: Mapped[dict | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String, default="ready")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CampaignPlan(Base):
    """A campaign generated from a natural-language brief ("find Boston restaurants
    under 4.3 stars and pitch SavoryMind, follow up 6×") — parsed into a structured
    plan the user can review and launch. (Instantly/Smartlead NL campaign builder.)"""
    __tablename__ = "campaign_plans"
    id: Mapped[uuid.UUID] = _uuid_pk()
    brief: Mapped[str] = mapped_column(Text, nullable=False)
    business: Mapped[str | None] = mapped_column(String)
    agent_key: Mapped[str | None] = mapped_column(String)   # which agent runs it
    plan: Mapped[dict | None] = mapped_column(JSONB)        # audience, filters, sequence, schedule
    status: Mapped[str] = mapped_column(String, default="planned")  # planned|launched
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Client(Base):
    """A WON insurance client — the book of business (post-sale CRM record).

    Tracks who they are, what they bought (carrier + line + premium), when it
    started and renews, and their communication history (via ClientNote). This is
    the true-CRM layer that lives after a lead converts."""
    __tablename__ = "clients"
    id: Mapped[uuid.UUID] = _uuid_pk()
    lead_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # origin lead, if any
    # Which business this client belongs to (insurance | bnb | savorymind | music | …).
    business: Mapped[str] = mapped_column(String, default="insurance", index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    email: Mapped[str | None] = mapped_column(String, index=True)
    phone: Mapped[str | None] = mapped_column(String)
    # Address
    address: Mapped[str | None] = mapped_column(String)
    city: Mapped[str | None] = mapped_column(String)
    state: Mapped[str | None] = mapped_column(String)   # MA | NH | FL
    zip: Mapped[str | None] = mapped_column(String)
    # Policy
    line: Mapped[str | None] = mapped_column(String)     # auto | home | life | commercial
    carrier: Mapped[str | None] = mapped_column(String)  # Progressive, GEICO, State Farm, …
    policy_number: Mapped[str | None] = mapped_column(String)
    premium_monthly: Mapped[float | None] = mapped_column(Numeric(10, 2))
    quote_amount: Mapped[float | None] = mapped_column(Numeric(10, 2))
    services: Mapped[str | None] = mapped_column(Text)   # coverage / services on the policy
    status: Mapped[str] = mapped_column(String, default="Active")  # Active|Lapsed|Renewed|Cancelled
    signed_at: Mapped[date | None] = mapped_column(Date)      # when they signed up
    expires_at: Mapped[date | None] = mapped_column(Date)     # policy expiration / renewal
    notes: Mapped[str | None] = mapped_column(Text)
    last_contacted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ClientNote(Base):
    """A timeline entry on a client — a call, email, SMS, meeting or note. The
    communication history + last-contact for the CRM record."""
    __tablename__ = "client_notes"
    id: Mapped[uuid.UUID] = _uuid_pk()
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String, default="note")  # note|call|email|sms|meeting
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Webhook(Base):
    """An outbound webhook subscription — notifies external automation tools
    (n8n, Make, Zapier, or anything that accepts a POST) when a subscribed event
    happens in Bruno, so custom automations can be built outside the app without
    a bespoke integration for every tool."""
    __tablename__ = "webhooks"
    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String, nullable=False)
    url: Mapped[str] = mapped_column(String, nullable=False)
    secret: Mapped[str | None] = mapped_column(String)  # HMAC-signs the payload when set
    events: Mapped[list] = mapped_column(JSONB, default=list)  # event keys, or ["*"] for all
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KnowledgeDoc(Base):
    """A piece of the insurance knowledge base — a carrier guideline, discount
    rule, coverage FAQ, claims note or training snippet. The AI answers questions
    from these instead of guessing."""
    __tablename__ = "knowledge_docs"
    id: Mapped[uuid.UUID] = _uuid_pk()
    title: Mapped[str] = mapped_column(String, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list] = mapped_column(JSONB, default=list)  # e.g. ["discounts", "auto", "MA"]
    source: Mapped[str | None] = mapped_column(String)       # where it came from (manual, upload…)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Setting(Base):
    """Runtime key/value settings that change without a redeploy — e.g. the global
    'agents_paused' kill-switch behind the Emergency Stop button."""
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ConversationOutcome(Base):
    """One structured row per contact attempt / conversation — the Conversation
    Engine's core. Every call/text/email becomes queryable data (method, outcome,
    conversation status, carrier, renewal month, objection, next action), so the
    dashboard segments the book ('Already Insured 48 · Shopping 22') and the weekly
    AI learning loop can rank scripts, timing and follow-ups. A NEW table (never
    alters leads/messages) so it's safe under create_all with no migration system."""
    __tablename__ = "conversation_outcomes"
    id: Mapped[uuid.UUID] = _uuid_pk()
    lead_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("leads.id", ondelete="CASCADE"), index=True)

    # ── The attempt ──
    attempt_number: Mapped[int | None] = mapped_column(Integer)
    method: Mapped[str] = mapped_column(String, default="call")        # call|sms|email|voicemail|linkedin|facebook|whatsapp
    outcome: Mapped[str | None] = mapped_column(String)               # answered|no_answer|busy|voicemail|wrong_number|disconnected|invalid_number
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    # If no answer — what we did instead
    voicemail_left: Mapped[bool] = mapped_column(Boolean, default=False)
    text_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    email_sent: Mapped[bool] = mapped_column(Boolean, default=False)

    # ── The conversation (if they answered) ──
    conversation_status: Mapped[str | None] = mapped_column(String, index=True)  # interested|not_interested|already_insured|shopping_around|requested_quote|needs_call_back|wrong_person|do_not_contact|language_barrier|sold|lost
    insurance_needed: Mapped[list] = mapped_column(JSONB, default=list)           # ["auto","home",...]
    objection: Mapped[str | None] = mapped_column(String)                          # price_too_high|coverage_too_low|need_spouse|...
    # Quote progress
    quote_started: Mapped[bool] = mapped_column(Boolean, default=False)
    quote_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    quote_sent: Mapped[bool] = mapped_column(Boolean, default=False)

    # ── Already insured / competitor intel (the gold) ──
    current_carrier: Mapped[str | None] = mapped_column(String)
    current_premium: Mapped[Numeric | None] = mapped_column(Numeric)
    renewal_month: Mapped[str | None] = mapped_column(String)
    future_review: Mapped[bool] = mapped_column(Boolean, default=False)
    # Not interested / shopping detail
    not_interested_reason: Mapped[str | None] = mapped_column(String)
    quotes_gathered: Mapped[int | None] = mapped_column(Integer)       # how many quotes they're comparing
    biggest_concern: Mapped[str | None] = mapped_column(String)         # price|coverage|service|claims|bundle|agent
    quote_priority: Mapped[str | None] = mapped_column(String)          # high|medium|low

    # ── What happens next ──
    next_action: Mapped[str | None] = mapped_column(String)             # call|text|email|renewal|referral|birthday|policy_review
    next_follow_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # ── Narrative + AI ──
    notes: Mapped[dict | None] = mapped_column(JSONB)                   # structured: {summary, pain_points, needs, competitors, ...}
    ai_summary: Mapped[str | None] = mapped_column(Text)
    close_probability: Mapped[int | None] = mapped_column(Integer)      # 0-100

    producer: Mapped[str | None] = mapped_column(String)               # who logged it
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True)


class Business(Base):
    """A configured business/brand — the config-driven replacement for the fixed
    business set (personal/insurance/bnb/savorymind) that used to be hard-coded in
    ~15 places. Adding a business becomes a row here (a Setup form), not a code
    change. New table → safe to create under create_all(); nothing reads it for
    behavior yet (that's a later, separate step), so this can't break sending."""
    __tablename__ = "businesses"
    id: Mapped[uuid.UUID] = _uuid_pk()
    key: Mapped[str] = mapped_column(String, unique=True, nullable=False, index=True)
    label: Mapped[str] = mapped_column(String, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Email identity
    gmail_address: Mapped[str | None] = mapped_column(String)   # the Gmail mailbox that sends
    sender_from: Mapped[str | None] = mapped_column(String)     # verified from-address (Resend/domain)
    reply_to: Mapped[str | None] = mapped_column(String)        # where replies land, if different
    business_name: Mapped[str | None] = mapped_column(String)   # brand name in signatures
    # Scheduling / content
    calendar_link: Mapped[str | None] = mapped_column(String)   # booking CTA
    newsletter_banner: Mapped[str | None] = mapped_column(String)
    content_categories: Mapped[list] = mapped_column(JSONB, default=list)  # content-factory topics
    # Lead routing
    segments: Mapped[list] = mapped_column(JSONB, default=list)  # lead segments this business owns
    lead_source: Mapped[str | None] = mapped_column(String)      # default lead source (e.g. "everquote")
    # Free-form extras so new fields don't need a column (no-migration-safe)
    extra: Mapped[dict | None] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), onupdate=func.now())


class ImportedEmailLog(Base):
    """One row per inbox email the auto lead-import poller has already processed —
    keyed by Gmail message id so a mailed-in CSV is never imported twice. New table,
    safe under create_all()."""
    __tablename__ = "imported_email_logs"
    id: Mapped[uuid.UUID] = _uuid_pk()
    gmail_message_id: Mapped[str] = mapped_column(String, unique=True, nullable=False, index=True)
    account: Mapped[str | None] = mapped_column(String)      # which mailbox it came from
    subject: Mapped[str | None] = mapped_column(String)
    category: Mapped[str | None] = mapped_column(String)     # category the leads were tagged with
    imported: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OutboundMessagePolicy(Base):
    """Immutable business limits attached to a persisted Message intent."""
    __tablename__ = "outbound_message_policies"
    message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    daily_intent: Mapped[str] = mapped_column(String(64), nullable=False)


class OutboundAttempt(Base):
    """Durable reservation committed BEFORE a provider call; never auto-expired."""
    __tablename__ = "outbound_attempts"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    recipient: Mapped[str | None] = mapped_column(String)
    account: Mapped[str | None] = mapped_column(String)
    operation_ref: Mapped[str | None] = mapped_column(String)
    claim_hash: Mapped[str | None] = mapped_column(String(64))
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    provider_id: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OutboundHold(Base):
    """One outstanding provider action per recipient/account/channel."""
    __tablename__ = "outbound_holds"
    scope: Mapped[str] = mapped_column(String(64), primary_key=True)
    attempt_key: Mapped[str] = mapped_column(String(64), nullable=False)


class OutboundQuota(Base):
    """UTC-day shared budget; attempts consume capacity even when uncertain/rejected."""
    __tablename__ = "outbound_quotas"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False)


class OutboundResolution(Base):
    """Append-only operator evidence. Resolution never dispatches another action."""
    __tablename__ = "outbound_resolutions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    attempt_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String, nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    evidence: Mapped[str] = mapped_column(Text, nullable=False)
    provider_reference: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MailboxSyncHealth(Base):
    __tablename__ = "mailbox_sync_health"
    account: Mapped[str] = mapped_column(String, primary_key=True)
    status: Mapped[str] = mapped_column(String)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_through: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scanned: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String)


class InboundWebhookReceipt(Base):
    __tablename__ = "inbound_webhook_receipts"
    event_key: Mapped[str] = mapped_column(String, primary_key=True)
    payload_hash: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="processing")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DotReviewCase(Base):
    """Research quarantine; deliberately not a Lead/Message/FollowUp queue item."""
    __tablename__ = "dot_review_cases"
    usdot: Mapped[str] = mapped_column(String(20), primary_key=True)
    # Generic JSON permits isolated SQLite tests; production uses JSONB.
    payload: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SenderSignature(Base):
    """Owned sender profile: never a global brand/default signature."""
    __tablename__ = "sender_signatures"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    mailbox: Mapped[str] = mapped_column(String, nullable=False)
    png: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    plain_text: Mapped[str] = mapped_column(Text, nullable=False)
    source_ref: Mapped[str] = mapped_column(String, nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

class Invoice(Base):
    """A client invoice — the agency's billing layer (own clients across any
    business). Status: Draft → Sent → Paid (or Overdue/Void). Totals are stored
    and recomputed from InvoiceLine rows so a read never has to sum on the fly.
    amount_paid rolls up its Payment rows so partial payments are first-class."""
    __tablename__ = "invoices"
    id: Mapped[uuid.UUID] = _uuid_pk()
    number: Mapped[str] = mapped_column(String, unique=True, index=True)  # INV-2026-0001
    business: Mapped[str] = mapped_column(String, default="insurance", index=True)
    client_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)  # origin client, if any
    client_name: Mapped[str] = mapped_column(String, nullable=False)
    client_email: Mapped[str | None] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="Draft", index=True)  # Draft|Sent|Paid|Overdue|Void
    currency: Mapped[str] = mapped_column(String, default="USD")
    issue_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date, index=True)
    subtotal: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    total: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    amount_paid: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    notes: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    lines: Mapped[list["InvoiceLine"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan")


class InvoiceLine(Base):
    """One billable line on an invoice. amount = quantity × unit_price."""
    __tablename__ = "invoice_lines"
    id: Mapped[uuid.UUID] = _uuid_pk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), index=True, nullable=False)
    description: Mapped[str] = mapped_column(String, nullable=False)
    quantity: Mapped[float] = mapped_column(Numeric(10, 2), default=1)
    unit_price: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    amount: Mapped[float] = mapped_column(Numeric(12, 2), default=0)
    invoice: Mapped["Invoice"] = relationship(back_populates="lines")


class Payment(Base):
    """A payment received against an invoice — supports partial payments."""
    __tablename__ = "invoice_payments"
    id: Mapped[uuid.UUID] = _uuid_pk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), index=True, nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    method: Mapped[str | None] = mapped_column(String)  # card|ach|check|cash|other
    reference: Mapped[str | None] = mapped_column(String)
    paid_at: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Project(Base):
    """A client engagement / delivery project — the post-sale 'are we actually
    delivering what we sold?' layer. Groups the work (ProjectTask rows) for one
    client across any business. Status is a simple delivery lifecycle; health is a
    derived at-a-glance signal (on_track|at_risk|overdue) computed from due dates
    and open task counts, not stored, so it's always honest."""
    __tablename__ = "projects"
    id: Mapped[uuid.UUID] = _uuid_pk()
    business: Mapped[str] = mapped_column(String, default="insurance", index=True)
    client_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)  # origin client, if any
    client_name: Mapped[str | None] = mapped_column(String)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    owner: Mapped[str | None] = mapped_column(String)  # who's accountable
    status: Mapped[str] = mapped_column(String, default="Active", index=True)  # Planned|Active|Blocked|Done|Cancelled
    start_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    tasks: Mapped[list["ProjectTask"]] = relationship(
        back_populates="project", cascade="all, delete-orphan")


class ProjectTask(Base):
    """One deliverable / to-do within a Project. A lightweight kanban item:
    Todo → Doing → Done, optional owner + due date."""
    __tablename__ = "project_tasks"
    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, default="Todo", index=True)  # Todo|Doing|Done
    owner: Mapped[str | None] = mapped_column(String)
    due_date: Mapped[date | None] = mapped_column(Date)
    position: Mapped[int] = mapped_column(Integer, default=0)  # order within a column
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    project: Mapped["Project"] = relationship(back_populates="tasks")


class Monitor(Base):
    """An uptime monitor — one URL to watch (a Bruno app, or a client's site). The
    scheduler probes it on its own interval; current state + all-time uptime
    counters live on the row, and the last N probes live in MonitorCheck for a
    sparkline. No new columns on existing tables — two brand-new tables only."""
    __tablename__ = "monitors"
    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String, nullable=False)
    url: Mapped[str] = mapped_column(String, nullable=False)
    business: Mapped[str | None] = mapped_column(String, index=True)  # who it's for (optional)
    method: Mapped[str] = mapped_column(String, default="GET")
    expected_status: Mapped[int] = mapped_column(Integer, default=200)
    interval_minutes: Mapped[int] = mapped_column(Integer, default=5)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_status: Mapped[str | None] = mapped_column(String)  # up|down|unknown
    last_code: Mapped[int | None] = mapped_column(Integer)
    last_latency_ms: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(String)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    checks_total: Mapped[int] = mapped_column(Integer, default=0)
    checks_up: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    checks: Mapped[list["MonitorCheck"]] = relationship(
        back_populates="monitor", cascade="all, delete-orphan")


class MonitorCheck(Base):
    """One probe result — kept as a short rolling history (pruned per monitor)."""
    __tablename__ = "monitor_checks"
    id: Mapped[uuid.UUID] = _uuid_pk()
    monitor_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("monitors.id", ondelete="CASCADE"), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String)  # up|down
    code: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(String)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    monitor: Mapped["Monitor"] = relationship(back_populates="checks")


class SeoAudit(Base):
    """A single on-page SEO audit of a URL — a point-in-time snapshot kept as
    history so you can see a page improve. Stores the computed score, the key
    extracted signals, and the list of findings as JSON. One brand-new table."""
    __tablename__ = "seo_audits"
    id: Mapped[uuid.UUID] = _uuid_pk()
    url: Mapped[str] = mapped_column(String, nullable=False, index=True)
    business: Mapped[str | None] = mapped_column(String, index=True)
    score: Mapped[int] = mapped_column(Integer, default=0)       # 0..100
    grade: Mapped[str | None] = mapped_column(String)            # A..F
    status_code: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(String)
    meta_description: Mapped[str | None] = mapped_column(Text)
    h1_count: Mapped[int] = mapped_column(Integer, default=0)
    word_count: Mapped[int] = mapped_column(Integer, default=0)
    issues: Mapped[list] = mapped_column(JSON().with_variant(JSONB, "postgresql"), default=list)
    error: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SmsOptIn(Base):
    """A direct SMS consent record captured by the public /opt-in form — the
    proof-of-consent audit trail carriers require for A2P 10DLC. One brand-new
    table; nothing here is ever auto-dialed or auto-texted without a human acting."""
    __tablename__ = "sms_opt_ins"
    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String, nullable=False)
    phone: Mapped[str] = mapped_column(String, nullable=False, index=True)
    email: Mapped[str | None] = mapped_column(String)
    message: Mapped[str | None] = mapped_column(Text)
    consent: Mapped[bool] = mapped_column(Boolean, default=True)
    consent_text: Mapped[str | None] = mapped_column(Text)  # the exact wording they agreed to
    # Server-side id of the consent wording shown on the form (web opt-ins); the
    # stored consent_text is the server's copy of that version, not browser input.
    consent_version: Mapped[str | None] = mapped_column(String)
    source: Mapped[str] = mapped_column(String, default="web_opt_in_form")
    ip: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Register new opt-in calling tables with the existing create_all lifecycle.
from .calling_capacity_models import CallHandler, CallPermit, CallReservation, CallLeadHold  # noqa: E402,F401
from .lead_intake_models import LeadIntake  # noqa: E402,F401
