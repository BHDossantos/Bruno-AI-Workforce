"""Shared outbound email dispatch.

One place that turns a drafted message into a Gmail send/draft, honoring
``GMAIL_OUTBOUND_MODE`` plus the per-account daily cap and same-day dedupe.
Used by the agents (first touch) and the follow-up engine.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import email_template, outbound_guard
from .config import settings
from .integrations import gmail
from .models import ActionLog, Lead, Message, Restaurant

log = logging.getLogger("bruno.outreach")


def _bump_contact(db: Session, entity_type: str | None, entity_id) -> None:
    """Record that we reached out to this entity (count + timestamp)."""
    model = {"lead": Lead, "restaurant": Restaurant}.get(entity_type or "")
    if not model or not entity_id:
        return
    row = db.query(model).filter(model.id == entity_id).first()
    if row is not None:
        row.times_contacted = (row.times_contacted or 0) + 1
        row.last_contacted_at = datetime.now(timezone.utc)


def _split_name(full: str | None) -> tuple[str | None, str | None]:
    parts = (full or "").strip().split()
    if not parts:
        return None, None
    return parts[0], (" ".join(parts[1:]) or None)


def _entity_fields(db: Session, entity_type: str | None, entity_id):
    """(first, last, company, website, phone) for the lead/restaurant behind a message,
    used to enrich the lead we hand to Instantly. Best-effort; never raises."""
    if entity_type == "lead":
        row = db.query(Lead).filter(Lead.id == entity_id).first()
        if row:
            first, last = _split_name(row.owner_name)
            return first, last, row.company_name, row.website, row.phone
    elif entity_type == "restaurant":
        row = db.query(Restaurant).filter(Restaurant.id == entity_id).first()
        if row:
            first, last = _split_name(row.owner_manager)
            return first, last, row.name, row.website, row.phone
    return None, None, None, None, None


# Placeholder/sample domains that must never receive real outreach.
_PLACEHOLDER_DOMAINS = {"example.com", "example.org", "example.net", "test.com",
                        "email.com", "domain.com", "sample.com"}
_PLACEHOLDER_SUFFIXES = (".invalid", ".local", ".test", ".example")


def is_real_email(addr: str | None) -> bool:
    """True only for a plausibly-real, deliverable address (not sample data)."""
    a = (addr or "").strip().lower()
    if "@" not in a or a.count("@") != 1:
        return False
    domain = a.split("@", 1)[1]
    if not domain or "." not in domain:
        return False
    if domain in _PLACEHOLDER_DOMAINS:
        return False
    return not any(domain.endswith(s) for s in _PLACEHOLDER_SUFFIXES)


def purge_placeholder_records(db: Session) -> dict:
    """Remove synthetic/sample data with placeholder emails (example.com, .test, …):
    suppress any pending drafts to them and delete the fake Lead/Contact/Restaurant
    rows. These were fabricated to top up lead counts; they can't receive mail (they
    bounce) and only waste ESP quota. Idempotent — a no-op once the book is clean.
    Best-effort and safe to run on every boot."""
    from sqlalchemy import or_
    from .models import Contact, Lead, Message, Restaurant

    def _email_is_placeholder(col):
        pats = [col.ilike(f"%@{d}") for d in _PLACEHOLDER_DOMAINS]
        pats += [col.ilike(f"%{s}") for s in _PLACEHOLDER_SUFFIXES]
        return or_(*pats)

    result = {"drafts_suppressed": 0, "leads": 0, "contacts": 0, "restaurants": 0}
    try:
        # 1) Suppress pending outbound drafts to placeholder addresses (never send).
        result["drafts_suppressed"] = (
            db.query(Message)
            .filter(Message.direction == "outbound",
                    Message.status.in_(["Drafted", "Approved"]),
                    _email_is_placeholder(Message.to_email))
            .update({Message.status: "Suppressed"}, synchronize_session=False))
        # 2) Delete the fabricated records themselves (placeholder emails are fake).
        for key, model in (("leads", Lead), ("contacts", Contact), ("restaurants", Restaurant)):
            result[key] = (db.query(model)
                           .filter(_email_is_placeholder(model.email))
                           .delete(synchronize_session=False))
        db.commit()
    except Exception:
        db.rollback()
        raise
    if any(result.values()):
        log.info("Placeholder purge: %s", result)
    return result


def _day_start():
    return datetime.combine(date.today(), datetime.min.time(), tzinfo=timezone.utc)


def sent_today_count(db: Session, account: str | None = None) -> int:
    """Emails actually sent today. Per-account when account is given, else GLOBAL
    across all accounts (used for the provider-wide daily send cap)."""
    q = db.query(func.count()).select_from(Message).filter(Message.sent_at >= _day_start())
    if account is not None:
        q = q.filter(Message.from_account == account)
    return q.scalar() or 0


def effective_cap(db: Session, account: str) -> int:
    """Daily send cap with deliverability warmup: a fresh mailbox starts low and
    ramps up, so it isn't flagged as spam. Reaches the full cap over time."""
    cap = settings.gmail_daily_send_cap
    if not settings.email_warmup_enabled:
        return cap
    first = db.query(func.min(Message.sent_at)).filter(
        Message.from_account == account, Message.sent_at.isnot(None)).scalar()
    days = (date.today() - first.date()).days if first else 0
    return min(cap, settings.email_warmup_start + settings.email_warmup_step * max(0, days))


