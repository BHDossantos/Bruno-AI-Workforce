"""APScheduler setup — the always-on 24/7 engine.

This drives the ENTIRE business autonomously from a single long-running process:
every agent on its daily cron PLUS the per-platform content loops, publishing,
lead passes, auto-outreach, newsletters, music releases, follow-ups, inbound
sync and the weekly board report. With this running, the only operational
requirement for full autonomy is:

  • deploy with at least one always-on instance (Cloud Run: --min-instances=1),
    so the scheduler isn't reaped when the service scales to zero, and
  • set OPENAI_API_KEY so the content/outreach can actually be written.

Scheduled jobs take PostgreSQL advisory locks across instances: one per job plus
one per sending lane it uses (see _JOB_LANES), so independent jobs run side by side
while jobs on the same channel stay serialized. Durable provider
reservations protect supported email/auto-call paths. External cron routes and other
providers need their own guards; this is not an exactly-once delivery guarantee.
"""
from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from .agents import AGENTS
from .config import settings
from .database import SessionLocal

log = logging.getLogger("bruno.scheduler")
_scheduler: BackgroundScheduler | None = None

# Insurance-only autonomy (AUTONOMY_PROFILE=insurance) runs just these — every
# other agent/job (music, bnb, savorymind, instagram, job-hunter, foundation,
# content publishing, board report…) is skipped so it stops burning AI spend.
_INSURANCE_AGENTS = {"insurance", "commercial_finder", "home_finder", "auto_finder",
                     "homeowner", "referral_partner", "follow_up_agent", "review_referral"}
_INSURANCE_JOBS = {"client_autoscale", "leads", "auto_outreach", "flush_drafts",
                   "followups", "sms_followups", "booking_nudges", "lifecycle",
                   "outreach_digest", "refresh_tokens", "selfcheck", "referrals",
                   "auto_dial", "everquote_drafts", "delivery_watchdog"}


def _insurance_only() -> bool:
    """True when insurance is the ONLY business switched on — the lean default. Once
    any other business is toggled on (Setup → Businesses), this is False and the
    other-business outreach paths open up."""
    from . import businesses
    return businesses.enabled() == {"insurance"}


def scheduled_plan() -> tuple[dict, dict]:
    """(agents, jobs) that WOULD be scheduled given which businesses are switched on.
    Pure/testable — start_scheduler registers exactly these. Each agent/job is gated
    by its business (app/businesses.py); shared infra jobs always run."""
    from . import businesses
    agents = {k: v for k, v in AGENTS.items() if businesses.agent_enabled(k)}
    jobs = {k: v for k, v in _JOBS.items() if businesses.job_enabled(k)}
    return agents, jobs


# Which sending "lanes" each scheduled job can use. Jobs that share a lane never run
# at the same time (on any instance), so two workers can't message the same people
# on the same channel concurrently — the protection the old single global lock gave.
# Jobs with no lane (health checks, bookkeeping, imports of stats) only exclude
# themselves, so a long lead run no longer starves them. A job missing from this map
# (e.g. one added later) gets ALL lanes: the old, fully serialized behaviour.
_EMAIL, _SMS, _CALL, _SOCIAL = "email", "sms", "call", "social"
_ALL_LANES = (_EMAIL, _SMS, _CALL, _SOCIAL)
_JOB_LANES: dict[str, tuple[str, ...]] = {
    # The daily CEO cycle runs many agents (outreach and social): fully serialized.
    "ceo_daily": _ALL_LANES,
    # Lead sourcing + cold email (the lead agents dispatch email only).
    "leads": (_EMAIL,),
    "followups": (_EMAIL,),          # email sends; SMS/calls are only queued as drafts/tasks
    "booking_nudges": (_EMAIL,),
    "newsletters": (_EMAIL,),
    "referrals": (_EMAIL,),
    # Email + text senders.
    "auto_outreach": (_EMAIL, _SMS),     # warm contacts can be texted
    "flush_drafts": (_EMAIL, _SMS),
    "everquote_drafts": (_EMAIL, _SMS),  # drafting can trigger the instant first-touch send
    "inbound_sync": (_EMAIL, _SMS),      # AI reply + warm text to repliers
    "lead_inbox": (_EMAIL, _SMS),        # an EverQuote import sends the first touch
    "sms_followups": (_SMS,),
    # Calling (auto-dial can also send a text).
    "auto_dial": (_CALL, _SMS),
    "everquote_cadence": (_CALL, _SMS),
    # Social publishing.
    "platform_loops": (_SOCIAL,),
    "publish_content": (_SOCIAL,),
    "publish_blog": (_SOCIAL,),
    "linkedin_founder": (_SOCIAL,),
    "music_releases": (_SOCIAL,),
    # No outbound to leads/customers: only exclude themselves.
    "client_autoscale": (),
    "lifecycle": (),
    "outreach_digest": (),   # emails the operator only
    "board_report": (),
    "refresh_tokens": (),
    "content_metrics": (),
    "selfcheck": (),
    "delivery_watchdog": (),
    "auto_apply": (),
    "billing_sweep": (),
    "uptime_checks": (),
}


