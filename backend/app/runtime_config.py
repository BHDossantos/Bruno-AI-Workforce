"""Runtime-configurable credentials so the user can connect Gmail + lead-data
sources from inside the app (no redeploy, no env-var editing).

Values are stored in the Setting table and applied onto the in-memory ``settings``
object — at startup and whenever saved — so the existing gmail/apollo/places code
keeps reading ``settings`` unchanged. An explicit environment variable always wins
over a stored value (so prod secrets set in the deployment aren't overridden).

Secrets are WRITE-ONLY through the API: they're never returned, only a
"configured: true/false" status and non-secret addresses.
"""
from __future__ import annotations

import logging

from .config import settings
from .models import Setting

log = logging.getLogger("bruno.runtime_config")

_PREFIX = "cfg:"

# settings attribute -> is_secret. The keys map 1:1 to Settings fields.
FIELDS: dict[str, bool] = {
    # The AI brain. Without this every draft (leads, quote intake, content,
    # newsletters) silently degrades to stub output — so it's connectable in-app,
    # not env-only, and its status is surfaced below.
    "openai_api_key": True,
    "openai_model": False,
    "gmail_address": False,
    "gmail_app_password": True,
    "insurance_gmail_address": False,
    "insurance_gmail_app_password": True,
    "insurance_backup_gmail_address": False,
    "insurance_backup_gmail_app_password": True,
    "bnb_gmail_address": False,
    "bnb_gmail_app_password": True,
    "savorymind_gmail_address": False,
    "savorymind_gmail_app_password": True,
    "apollo_api_key": True,
    "google_places_api_key": True,
    # Twilio (two-way SMS) — connect texting in-app instead of env vars.
    "twilio_account_sid": True,
    "twilio_auth_token": True,
    "business_phone": False,           # THE number: texts, calls, transfers, signature
    "twilio_from_number": False,
    "twilio_insurance_number": False,  # optional separate number for insurance texts
    "twilio_voice_number": False,      # caller-ID for outbound calls (Voice-enabled)
    "auto_dial_enabled": False,        # master on/off for the auto-dialer (Pause auto-calls)
    "transfer_caller_id": False,       # LOCAL caller-ID for bridged transfers (avoids silent audio)
    "local_presence_numbers": False,   # comma-separated local DID pool (answer rates + bridge audio)
    "lead_import_enabled": False,      # auto-import CSV lists emailed to a mailbox
    "lead_import_account": False,      # which mailbox the auto-import poller scans
    "lead_import_subject_tag": False,  # subject prefix that marks an email for import
    "lead_import_lookback_days": False,  # how far back the poller looks
    "producer_callback": False,        # YOUR cell — the carrier rings this to bridge calls
    "producer_cell": False,            # fallback ring/transfer number (correctable in Setup)
    "sales_commission_pct": False,     # commission % on annual premium (Performance)
    "sales_monthly_revenue_goal": False,  # monthly commission goal (Performance)
    "producer_voicemail_url": False,   # recorded voicemail drop (auto-dialer plays it)
    "producer_photo_url": False,       # headshot shown in the email signature
    # Email-signature identity (all editable in Setup → Email signature).
    "producer_name": False,            # name shown in the signature
    "producer_title": False,           # title after the name (e.g. "insurance agent")
    "producer_office_phone": False,    # main phone shown on outreach (formatted)
    "insurance_business_name": False,  # brand name at the top of the insurance signature
    "personal_business_name": False,   # brand name for the non-insurance signature
    "twilio_api_key_sid": False,       # browser softphone: API Key SID
    "twilio_api_key_secret": True,     # browser softphone: API Key secret
    "twilio_twiml_app_sid": False,     # browser softphone: TwiML App SID
    "twilio_whatsapp_number": False,   # WhatsApp Business number (Twilio)
    # Plivo — backup SMS provider (Twilio-compatible).
    "sms_provider": False,             # twilio | plivo | signalwire | auto
    "plivo_auth_id": False,
    "plivo_auth_token": True,          # secret
    "plivo_from_number": False,
    "plivo_voice_number": False,       # optional separate Plivo caller-ID for calls
    "voice_provider": False,           # auto | plivo | vonage | twilio | signalwire | sip (calling)
    # Self-hosted SIP softswitch (FreeSWITCH + BYOC trunk) — "build our own" calling.
    "sip_esl_host": False,
    "sip_esl_port": False,
    "sip_esl_password": True,          # secret — the ESL password
    "sip_gateway": False,              # sofia gateway name for the BYOC trunk
    "sip_from_number": False,
    "sip_voice_number": False,
    # Vonage (Nexmo) Voice — third voice provider (JWT auth via an Application key).
    "vonage_application_id": False,
    "vonage_private_key": True,        # secret — full PEM private key
    "vonage_from_number": False,
    "vonage_voice_number": False,
    # SignalWire — Twilio-compatible carrier (drop-in) for BOTH voice + SMS.
    "signalwire_space_url": False,
    "signalwire_project_id": False,
    "signalwire_api_token": True,      # secret
    "signalwire_from_number": False,
    "signalwire_insurance_number": False,
    "signalwire_voice_number": False,
    "whatsapp_cloud_phone_number_id": False,  # Meta WhatsApp Cloud API (no Twilio)
    "whatsapp_cloud_token": True,
    # SMS follow-up to emailed-but-silent leads (opt-in; needs A2P 10DLC).
    "sms_followup_enabled": False,
    "sms_followup_delay_days": False,
    # Auto-send the AI reply to clearly-interested email replies (opt-in).
    "auto_reply_enabled": False,
    # Per-business on/off switches (Setup → Businesses).
    "biz_insurance_enabled": False,
    "biz_bnb_enabled": False,
    "biz_savorymind_enabled": False,
    "biz_music_enabled": False,
    "biz_jobs_enabled": False,
    "biz_content_enabled": False,
    # JSearch / RapidAPI key → live LinkedIn/Indeed/Glassdoor/ZipRecruiter jobs.
    "jobs_api_key": True,
    # Instantly.ai / Smartlead.ai — dedicated cold-email sending engines.
    "instantly_api_key": True,
    "instantly_campaign_id": False,
    "smartlead_api_key": True,
    "smartlead_campaign_id": False,
    # Resend — modern email API (preferred when connected).
    "resend_api_key": True,
    "resend_from_email": False,
    "resend_from_insurance": False,
    "resend_reply_to": False,
    "resend_webhook_secret": True,  # optional Svix secret for the inbound webhook
    # SendGrid — second email API, used alongside Resend to raise total send limit.
    "sendgrid_api_key": True,
    "sendgrid_from_email": False,
    "sendgrid_from_insurance": False,
    "sendgrid_reply_to": False,
    # Meta (Facebook/Instagram) app — powers the one-click Connect button.
    "facebook_app_id": False,
    "facebook_app_secret": True,
    "meta_redirect_uri": False,
    # TikTok app — powers the one-click "Connect with TikTok" button (mirrors
    # Meta). Without these the button 400s even though the OAuth flow is built.
    "tiktok_client_key": False,
    "tiktok_client_secret": True,
    "tiktok_redirect_uri": False,
    # Optional advanced integrations, previously env-var-only:
    "elevenlabs_api_key": True,   # AI voiceover for the video pipeline
    "video_api_key": True,        # video-generation provider key
    "gcs_bucket": False,          # public bucket for hosting IG/social images
    "hubspot_api_key": True,      # HubSpot CRM sync (via Windsor/MCP)
    "plaid_client_id": False,     # Money page: auto-populate balances
    "plaid_secret": True,
    # Booking links (Calendly/Cal.com) — turn an interested reply into a booked call.
    "calendar_link": False,
    "calendar_link_insurance": False,
    "calendar_link_bnb": False,
    "calendar_link_savorymind": False,
    # Imported-contacts warm outreach — who to NEVER auto-email (family/personal),
    # editable in-app instead of a hardcoded code default.
    "contacts_outreach_exclude": False,
    # Newsletter banner photos per funnel (optional).
    "newsletter_banner_insurance": False,
    "newsletter_banner_bnb": False,
    "newsletter_banner_savorymind": False,
    "newsletter_banner_music": False,
    # Header image on every outbound email (blank → branded text header).
    "email_header_image": False,
    # BCC copy of every outbound customer email to the owner (blank disables).
    "outbound_bcc": False,
    # Calling & texting schedule — fully editable in Setup → Schedule (days + hours +
    # timezone, per channel). Emails are never gated by these.
    "call_send_days": False,
    "call_send_window_start": False,
    "call_send_window_end": False,
    "call_timezone": False,
    "sms_send_days": False,
    "sms_send_window_start": False,
    "sms_send_window_end": False,
    "sms_timezone": False,
}