def already_contacted_today(db: Session, to_email: str) -> bool:
    return db.query(Message).filter(
        Message.to_email == to_email, Message.sent_at >= _day_start(),
    ).first() is not None


def _log(db: Session, actor: str, action: str, msg: Message, **detail) -> None:
    db.add(ActionLog(actor=actor, action=action, entity="message",
                     entity_id=str(msg.id), detail=detail or None))


def _configured_esps() -> list:
    """Configured email ESPs in PREFERENCE order — Resend first (primary), then
    SendGrid (overflow/failover). Resend's daily quota is far higher (≈2000/day vs
    SendGrid's ≈100/day free), so it should carry the bulk; SendGrid only takes a
    send when Resend rejects it (over quota / error). Both expose the same interface
    (is_configured/from_for/replyto_for/send_with_error) so they're interchangeable."""
    from .integrations import resend, sendgrid
    esps = []
    if resend.is_configured():
        esps.append(resend)        # primary
    if sendgrid.is_configured():
        esps.append(sendgrid)      # secondary / overflow
    return esps


def _send_via_esps(to_email: str, subject: str | None, html: str | None,
                   account: str) -> tuple[str | None, str | None]:
    """Send through the configured ESPs in preference order (Resend primary → SendGrid
    overflow). Tries the primary first and only falls through to the next when it
    fails (e.g. Resend over its daily quota), so the high-limit provider carries the
    volume and the low-limit one is a backup. Returns (message_id, error) with exactly
    one set; (None, None) when NO ESP is configured (caller falls back to Gmail)."""
    last_err = None
    for esp in _configured_esps():
        frm = esp.from_for(account)
        mid, err = esp.send_with_error(to_email, subject or "", html or "",
                                       from_email=frm, reply_to=esp.replyto_for(account, frm))
        if mid:
            return mid, None
        last_err = err
        if not isinstance(err, outbound_guard.RejectedDelivery):
            return None, err or "Provider outcome unknown; reconcile before retrying."
    return None, last_err