def _lanes_for(label: str) -> tuple[str, ...]:
    if label.startswith("agent:"):
        # Agents email via the dispatcher (none texts or calls directly); some post
        # to social, so they hold both of those lanes.
        return (_EMAIL, _SOCIAL)
    return _JOB_LANES.get(label, _ALL_LANES)


def _with_db(fn, label: str):
    """Run a worker with a fresh DB session, failure-isolated. Skips entirely when
    the Emergency Stop is engaged. Holds the job's own lock plus its sending lanes
    (see _JOB_LANES) and caps map-based lead sourcing at
    LEAD_SOURCING_TIME_LIMIT_SECONDS so one slow job can't hold a lane for hours."""
    db = SessionLocal()
    try:
        from . import control
        if control.is_paused_safe(db):
            log.info("Skipping %s — agents paused (emergency stop)", label)
            return None
        from .integrations import osm_leads
        from .outbound_guard import scheduler_slot
        lanes = _lanes_for(label)
        with scheduler_slot(label, lanes) as acquired:
            if not acquired:
                log.info("Skipping %s — another scheduled worker is active (same job or "
                         "lane: %s)", label, ", ".join(lanes) or "none")
                return None
            with osm_leads.time_budget(settings.lead_sourcing_time_limit_seconds):
                return fn(db)
    except Exception:  # pragma: no cover - defensive; one job must never break others
        log.exception("Scheduled job %s failed", label)
    finally:
        db.close()


def _run_agent(key: str) -> None:
    _with_db(lambda db: AGENTS[key](db).run(), f"agent:{key}")


# ── Whole-business workers (mirror the /cron/* endpoints, no token needed) ─────
def _run_ceo(db):
    from . import alerts, commanders
    result = commanders.run_ceo(db)
    alerts.check_run("daily cycle", result)
    return result


def _run_platform_loops(db):
    from . import platform_loops
    return platform_loops.run_all(db)


def _publish_due(db):
    from . import content_factory
    return content_factory.publish_due(db)


def _publish_blog_due(db):
    from . import content_factory
    return content_factory.publish_blog_due(db)


def _run_leads(db):
    """Lead-gen + cold-email pass for every outreach business (4×/day).
    Insurance-only mode drops the SavoryMind/BnB passes."""
    from . import businesses
    keys = ["commercial_finder", "home_finder", "auto_finder", "insurance", "referral_partner"]
    if businesses.is_on("savorymind"):
        keys.append("savorymind")
    if businesses.is_on("bnb"):
        keys.append("bnbglobal")
    out = {}
    for key in keys:
        cls = AGENTS.get(key)
        if cls:
            try:
                out[key] = cls(db).run()
            except Exception as exc:  # one agent must not stop the rest
                out[key] = {"error": str(exc)}
    return out


def _auto_outreach(db):
    from . import bulk_outreach, contacts_outreach
    # Insurance-only pauses the OTHER businesses' cold email (restaurants / consulting
    # "A quick idea for…"), which would otherwise send from the insurance domain and
    # hurt its reputation — but it must NOT pause insurance's own leads. Any imported
    # insurance lead (e.g. a DOT commercial list) still needs its first email sent
    # automatically; from there it enrolls in the multi-touch cadence and the
    # auto-dialer works it in parallel. EverQuote leads are drafted by everquote_drafts
    # and skipped here by dispatch_leads' own guard, so no lead is double-sent. Scope to
    # the insurance segments so no consulting/restaurant lead goes out from this domain.
    if _insurance_only():
        return {seg: bulk_outreach.dispatch_leads(db, segment=seg)
                for seg in ("commercial", "personal", "referral_partner")}
    return {
        "leads": bulk_outreach.dispatch_leads(db),
        "restaurants": bulk_outreach.dispatch_restaurants(db),
        "contacts": contacts_outreach.run(db),
    }


def _everquote_drafts(db):
    """Draft the first-touch email + SMS for any EverQuote lead that doesn't have
    one yet — the opener that dispatch_leads/flush_drafts expect to already exist.
    New leads are drafted on import; this sweep catches the backlog + any that
    slipped, so no in-market lead ever sits with no outreach queued. Idempotent."""
    from . import everquote
    return everquote.personalize_batch(db)