# Master on/off switches the user flips IN THE APP, which must be the ONLY control
# for them. A stored (in-app) value always wins; with nothing stored we force the
# safe default and IGNORE any same-named env var entirely. This is the fix for "I
# turned calls off in the app and the phone still rang": a leftover
# AUTO_DIAL_ENABLED=true in the deployment can no longer enable the dialer behind
# the UI — calls can only ever be turned on by the in-app toggle. Maps each field
# to its safe default (what it should be when nothing is stored).
_APP_AUTHORITATIVE: dict[str, str] = {"auto_dial_enabled": "false"}


def _stored(db, field: str) -> str:
    try:
        row = db.get(Setting, _PREFIX + field)
        return (row.value or "") if row else ""
    except Exception:  # pragma: no cover - defensive
        return ""


def apply_to_settings(db) -> None:
    """Load stored credentials into the live settings object.

    Env vars win for normal credentials (so prod secrets aren't overridden), EXCEPT
    for _APP_AUTHORITATIVE on/off switches: there the in-app value is the only
    control — a stored value is applied, and with nothing stored the safe default is
    forced and any same-named env var is ignored, so the switch can't be turned on
    outside the app."""
    import os
    for field in FIELDS:
        val = _stored(db, field)
        if field in _APP_AUTHORITATIVE:
            # In-app toggle owns this switch: stored value wins, else safe default.
            # The env var is deliberately NOT consulted — it can't enable it.
            try:
                setattr(settings, field, val if val != "" else _APP_AUTHORITATIVE[field])
            except Exception:  # pragma: no cover
                log.warning("could not apply stored config %s", field)
            continue
        if os.environ.get(field.upper()):
            continue  # an explicit env var takes precedence
        if val:
            try:
                setattr(settings, field, val)
            except Exception:  # pragma: no cover
                log.warning("could not apply stored config %s", field)