def _deliver_once(to_email: str, subject: str | None, body: str | None,
            account: str = "insurance") -> tuple[str | None, str | None]:
    """Deliver one email NOW via the best available channel, returning
    (message_id, error_reason).

    Order: Resend, SendGrid, then the account's Gmail mailbox. Overflow is
    permitted only after explicit rejection; ambiguous outcomes stop delivery.
    """
    # HARD GUARD: never send to a placeholder/sample address (example.com, .test, …).
    # These are synthetic/demo records; delivering to them wastes ESP quota and
    # generates bounce/delivery-error mail. Refuse at the single delivery chokepoint
    # so EVERY caller (flush, Outbox button, EverQuote flush, sales agent) is covered.
    if not is_real_email(to_email):
        return None, "Not sent — placeholder/sample address (e.g. example.com), never delivered."
    cleaned = email_template.clean_body(body)
    # HARD GUARD: never send a blank email. An empty (or stripped-to-empty) body
    # would go out as a fully blank message — spammy and reputation-damaging (leads
    # reply "I got 2 blank emails from you"). Refuse instead, so the caller can flag
    # it for a real draft rather than burning a send.
    if email_template.is_blank(cleaned):
        return None, "Not sent — the email body was empty (blank email blocked)."
    html = email_template.render(cleaned, account)
    # 1) ESP pool — Resend + SendGrid, spread across both (higher combined limit).
    mid, esp_err = _send_via_esps(to_email, subject, html, account)
    if mid:
        return mid, None
    # 2) The account's Gmail mailbox.
    if esp_err and not isinstance(esp_err, outbound_guard.RejectedDelivery):
        return None, esp_err
    if gmail.is_configured(gmail.effective_account(account)):
        return gmail.send_with_error(to_email, subject or "", body or "", account=account)
    return None, (esp_err
                  or f"No delivery channel configured for '{account}' "
                     "(connect Resend/SendGrid or a Gmail mailbox)")


def deliver(to_email: str, subject: str | None, body: str | None,
            account: str = "insurance", *, operation_key: str | None = None,
            replay_accepted: bool = True, daily_intent: str | None = None):
    if not is_real_email(to_email) or email_template.is_blank(email_template.clean_body(body)):
        return None, "Not sent — empty/blank body or placeholder/sample recipient."
    if not can_deliver(account):
        return outbound_guard.no_attempt("Not sent — no delivery channel configured.", "configuration")
    # Legacy callers without a message identity get permanent content deduplication.
    # Explicit intents should pass a stable message ID (never a fresh retry UUID).
    operation = operation_key or outbound_guard.digest(subject, body)
    return outbound_guard.invoke("email", to_email, account, operation,
                                 [subject, body],
                                 lambda: _deliver_once(to_email, subject, body, account),
                                 replay_accepted=replay_accepted, daily_intent=daily_intent)


def can_deliver(account: str = "insurance") -> bool:
    """True if any channel can deliver for this account (Resend, SendGrid, or Gmail)."""
    from .integrations import resend, sendgrid
    return resend.is_configured() or sendgrid.is_configured() or gmail.is_configured(gmail.effective_account(account))


def _email_sent_today(db: Session) -> int:
    """How many emails the domain has already sent today (all accounts). Used to
    hold total daily volume under the send cap — Gmail/Outlook flag a domain on the
    day's TOTAL, so this counts everything, not just one account's drafts."""
    from datetime import time as _time
    start = datetime.combine(datetime.now(timezone.utc).date(), _time.min, tzinfo=timezone.utc)
    try:
        return (db.query(Message)
                .filter(Message.direction == "outbound", Message.status == "Sent",
                        Message.sent_at >= start, Message.to_email.like("%@%"))
                .count())
    except Exception:  # pragma: no cover - defensive
        return 0


def daily_send_cap() -> int:
    """The email cap for TODAY. During the initial warm-up ramp
    (``email_rampup_schedule`` from ``email_rampup_start``) it follows that day's
    number so a fresh domain clears a backlog without spiking; once the ramp is
    over it settles to the steady ``email_daily_send_cap``."""
    start = (settings.email_rampup_start or "").strip()
    sched = [int(x) for x in (settings.email_rampup_schedule or "").split(",") if x.strip()]
    if start and sched:
        try:
            days = (datetime.now(timezone.utc).date() - date.fromisoformat(start)).days
        except ValueError:
            days = -1
        if 0 <= days < len(sched):
            return max(0, sched[days])
    return max(0, settings.email_daily_send_cap)