def _flush_hot_drafts(db):
    """Auto-send the personalized DRAFTED emails + texts — HOT LEADS FIRST — so a
    fresh EverQuote lead gets its first touch on its own instead of waiting for a
    manual 'Send drafts' click. Only fires when the operator has enabled auto-send
    (full-auto mode OR Outreach Autopilot); otherwise the drafts wait for review.
    Bounded per run + compliance-gated (daily cap, texting hours, opt-out) so it
    paces itself and protects deliverability."""
    from . import control, outreach, sms_engine
    if control.is_paused_safe(db):
        return {"skipped": "paused"}
    if control.get_mode(db) != "auto" and not control.outreach_autopilot(db):
        return {"skipped": "auto-send off (turn on Outreach Autopilot to enable)"}
    # Email: 50/run × 24 hourly runs (round-the-clock) = up to 1200/day of capacity,
    # held under the ramp-aware daily cap by send_email_drafts — so the day's volume
    # spreads across all 24 hours (email has no legal quiet-hours; smooth 24/7 sending
    # is BETTER for deliverability than daytime bursts) and never exceeds the cap.
    # Text: send_sms_drafts self-gates to the legal 8am–9pm window (TCPA), so texts only
    # go out during legal hours even though this now runs around the clock for email.
    # Insurance-only: send ONLY insurance drafts so any leftover other-business
    # drafts in the queue never go out from the insurance domain.
    acct = "insurance" if _insurance_only() else None
    return {
        "email": outreach.send_email_drafts(db, limit=50, account=acct),
        "sms": sms_engine.send_sms_drafts(db, limit=25, account=acct),
    }


def _run_newsletters(db):
    from . import newsletters
    return newsletters.run(db)


def _run_music_releases(db):
    from . import music_release
    return music_release.run_due(db)


def _run_referrals(db):
    from . import referrals
    return referrals.run(db)


def _run_board_report(db):
    from . import board_report
    return board_report.build(db)


def _refresh_tokens(db):
    from .integrations import oauth_refresh
    return oauth_refresh.refresh_all(db)


def _sync_content_metrics(db):
    from . import content_analytics
    return content_analytics.sync_metrics(db)


def _sync_inbound(db):
    from .inbound import sync_replies
    return sync_replies(db)


def _run_lead_inbox(db):
    from . import lead_inbox
    return lead_inbox.scan_and_import(db)


def _run_followups(db):
    from . import lead_sequence
    from .followups import process_due_followups
    # Enroll any newly-contacted lead into the multi-touch cadence (hot first),
    # then execute everything due across email / SMS / call today.
    enrolled = lead_sequence.enroll_active_leads(db)
    processed = process_due_followups(db)
    return {"enrolled": enrolled, **processed}


def _run_sms_followups(db):
    """Text emailed-but-silent leads — only when the operator has enabled it
    (needs A2P). No-op otherwise, so it never texts unexpectedly on deploy."""
    from . import sms_followups
    if not sms_followups.is_enabled():
        return {"skipped": "sms follow-up disabled"}
    return sms_followups.run(db)


def _run_lifecycle(db):
    from . import lead_lifecycle
    return lead_lifecycle.run(db)


def _run_booking_nudges(db):
    from . import booking_nudge
    return booking_nudge.run(db)


def _run_outreach_digest(db):
    from . import outreach_digest
    return outreach_digest.send(db)


def _run_selfcheck(db):
    from . import selfcheck
    return selfcheck.run(db)


def _run_delivery_watchdog(db):
    from . import delivery_watchdog
    return delivery_watchdog.run(db)


def _run_auto_apply(db):
    from . import autoapply
    return autoapply.run_auto_apply(db)


def _run_client_autoscale(db):
    from . import client_goal
    return client_goal.autoscale(db)


def _run_linkedin_founder(db):
    from . import linkedin_founder
    return linkedin_founder.run(db)


def _run_billing_sweep(db):
    # Flip past-due Sent invoices to Overdue, hands-free (no human click).
    from . import billing
    return billing.overdue_sweep(db)


def _run_uptime_checks(db):
    # Probe every enabled monitor whose interval has elapsed.
    from . import uptime
    return uptime.run_due(db)


def _run_everquote_cadence(db):
    from . import everquote_cadence
    return everquote_cadence.run(db, per_run_limit=1)


def _run_auto_dial(db):
    # per_run_limit=1 → one call per minute (paced, human), starting at 8am; the
    # daily total is still bounded by AUTO_DIAL_DAILY_CAP.
    from . import auto_dial
    return auto_dial.run(db, per_run_limit=1)


