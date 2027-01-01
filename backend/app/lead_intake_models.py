"""Lead intake staging table — leads pushed in by the daily feed.

A brand-new table (``create_all`` creates it; no existing table is altered).
Rows here are NEVER read by the email sender, the auto-dialer, the SMS cadence
or follow-ups: those only work ``leads`` / ``restaurants``. A staged lead
reaches outreach only when an admin releases it (see ``lead_intake.release``).
"""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


class LeadIntake(Base):
    __tablename__ = "lead_intake"
    __table_args__ = (UniqueConstraint("business", "dedupe_key", name="uq_lead_intake_business_key"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    business: Mapped[str] = mapped_column(String, nullable=False, index=True)   # insurance | bnb | savorymind | …
    segment: Mapped[str | None] = mapped_column(String)                         # commercial | personal | consulting | restaurant
    dedupe_key: Mapped[str] = mapped_column(String, nullable=False)              # email › phone › company
    source: Mapped[str] = mapped_column(String, nullable=False)                  # e.g. "sheet:B&B Global Leads Sheet"
    source_type: Mapped[str] = mapped_column(String, nullable=False)             # public_business | opted_in
    source_url: Mapped[str | None] = mapped_column(Text)                         # where the contact detail was found
    external_id: Mapped[str | None] = mapped_column(String)                      # row id in the source sheet
    name: Mapped[str | None] = mapped_column(String)
    company: Mapped[str | None] = mapped_column(String)
    title: Mapped[str | None] = mapped_column(String)
    email: Mapped[str | None] = mapped_column(String)
    phone: Mapped[str | None] = mapped_column(String)
    address: Mapped[str | None] = mapped_column(Text)
    website: Mapped[str | None] = mapped_column(String)
    category: Mapped[str | None] = mapped_column(String)
    notes: Mapped[str | None] = mapped_column(Text)
    do_not_contact: Mapped[bool] = mapped_column(Boolean, default=False)
    # staged → waiting for release · released → handed to leads/restaurants ·
    # suppressed → opt-out / DNC, never released · duplicate → already in the CRM
    status: Mapped[str] = mapped_column(String, default="staged", index=True)
    status_reason: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