def validate(field: str, value: str) -> str | None:
    """Return a user-facing reason a value can't be saved, or None if it's fine.

    The message never repeats the value itself."""
    value = (value or "").strip()
    if field == "openai_api_key" and value:
        from .ai.client import OPENAI_KEY_PREFIX, looks_like_openai_key
        if not looks_like_openai_key(value):
            return ("That doesn't look like an OpenAI API key, so it wasn't saved. "
                    f"OpenAI API keys start with '{OPENAI_KEY_PREFIX}' — create one at "
                    "platform.openai.com → API keys and paste it here (not a password).")
    return None


def save(db, field: str, value: str) -> bool:
    """Persist one credential and apply it immediately. Returns True if accepted."""
    if field not in FIELDS:
        return False
    value = (value or "").strip()
    if validate(field, value):
        return False
    # Gmail App Passwords are shown as "abcd efgh ijkl mnop" — users paste them
    # WITH the spaces, which makes SMTP login fail. Strip ALL internal whitespace
    # so the 16-char password authenticates regardless of how it was copied.
    if field.endswith("app_password"):
        value = "".join(value.split())
    if field == "business_phone":
        _clear_number_overrides(db, new=value)
    row = db.get(Setting, _PREFIX + field)
    if row is None:
        row = Setting(key=_PREFIX + field)
        db.add(row)
    row.value = value
    db.commit()
    try:
        setattr(settings, field, value)
    except Exception:  # pragma: no cover
        pass
    return True