# job_id -> (worker, cron expression). These run the marketing/advertising/sales
# engine around the clock so the platform operates without any external scheduler.
_JOBS: dict[str, tuple] = {
    # Full CEO → Commander → Agent cycle each morning (rolls up objectives).
    "ceo_daily":        (_run_ceo, "0 6 * * *"),
    # Content cadence: top every platform up to its daily target, 4×/day.
    "platform_loops":   (_run_platform_loops, "0 7,11,15,19 * * *"),
    # Publish scheduled social posts that are due — hourly so timed posts go out.
    "publish_content":  (_publish_due, "5 * * * *"),
    # Publish approved blog posts to Medium daily.
    "publish_blog":     (_publish_blog_due, "20 12 * * *"),
    # Size the outreach machine to the daily client target before sourcing starts,
    # so the day's lead + send volume is calibrated to actually hit the goal.
    "client_autoscale": (_run_client_autoscale, "30 5 * * *"),
    # Lead sourcing + cold email, 4×/day (insurance + SavoryMind + BnB Global).
    "leads":            (_run_leads, "0 8,12,16,20 * * *"),
    # Auto-dial the Call List hands-free, ONE call per minute starting at 8am (paced
    # so it's human, not a burst) until the daily cap — live answers transfer to your
    # cell, voicemail gets the recorded drop. Every minute 8am-8:59pm local; each run
    # places 1 and stops once today's cap is hit. Gated by Outreach Autopilot +
    # compliance rails (opt-out, 8am-9pm window, daily cap, cooldown).
    "auto_dial":        (_run_auto_dial, "* 8-20 * * *"),
    # EverQuote priority cadence: call AND text every EverQuote lead TWICE a day —
    # a morning wave (from 8am ET) and an afternoon wave (from 3pm ET). Runs every
    # minute in-window (one lead/run, paced); the module self-gates to the two waves
    # and dedupes against all outbound activity so each lead gets at most one call +
    # one text per wave (= two of each per day). EverQuote leads only.
    "everquote_cadence": (_run_everquote_cadence, "* 8-20 * * *"),
    # Draft the first-touch email + SMS for EverQuote leads that don't have one yet
    # (the opener flush_drafts sends). Hourly around the clock so a lead imported at
    # any hour — including overnight — has its opener queued and ready to send the
    # moment it's legal. Drafting has no compliance concern; only the send does.
    "everquote_drafts": (_everquote_drafts, "10 * * * *"),
    # Drain the outreach backlog (leads + restaurants + warm contacts), 2×/day.
    "auto_outreach":    (_auto_outreach, "30 9,15 * * *"),
    # Auto-send personalized DRAFTS — hot leads first — EVERY hour, 24/7, so a fresh
    # EverQuote lead gets its first email the moment it's queued (speed wins) and email
    # sends non-stop around the clock. Texts inside this run self-gate to the legal
    # 8am–9pm window (TCPA). Only acts when Outreach Autopilot / full-auto is on;
    # otherwise drafts wait for review.
    "flush_drafts":     (_flush_hot_drafts, "20 * * * *"),
    # Per-funnel newsletters to warm repliers, Mon/Wed/Fri.
    "newsletters":      (_run_newsletters, "0 11 * * 1,3,5"),
    # Build any due music release kit (release-as-eras), daily.
    "music_releases":   (_run_music_releases, "0 10 * * *"),
    # Ask engaged leads for referrals, weekly.
    "referrals":        (_run_referrals, "0 13 * * 2"),
    # Weekly executive board report.
    "board_report":     (_run_board_report, "0 8 * * 1"),
    # Keep OAuth tokens fresh so connections never silently expire.
    "refresh_tokens":   (_refresh_tokens, "0 5 * * *"),
    # Refresh engagement metrics for the learning loop, daily.
    "content_metrics":  (_sync_content_metrics, "0 21 * * *"),
    # Move the pipeline itself — repair statuses, log every stage transition,
    # flag speed breaches + return-eligible dead-ends. Every 3 hours so the
    # cockpit + AI timeline stay live without manual card-moving.
    "lifecycle":        (_run_lifecycle, "20 */3 * * *"),
    # Send any due follow-ups, daily.
    "followups":        (_run_followups, "0 11 * * *"),
    # Text emailed-but-silent leads a couple days later (only if enabled), daily.
    "sms_followups":    (_run_sms_followups, "45 13 * * *"),
    # Nudge interested-but-not-booked prospects toward the calendar, daily.
    "booking_nudges":   (_run_booking_nudges, "30 12 * * *"),
    # Email the operator the day's outreach numbers + top actions, every morning.
    "outreach_digest":  (_run_outreach_digest, "0 8 * * *"),
    # Self-check + auto-correct core features daily (re-seed, refresh creds, flag).
    "selfcheck":        (_run_selfcheck, "0 4 * * *"),
    # Delivery watchdog — after the day's send window, audit that email/text/call all
    # went out (EverQuote-first, zero blanks) and log loudly if anything's short.
    "delivery_watchdog": (_run_delivery_watchdog, "5 21 * * *"),
    # Auto-apply to qualified jobs (self-gates: only acts when its mode != off),
    # after the 5 AM job sourcing — so it works the freshly-prepared queue.
    "auto_apply":       (_run_auto_apply, "30 9 * * *"),
    # ONE LinkedIn founder post/day (brand awareness, not selling) with an image, at
    # 1pm ET — a strong LinkedIn engagement window. Self-gates on LinkedIn being
    # connected; only posts once/day. Runs under the insurance-only profile too.
    "linkedin_founder": (_run_linkedin_founder, "0 13 * * *"),
    # Billing hygiene — flip past-due Sent invoices to Overdue each morning so the
    # billing dashboard is accurate without anyone touching it.
    "billing_sweep":    (_run_billing_sweep, "0 6 * * *"),
    # Uptime monitors — probe every enabled monitor whose own interval has elapsed.
    # Runs every 5 minutes; each monitor self-paces to its interval_minutes.
    "uptime_checks":    (_run_uptime_checks, "*/5 * * * *"),
}