def send_email_drafts(db: Session, *, limit: int = 25, account: str | None = None) -> dict:
    """Send drafted/approved outbound emails in the operator's priority order:
    new HOT & uncontacted → HOT needing follow-up → WARM → COLD (dead last), and
    within a tier the oldest draft first for fair pacing. Shared by the manual
    'Send drafts' button AND the auto-outreach cron. Returns sent/failed counts +
    the real failure reasons.

    Total emails/day are held under ``daily_send_cap()`` (ramp-aware) so a new
    sending domain never spikes and gets spam-flagged — both the autopilot and the
    manual button pass through here, so the cap holds regardless of how it's sent."""
    from sqlalchemy import and_

    from . import lead_temperature

    # Cap the batch to whatever daily headroom is left, so the day's TOTAL stays
    # under the (ramp-aware) send cap no matter how many times this runs.
    cap = daily_send_cap()
    remaining = max(0, cap - _email_sent_today(db))
    if remaining <= 0:
        return {"sent": 0, "failed": 0, "considered": 0, "daily_cap": cap,
                "sent_today": _email_sent_today(db),
                "errors": [f"Daily send cap reached ({cap}/day) — protects your domain's "
                           "reputation. More will send tomorrow."]}
    batch = max(1, min(limit, remaining, 300))

    q = (db.query(Message)
         .outerjoin(Lead, and_(Message.entity_type == "lead", Message.entity_id == Lead.id))
         # channel=="email" ONLY — SMS drafts store the recipient PHONE in to_email, so
         # without this filter the email sender would deliver the text body to the phone
         # number as if it were an email address (a text arriving as an email).
         .filter(Message.channel == "email",
                 Message.direction == "outbound", Message.to_email.isnot(None),
                 Message.status.in_(["Drafted", "Approved"])))
    if account:
        q = q.filter(Message.from_account == account)
    msgs = (q.order_by(*lead_temperature.send_priority_order(Lead, Message))
            .limit(batch).with_for_update(of=Message, skip_locked=True).all())

    sent = failed = skipped_blank = suppressed_fake = 0
    errors: list[str] = []
    for m in msgs:
        # Placeholder/sample recipients (example.com, .test, …) are synthetic demo
        # data — pull them OUT of the queue entirely (status → "Suppressed") so they
        # never send, never bounce, and never retry every flush burning API calls.
        if not is_real_email(m.to_email):
            m.status = "Suppressed"
            suppressed_fake += 1
            failed += 1  # held back = not sent; keep sent+failed==considered
            continue
        # Never send a blank email. Pull empty-body drafts OUT of the send queue
        # (status → "Needs Review") so they don't go out blank or retry forever, and
        # are visible for a real draft to be written.
        if email_template.is_blank(email_template.clean_body(m.body)):
            m.status = "Needs Review"
            skipped_blank += 1
            failed += 1  # held back = not sent; keep sent+failed==considered
            continue
        if not can_deliver(m.from_account):
            failed += 1
            reason = f"No delivery channel for '{m.from_account}' — connect Resend or a Gmail mailbox"
            if reason not in errors:
                errors.append(reason)
            continue
        mid, err = deliver(m.to_email, m.subject, m.body, account=m.from_account,
                           operation_key=f"message:{m.id}")
        if mid:
            m.provider_id = mid
            m.approved = True
            m.status = "Sent"
            m.sent_at = datetime.now(timezone.utc)
            sent += 1
        else:
            if not outbound_guard.retryable_without_reconciliation(err):
                m.status = "Needs Review"
            failed += 1
            if err and err not in errors:
                errors.append(err)
    if skipped_blank:
        errors.append(f"{skipped_blank} blank draft(s) held back for review (not sent).")
    if suppressed_fake:
        errors.append(f"{suppressed_fake} placeholder/sample address(es) suppressed (never sent).")
    db.commit()
    return {"sent": sent, "failed": failed, "skipped_blank": skipped_blank,
            "suppressed_fake": suppressed_fake,
            "considered": len(msgs), "errors": errors[:3],
            "daily_cap": cap, "sent_today": _email_sent_today(db)}