def _clear_number_overrides(db, new: str = "") -> None:
    """A new business number replaces every per-channel copy. Blank the stored
    overrides (and the live values) so no old number can keep winning; a stale
    override in the database is exactly how an old number kept ringing. The old
    numbers are also taken out of the local-presence pool, which picks caller-IDs
    for outbound calls and transfers; the pool's other numbers stay."""
    from .phone_numbers import OVERRIDES, e164
    old = {e164(settings.business_phone)}
    for f in OVERRIDES:
        old.add(e164(getattr(settings, f, "") or ""))
        row = db.get(Setting, _PREFIX + f)
        if row is not None:
            old.add(e164(row.value))
            row.value = ""
        try:
            setattr(settings, f, "")
        except Exception:  # pragma: no cover
            pass
    old -= {"", e164(new)}
    pool = (settings.local_presence_numbers or "").strip()
    if old and pool:
        kept = ",".join(n.strip() for n in pool.split(",")
                        if n.strip() and e164(n) not in old)
        if kept != pool:
            row = db.get(Setting, _PREFIX + "local_presence_numbers")
            if row is not None:
                row.value = kept
            try:
                settings.local_presence_numbers = kept
            except Exception:  # pragma: no cover
                pass


def _secrets_set(db) -> dict:
    """For every SECRET field, whether a non-empty value is stored (env, DB, or a
    baked default) — WITHOUT returning the value. Lets the Setup UI show a consistent
    'saved / not set' state per credential instead of a blank field that looks unset."""
    import os
    out: dict = {}
    for field, is_secret in FIELDS.items():
        if not is_secret:
            continue
        val = (os.environ.get(field.upper()) or _stored(db, field)
               or getattr(settings, field, "") or "")
        out[field] = bool(str(val).strip())
    return out