def start_scheduler() -> BackgroundScheduler | None:
    global _scheduler
    if not settings.enable_scheduler:
        log.info("Scheduler disabled (ENABLE_SCHEDULER=false)")
        return None
    _scheduler = BackgroundScheduler(timezone=settings.timezone)

    # Insurance-only mode: register just the insurance agents/jobs so the rest of
    # the businesses stop making scheduled AI calls (the main cost driver).
    ins = _insurance_only()
    agents, jobs = scheduled_plan()

    # Each agent on its own daily schedule (job hunter, instagram planner, etc.).
    for key, cls in agents.items():
        _scheduler.add_job(
            _run_agent, CronTrigger.from_crontab(cls.schedule_cron, timezone=settings.timezone),
            args=[key], id=f"agent:{key}", replace_existing=True,
        )

    # The whole-business workers (content loops, publishing, leads, outreach, …).
    for job_id, (fn, cron) in jobs.items():
        if job_id == "auto_dial":
            # Fast fixed interval (not minute-cron) so a call goes out every ~45s.
            # run() self-gates to the 8am-9pm legal window + the daily cap, so
            # firing around the clock just no-ops at night.
            secs = max(15, int(settings.auto_dial_interval_seconds or 45))
            trigger, desc = IntervalTrigger(seconds=secs), f"every {secs}s"
        else:
            trigger = CronTrigger.from_crontab(cron, timezone=settings.timezone)
            desc = f"cron '{cron}'"
        _scheduler.add_job(
            lambda fn=fn, job_id=job_id: _with_db(fn, job_id),
            trigger, id=job_id, replace_existing=True,
        )
        log.info("Scheduled %s at %s", job_id, desc)

    # Poll both mailboxes for replies every 5 minutes (no-op if Gmail unconfigured).
    # Speed-to-lead cuts both ways: a lead who replies "I'm interested" is the hottest
    # signal there is, and a 2-hour poll let them go cold before we even saw it. 5 min
    # picks up hand-raisers ~24x faster so the AI reply/warm-text fires while they're
    # still at the keyboard. (Resend inbound is already real-time; this is the Gmail
    # fallback path.) Two mailboxes every 5 min is well within Gmail API quota.
    _scheduler.add_job(lambda: _with_db(_sync_inbound, "inbound_sync"),
                       IntervalTrigger(minutes=5), id="inbound_sync", replace_existing=True)

    # Hands-free lead intake: import CSV lists emailed to a connected mailbox (subject
    # starts with the import tag). Every 15 min — no-op when Gmail isn't connected or
    # nothing new is waiting; idempotent per Gmail message id. Shared infra like the
    # inbound poller, so it runs in insurance-only mode too.
    _scheduler.add_job(lambda: _with_db(_run_lead_inbox, "lead_inbox"),
                       IntervalTrigger(minutes=15), id="lead_inbox", replace_existing=True)
    _scheduler.start()
    log.info("24/7 engine started — %d agents + %d business jobs%s",
             len(agents), len(jobs), " (insurance-only)" if ins else "")
    return _scheduler


def shutdown_scheduler() -> None:
    if _scheduler:
        _scheduler.shutdown(wait=False)