def dispatch_email(db: Session, *, entity_type: str, entity_id, to_email: str | None,
                   subject: str | None, body: str | None, account: str = "personal",
                   actor: str = "system", force_draft: bool = False,
                   autonomous: bool = True, intent_key: str | None = None) -> Message:
    """Create a Message and route it via Gmail per the configured mode.

    force_draft keeps it a draft regardless of GMAIL_OUTBOUND_MODE (used for
    replies, which a human should review before sending).

    autonomous=True (the default, used by agents/cron) means: in semi/manual mode
    the message is drafted and waits for approval. Explicit user actions (approval
    queue, manual 'send' buttons) pass autonomous=False so they send immediately."""
    # Pick up any Gmail/data credentials connected via the in-app Setup page — even
    # if THIS process/instance started before they were saved (multi-instance safe).
    try:
        from . import runtime_config
        runtime_config.apply_to_settings(db)
    except Exception:  # never let config refresh block a send
        pass
    # Insurance relay through the personal mailbox (Thrust reply-to). Enabled when
    # the user flips the toggle, OR AUTOMATICALLY when the insurance mailbox has no
    # sender of its own but the personal mailbox can send — so business-insurance
    # outreach goes out on autopilot without any extra setup. Replies still land in
    # the Thrust inbox via Reply-To.
    try:
        from . import control
        if account == gmail.INSURANCE and (
            control.insurance_relay_via_personal(db)
            or (gmail.is_configured(gmail.PERSONAL)
                and not gmail.has_own_credentials(gmail.INSURANCE))
        ):
            settings.insurance_via_personal_reply_to = True
    except Exception:  # never let a toggle lookup block a send
        pass
    body = email_template.clean_body(body)  # strip AI placeholders/sign-offs once
    from uuid import UUID
    # A business intent survives retries, generated-copy changes and UTC rollover.
    # Follow-ups and other distinct touches supply their own stable intent key.
    daily_intent = "first-touch" if intent_key is None and entity_type in ("lead", "restaurant", "contact") else None
    purpose = intent_key or (f"first-touch:{entity_type}:{entity_id}"
                             if entity_type in ("lead", "restaurant", "contact") and entity_id
                             else outbound_guard.digest(entity_type, str(entity_id), subject, body))
    identity = outbound_guard.digest("email-intent", (to_email or "").strip().lower(), purpose)
    message_id = UUID(identity[:32])
    outbound_guard.persist_message_intent(dict(id=message_id, channel="email", direction="outbound",
               entity_type=entity_type, entity_id=entity_id, to_email=to_email,
               from_account=account, subject=subject, body=body, status="Drafted", approved=False),
               daily_intent=daily_intent)
    msg = db.query(Message).filter(Message.id == message_id).populate_existing().with_for_update().one()
    if msg.status not in ("Drafted", "Approved"):
        return msg
    # Retrying a draft preserves the original payload/account and operation key.
    to_email, account, subject, body = msg.to_email, msg.from_account, msg.subject, msg.body

    # HARD GUARD: never send a blank email. If the body is empty (or stripped to
    # empty), hold it for review instead of blasting a blank message that makes a
    # lead reply "I got 2 blank emails from you".
    if email_template.is_blank(body):
        msg.status = "Needs Review"
        _log(db, actor, "send_skipped_blank", msg, to=to_email)
        db.commit()
        return msg

    from .integrations import resend, sender, sendgrid
    # A sender is anything that can deliver: Resend or SendGrid (own-domain APIs), a
    # campaign engine (Instantly/Smartlead), or Gmail. Only draft if NONE is set up.
    if not to_email or not (resend.is_configured() or sendgrid.is_configured()
                            or gmail.is_configured(gmail.effective_account(account)) or sender.is_configured()):
        return msg  # nothing to send to / no sender configured — keep as stored draft
    if not is_real_email(to_email):
        # Never email sample/placeholder data — keep it as a draft only.
        _log(db, actor, "send_skipped_synthetic", msg, to=to_email)
        return msg

    from . import control
    if control.is_paused_safe(db):
        # Emergency stop engaged — keep everything as a draft, send nothing.
        _log(db, actor, "send_skipped_paused", msg, to=to_email)
        return msg
    # Semi-auto / manual mode: agent- and cron-initiated sends DRAFT and wait for
    # the user to approve in the Approval Queue. Only full-auto mode auto-sends.
    # Explicit user actions (approval, manual buttons) pass autonomous=False → send.
    # EXCEPTION: with Outreach Autopilot on, SALES outreach (cold leads + their
    # follow-ups) auto-sends even in semi mode — the lead machine runs on its own,
    # while content still waits for approval.
    outreach_auto = (entity_type in ("lead", "restaurant", "contact")
                     and control.outreach_autopilot(db))
    if autonomous and control.get_mode(db) != "auto" and not outreach_auto:
        _log(db, actor, "email_drafted_semi", msg, to=to_email)
        return msg

    # Provider hand-off: when a dedicated engine (Instantly/Smartlead) is connected,
    # push the lead into its campaign, which sends + follows up + warms across its own
    # inboxes. We pass our AI-written body as the personalization variable. The
    # provider paces itself, so OUR daily cap doesn't apply here. This is the durable
    # path for cold email at volume.
    if not force_draft and sender.is_configured() and entity_type in ("lead", "restaurant", "contact"):
        first = last = company = website = phone = None
        try:
            first, last, company, website, phone = _entity_fields(db, entity_type, entity_id)
        except Exception:
            pass
        def enroll():
            ok = sender.add_lead(email=to_email, first_name=first, last_name=last,
                                 company_name=company, website=website, phone=phone,
                                 personalization=body)
            return (sender.name() or "provider", None) if ok else (None, "Enrollment outcome unknown")
        enrollment, _error = outbound_guard.invoke(
            "campaign", to_email, account, f"message:{msg.id}", [body, first, last, company], enroll,
            replay_accepted=True, daily_intent=daily_intent)
        if enrollment:
            msg.provider_id = sender.name() or "provider"
            msg.approved = True
            msg.status = "Sent"
            msg.sent_at = datetime.now(timezone.utc)
            _bump_contact(db, entity_type, entity_id)
            _log(db, actor, "email_sent_provider", msg, to=to_email, account=sender.name())
            try:
                from . import newsletters
                newsletters.subscribe_on_outreach(db, entity_type, entity_id, to_email)
            except Exception:
                pass
        else:
            if not outbound_guard.retryable_without_reconciliation(_error):
                msg.status = "Needs Review"
            _log(db, actor, "provider_handoff_failed", msg, to=to_email)
        return msg

    # Normalize the configured mode: only the three known values are valid;
    # anything else (e.g. a stray env var like "15") must NOT silently disable
    # sending — default unknown values to "send" since auto-send is the intent.
    configured = (settings.gmail_outbound_mode or "send").strip().lower()
    if configured not in ("send", "send_on_approve", "draft"):
        configured = "send"
    mode = "draft" if force_draft else configured
    if mode == "send" and already_contacted_today(db, to_email):
        _log(db, actor, "send_skipped_duplicate", msg, to=to_email)
        return msg
    # Gmail mailboxes are capped per-account with a warmup ramp. Resend (own domain)
    # paces itself, but we still hold the day's total under the same cap.
    _cap, _sent = effective_cap(db, account), sent_today_count(db, account)
    if mode == "send" and _sent >= _cap:
        mode = "draft"  # hit the daily cap — degrade to a draft

    html = email_template.render(body, account)  # consistent template + compliant footer
    if mode == "send":
        # Explicit rejection can advance to the next configured provider.
        # Ambiguous outcomes hold the recipient for manual reconciliation.
        mid, send_err = deliver(to_email, subject, body, account=account,
                                operation_key=f"message:{msg.id}",
                                replay_accepted=True, daily_intent=daily_intent)
        if mid:
            msg.provider_id = mid
            msg.approved = True
            msg.status = "Sent"
            msg.sent_at = datetime.now(timezone.utc)
            _bump_contact(db, entity_type, entity_id)  # track reach-out count
            _log(db, actor, "email_sent", msg, to=to_email, account=account)
            # Add people we ACTUALLY emailed to their funnel newsletter (CAN-SPAM:
            # every issue has an unsubscribe link). Only on a real send — never for
            # drafts/paused/capped/unapproved, so we never subscribe someone we
            # didn't email.
            try:
                from . import newsletters
                newsletters.subscribe_on_outreach(db, entity_type, entity_id, to_email)
            except Exception:
                pass
        else:
            if not outbound_guard.retryable_without_reconciliation(send_err):
                msg.status = "Needs Review"
            # Acceptance may be unknown; do not re-enqueue automatically.
            _log(db, actor, "email_send_failed", msg, to=to_email, detail=send_err)
    else:  # draft / send_on_approve
        did = gmail.create_draft(to_email, subject or "", html or "", account=account)
        if did:
            msg.provider_id = did
            _log(db, actor, "email_drafted", msg, to=to_email, account=account)
    return msg