def status(db) -> dict:
    """Connection status — booleans + non-secret addresses only, never secrets."""
    from . import phone_numbers, sms_engine
    from .integrations import (apollo, gmail, instantly, jobs_api, places, resend,
                               smartlead, sms, twilio_voice, voice,
                               whatsapp_cloud)
    apply_to_settings(db)  # make sure the live view reflects stored values
    bridge_on = bool(settings.bridge_token)
    from .ai import client as ai_client
    return {
        # Per-secret "is a value stored" map (no values) so the Setup UI shows a
        # consistent saved/not-set state for every credential field.
        "secrets_set": _secrets_set(db),
        # The AI brain: whether drafts are really AI-generated vs. stub output.
        "ai": {"configured": ai_client.is_live(),
               "model": settings.openai_model or ""},
        "instantly": {"configured": instantly.is_configured(),
                      "has_key": instantly.has_key()},
        "smartlead": {"configured": smartlead.is_configured(),
                      "has_key": smartlead.has_key()},
        "resend": {"configured": resend.is_configured(),
                   "has_key": resend.has_key()},
        "gmail_personal": {
            "configured": gmail.is_configured(gmail.PERSONAL),
            "address": settings.gmail_address or "",
        },
        "gmail_insurance": {
            "configured": gmail.is_configured(gmail.INSURANCE),
            "address": settings.insurance_gmail_address or "",
        },
        "gmail_insurance_backup": {
            "configured": gmail.is_configured(gmail.INSURANCE_BACKUP),
            "address": settings.insurance_backup_gmail_address or "",
        },
        "gmail_bnb": {
            "configured": gmail.is_configured(gmail.BNB),
            "address": settings.bnb_gmail_address or "",
        },
        "gmail_savorymind": {
            "configured": gmail.is_configured(gmail.SAVORYMIND),
            "address": settings.savorymind_gmail_address or "",
        },
        "apollo": {"configured": apollo.is_configured()},
        # "configured" = the key is connected; "enabled" = Places sourcing is actually
        # ON (off by default — Text Search is billed per request, so it's opt-in).
        "google_places": {"configured": bool(settings.google_places_api_key),
                          "enabled": bool(settings.places_enabled)},
        "sms": {"configured": sms.is_configured() or bridge_on,
                "via": sms.active_provider() or ("bridge" if bridge_on else None),
                # Surface the compliance guardrails so the Texts UI can show the
                # real window/cap instead of a hardcoded note.
                "daily_cap": settings.sms_daily_send_cap,
                "window_start": settings.sms_send_window_start,
                "window_end": settings.sms_send_window_end,
                "timezone": settings.sms_timezone},
        "whatsapp": {"configured": sms.whatsapp_configured(),
                    "via": "meta_cloud" if whatsapp_cloud.is_configured()
                    else ("twilio" if sms.whatsapp_configured() else None)},
        "calling": {"configured": voice.is_configured(),            # bridge (ring my phone)
                    "via": voice.active(),                           # plivo | signalwire | twilio | None
                    "browser": twilio_voice.browser_configured(),    # softphone
                    "recording": settings.call_recording_enabled,
                    "callback_set": bool(settings.producer_callback),
                    # Non-None when a transfer/forward would be silent (toll-free caller-ID)
                    # — names the exact fix so a silent transfer isn't a mystery.
                    "bridge_audio_warning": twilio_voice.bridge_audio_warning(),
                    "transfer_caller_id": twilio_voice.pretty_phone(twilio_voice.bridge_caller_id()),
                    # Auto-dial window, anchored to the owner's tz (no overnight transfers).
                    "window_start": settings.call_send_window_start,
                    "window_end": settings.call_send_window_end,
                    "timezone": settings.call_timezone},
        "jobs_api": {"configured": jobs_api.is_configured()},
        # Calling & texting schedule (not secret) — current values so Setup can show
        # and edit days/hours/timezone per channel. Emails are not gated by this.
        "schedule": {
            "call": {"days": settings.call_send_days or "",
                     "start": sms_engine._hour(settings.call_send_window_start, 8),
                     "end": sms_engine._hour(settings.call_send_window_end, 17),
                     "timezone": settings.call_timezone or ""},
            "text": {"days": settings.sms_send_days or "",
                     "start": sms_engine._hour(settings.sms_send_window_start, 8),
                     "end": sms_engine._hour(settings.sms_send_window_end, 20),
                     "timezone": settings.sms_timezone or ""},
        },
        # Meta app for the one-click Facebook/Instagram connect button.
        "meta_app": {
            "configured": bool(settings.facebook_app_id and settings.facebook_app_secret
                               and settings.meta_redirect_uri),
            "app_id": settings.facebook_app_id or "",
            "redirect_uri": settings.meta_redirect_uri or "",
        },
        # TikTok app for the one-click Connect with TikTok button.
        "tiktok_app": {
            "configured": bool(settings.tiktok_client_key and settings.tiktok_client_secret
                               and settings.tiktok_redirect_uri),
            "client_key": settings.tiktok_client_key or "",
            "redirect_uri": settings.tiktok_redirect_uri or "",
        },
        # Booking links are not secret — return them so Setup can show/edit them.
        "booking": {
            "default": settings.calendar_link or "",
            "insurance": settings.calendar_link_insurance or "",
            "bnb": settings.calendar_link_bnb or "",
            "savorymind": settings.calendar_link_savorymind or "",
        },
        # Which number each channel uses right now (texts, caller-ID, transfers,
        # signature) — one place to see that a number swap fully took.
        "phone": phone_numbers.summary(),
        # Email-signature identity (not secret) — returned so Setup can show current
        # values as placeholders and let the owner edit them without a redeploy.
        "signature": {
            "producer_name": settings.producer_name or "",
            "producer_title": settings.producer_title or "",
            "producer_office_phone": settings.producer_office_phone or "",
            "producer_cell": settings.producer_cell or "",
            "insurance_business_name": settings.insurance_business_name or "",
            "personal_business_name": settings.personal_business_name or "",
            "producer_photo_url": settings.producer_photo_url or "",
        },
        # The "from" address each business sends as (not secret) — insurance vs the
        # default/other business, per ESP. Setup shows these so they're easy to change.
        "email_from": {
            "insurance_resend": settings.resend_from_insurance or "",
            "insurance_sendgrid": settings.sendgrid_from_insurance or "",
            "default_resend": settings.resend_from_email or "",
            "default_sendgrid": settings.sendgrid_from_email or "",
            "bcc": settings.outbound_bcc or "",
        },
        # Not secret — the admin's own exclude list. Returned so Setup can
        # show/edit it (it's a plain comma list of emails, not a credential).
        "contacts_outreach_exclude": settings.contacts_outreach_exclude or "",
        "newsletter_banners": {
            "insurance": settings.newsletter_banner_insurance or "",
            "bnb": settings.newsletter_banner_bnb or "",
            "savorymind": settings.newsletter_banner_savorymind or "",
            "music": settings.newsletter_banner_music or "",
        },
    }
