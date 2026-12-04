"""Calling — place a recorded call to a lead and capture AI notes.

Two entry points:
  • POST /calls/lead/{id}  → bridge: Twilio rings YOUR phone, then dials the lead.
  • GET  /calls/token      → a Twilio Voice token for the browser softphone.

Plus the public Twilio webhooks (TwiML + status + recording) that bridge the
call, play the consent notice, and hand the finished recording to the AI
note-taker. Webhooks are public because Twilio calls them.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..callback_auth import (require_twilio_callback, require_plivo_callback,
                             reject_unverified_mutation_callback)
from ..integrations import plivo_voice, sip_voice, vonage_voice
from ..integrations import twilio_voice as voice
from ..integrations import voice as vdispatch  # provider dispatcher (Plivo/Vonage/SIP/Twilio)
from ..models import Lead, Message
from ..security import require_role

router = APIRouter(prefix="/calls", tags=["calls"])
_write = require_role("admin", "operator")
_read = require_role("admin", "operator", "viewer")

_XML = "application/xml"


def _refresh(db: Session) -> None:
    try:
        from .. import runtime_config
        runtime_config.apply_to_settings(db)
    except Exception:
        pass


class AutoDialToggle(BaseModel):
    on: bool


def _auto_dial_state(db: Session) -> bool:
    _refresh(db)
    from .. import auto_dial
    return auto_dial.auto_dial_enabled()


@router.get("/auto-dial")
def auto_dial_status(db: Session = Depends(get_db), _=Depends(_read)):
    """Is the auto-dialer on or paused right now."""
    return {"auto_dial_enabled": _auto_dial_state(db)}


@router.post("/auto-dial")
def set_auto_dial(body: AutoDialToggle, db: Session = Depends(get_db), _=Depends(_write)):
    """One-click Pause/Resume for the auto-dialer. Persists via runtime_config so it
    survives restarts and takes effect on the next scheduled run (~1 min) — no redeploy.
    Only pauses CALLS; email and texts keep flowing. An AUTO_DIAL_ENABLED env var, if
    set, still wins (env always overrides stored config)."""
    from .. import runtime_config
    runtime_config.save(db, "auto_dial_enabled", "true" if body.on else "false")
    return {"auto_dial_enabled": _auto_dial_state(db)}


@router.post("/test")
def test_call(db: Session = Depends(get_db), _=Depends(_write)):
    """Place a one-tap TEST call to your own cell — proves the carrier creds +
    caller-ID + callback number all work, without dialing a real lead. Surfaces the
    exact carrier error if it fails, so setup is verifiable in seconds."""
    _refresh(db)
    from ..integrations import twilio_voice
    sid, err = twilio_voice.place_test_call()
    if not sid:
        raise HTTPException(400, err or "Test call failed.")
    rings = twilio_voice.dial_targets()["rings_first_pretty"]
    # Read SignalWire's OWN verdict for this call (up to ~12s) so one click tells you
    # exactly what happened — rang / no-answer / failed — no dashboard digging.
    outcome = twilio_voice.poll_call_outcome(sid)
    return {"ok": True, "call_sid": sid, "ringing": rings,
            "carrier_status": outcome.get("status"),
            "verdict": outcome.get("verdict"),
            "message": f"Test call to {rings}. {outcome.get('verdict') or ''}"}


@router.post("/twiml/test", dependencies=[Depends(require_twilio_callback)])
def twiml_test():
    """TwiML the carrier fetches for the test call — a spoken confirmation."""
    from ..integrations import twilio_voice
    return Response(twilio_voice.test_twiml(), media_type=_XML)


@router.post("/lead/{lead_id}")
def call_lead(lead_id: str, db: Session = Depends(get_db), _=Depends(_write)):
    """Ring the producer's phone, then bridge to this lead (recorded)."""
    _refresh(db)
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(404, "Lead not found")
    if not lead.phone:
        raise HTTPException(400, "This lead has no phone on file")
    sid, err = vdispatch.place_bridge_call(lead.phone, str(lead.id))
    if not sid:
        raise HTTPException(400, f"Couldn't start the call — {err}")
    rings = voice.dial_targets()["rings_first_pretty"]
    db.add(Message(channel="call", direction="outbound", entity_type="lead",
                   entity_id=lead.id, from_account="insurance",
                   body=f"📞 Call started — ringing {rings}…", status="Dialing",
                   provider_id=sid, sent_at=datetime.now(timezone.utc)))
    db.commit()
    return {"ok": True, "call_sid": sid, "ringing": rings,
            "message": f"Ringing {rings} now — pick up to be connected to the lead. "
                       "If that isn't your phone, fix 'Your cell to ring' in Setup → Calling."}


@router.post("/auto/{lead_id}")
def auto_call_lead(lead_id: str, db: Session = Depends(get_db), _=Depends(_write)):
    """Auto-dial the lead: a human answer transfers to your phone; voicemail gets your
    recorded drop. One call, hands-free."""
    _refresh(db)
    lead = db.query(Lead).filter(Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(404, "Lead not found")
    if not lead.phone:
        raise HTTPException(400, "This lead has no phone on file")
    sid, err = vdispatch.place_auto_call(lead.phone, str(lead.id))
    if not sid:
        raise HTTPException(400, f"Couldn't start the call — {err}")
    vm = "your recorded voicemail" if voice.voicemail_configured() else "a spoken message"
    transfers = voice.dial_targets()["transfers_to_pretty"]
    db.add(Message(channel="call", direction="outbound", entity_type="lead",
                   entity_id=lead.id, from_account="insurance",
                   body=f"📞 Auto-dialing — transfers to {transfers} if answered, leaves {vm} if not…",
                   status="Dialing", provider_id=sid, sent_at=datetime.now(timezone.utc)))
    db.commit()
    return {"ok": True, "call_sid": sid, "transfers_to": transfers,
            "message": f"Auto-dialing the lead — {transfers} rings if they pick up; "
                       f"otherwise it leaves {vm}. If that isn't your phone, fix it in Setup → Calling."}


@router.post("/auto-dial-run")
def auto_dial_run(db: Session = Depends(get_db), _=Depends(_write)):
    """Run the daily auto-dial pass right now (the same worker the 8am scheduler fires):
    auto-dials the Call List hottest-first, transfers live answers to your phone and
    drops your voicemail otherwise. Returns how many it placed / why it skipped."""
    _refresh(db)
    from .. import auto_dial
    result = auto_dial.run(db)
    placed = result.get("placed")
    if placed is None:
        return {"ok": True, "ran": False,
                "message": f"Auto-dial didn't run — {result.get('skipped', 'unknown')}.",
                **result}
    return {"ok": True, "ran": True,
            "message": f"Auto-dialing {placed} lead(s) now — your phone rings on a live "
                       "answer; voicemail gets your drop.",
            **result}


@router.post("/record-voicemail")
def record_voicemail(db: Session = Depends(get_db), _=Depends(_write)):
    """Ring your phone so you can record the voicemail drop in your own voice."""
    _refresh(db)
    sid, err = vdispatch.record_voicemail_call()
    if not sid:
        raise HTTPException(400, f"Couldn't start the recording call — {err}")
    return {"ok": True, "message": "Calling your phone now — record your voicemail after the beep, "
                                   "then press #. It'll be used on every voicemail drop."}


@router.get("/voicemail-status")
def voicemail_status(db: Session = Depends(get_db), _=Depends(_read)):
    """Whether a voicemail drop is recorded (for the Setup UI)."""
    _refresh(db)
    from ..config import settings
    return {"recorded": voice.voicemail_configured(), "url": settings.producer_voicemail_url or None}


@router.get("/health")
def calling_health(db: Session = Depends(get_db), _=Depends(_read)):
    """Calling health for the Call List dashboard: which provider places calls, how
    many went out today / this week, the connect vs voicemail-or-missed split, and
    the connect rate — the calling equivalent of the email deliverability screen."""
    _refresh(db)
    from datetime import date, timedelta
    from sqlalchemy import func

    from .. import sms_engine
    from ..config import settings
    start = datetime.combine(date.today(), datetime.min.time(), tzinfo=timezone.utc)
    week = start - timedelta(days=6)

    def _counts(since):
        rows = dict(db.query(Message.status, func.count()).filter(
            Message.channel == "call", Message.direction == "outbound",
            Message.sent_at >= since).group_by(Message.status).all())
        connected = int(rows.get("Sent", 0))
        missed = int(rows.get("Missed", 0))
        dialing = int(rows.get("Dialing", 0))
        finished = connected + missed
        rate = round(100.0 * connected / finished, 1) if finished else 0.0
        return {"placed": connected + missed + dialing, "connected": connected,
                "missed": missed, "dialing": dialing, "connect_rate": rate}

    today = _counts(start)
    week_stats = _counts(week)
    provider = vdispatch.active()
    cap = int(settings.auto_dial_daily_cap or 0)
    from ..integrations import telco

    # Full "ready to dial" checklist — the CARRIER creds (telco.diagnose) PLUS the
    # two things the Call button also needs: a callback cell to ring first, and a
    # public base URL so the carrier can reach our call webhooks. Naming every gap
    # here means pasting the API token doesn't just surface the NEXT missing field.
    setup = telco.diagnose()
    blockers = list(setup.get("missing") or [])
    if not (settings.producer_callback or "").strip():
        blockers.append("your cell / callback number (Setup → Calling)")
    if not (settings.public_base_url or "").strip():
        blockers.append("PUBLIC_BASE_URL (set in the deploy env)")
    setup["blockers"] = blockers
    setup["ready_to_dial"] = vdispatch.is_configured() and not blockers
    setup["public_base_url"] = (settings.public_base_url or "").strip() or None
    return {
        "provider": provider,
        "configured": vdispatch.is_configured(),
        # The exact numbers we will ring / transfer to right now — so "call done but
        # my phone never rang" is instantly explainable: check this is your phone.
        "dial_targets": voice.dial_targets(),
        # Exactly what's still missing to make the number dial (API token, callback
        # cell, base URL) — so "still not working" is an actionable checklist.
        "setup": setup,
        "voicemail_ready": voice.voicemail_configured(),
        "transfer_enabled": bool(settings.auto_dial_transfer_enabled),
        "auto_dial_enabled": _auto_dial_state(db),
        "daily_cap": cap,
        "remaining_today": max(0, cap - today["placed"]) if cap else None,
        # Auto-dial window, anchored to the owner's tz so answered-call transfers never
        # ring overnight. "open" = we'd place calls right now.
        "call_window": {
            "start": settings.call_send_window_start,
            "end": settings.call_send_window_end,
            "timezone": settings.call_timezone,
            "open": sms_engine.in_call_window(),
        },
        "today": today,
        "week": week_stats,
    }


@router.get("/webhook-check")
def webhook_check(db: Session = Depends(get_db), _=Depends(_read)):
    """Test whether SignalWire can actually REACH our call webhooks — the #1 reason a
    call rings, you answer, and it dies: PUBLIC_BASE_URL is stale/wrong (e.g. still a
    europe URL after the backend moved), so when you pick up, SignalWire calls back to
    a dead address and can't bridge/transfer the lead. This fetches our own
    {PUBLIC_BASE_URL}/health the same way SignalWire would, and reports the verdict."""
    _refresh(db)
    import httpx
    from ..config import settings
    base = (settings.public_base_url or "").strip().rstrip("/")
    if not base:
        return {"ok": False, "url": None,
                "verdict": "PUBLIC_BASE_URL is not set — SignalWire has no address to call "
                           "back to, so calls can ring but never bridge/transfer. Set it in "
                           "the deploy env to your BACKEND's public URL."}
    url = f"{base}/health"
    try:
        r = httpx.get(url, timeout=8, follow_redirects=True)
        ok = r.status_code == 200 and "ok" in (r.text or "").lower()
        return {
            "ok": ok, "url": url, "status_code": r.status_code,
            "verdict": ("✅ Webhooks are reachable — SignalWire can call back to bridge and "
                        "transfer. If calls still don't ring, the issue is on the SignalWire "
                        "number/account side (trial or unverified number).") if ok else
                       (f"⚠️ PUBLIC_BASE_URL answered {r.status_code}, not a healthy 200. If this "
                        "isn't your live BACKEND URL, transfers will fail — fix PUBLIC_BASE_URL."),
        }
    except Exception as exc:
        return {"ok": False, "url": url, "status_code": None,
                "verdict": (f"❌ Could NOT reach {url} ({str(exc)[:120]}). SignalWire can't reach "
                            "it either — so a call rings, you answer, and it drops because it "
                            "can't bridge. PUBLIC_BASE_URL is wrong/stale; set it to your live "
                            "backend URL.")}



def browser_token(db: Session = Depends(get_db), _=Depends(_read)):
    """Short-lived Twilio Voice token for the in-browser softphone."""
    _refresh(db)
    if not voice.browser_configured():
        raise HTTPException(400, "Browser calling not set up — add a Twilio API Key + "
                                 "TwiML App SID on Setup.")
    tok = voice.access_token("bruno-agent")
    if not tok:
        raise HTTPException(400, "Could not mint a voice token.")
    return {"token": tok, "identity": "bruno-agent"}


# ── Public Twilio / SignalWire (LaML) webhooks ────────────────────────────────
# Accept BOTH GET and POST: Twilio defaults to POST, but a SignalWire number/LaML
# handler can be configured for GET — a method mismatch returns 405, which the
# carrier reports as error 11200 ("HTTP retrieval failure") and the call drops.
# Handler fallbacks return LaML after authentication. Production signature/config
# failures are rejected by dependencies first and can surface as carrier 11200.
@router.api_route("/twiml/bridge", methods=["GET", "POST"], dependencies=[Depends(require_twilio_callback)])
def twiml_bridge(lead_phone: str = "", lead_id: str = "", db: Session = Depends(get_db)):
    """Returned to Twilio after YOU answer — dials + records the lead. Refreshes the
    connected Twilio config first: this webhook can land on a Cloud Run instance that
    never loaded the voice number from the DB, which left callerId empty and made
    Twilio reject the <Dial> — so the call dropped the moment you picked up."""
    try:
        _refresh(db)
        return Response(voice.bridge_twiml(lead_phone, lead_id or None), media_type=_XML)
    except Exception:  # never hand the carrier a 5xx — that surfaces as 11200
        return Response(voice.bridge_twiml(lead_phone, lead_id or None), media_type=_XML)


@router.api_route("/twiml/inbound", methods=["GET", "POST"], dependencies=[Depends(require_twilio_callback)])
def twiml_inbound(db: Session = Depends(get_db)):
    """INCOMING call to our number: greet as Thrust Insurance and forward to the
    producer's cell, with a voicemail fallback. Point your SignalWire number's
    'When a call comes in' webhook at {PUBLIC_BASE_URL}/calls/twiml/inbound."""
    try:
        _refresh(db)  # load the connected voice/callback numbers on any instance
        # When calls are paused in-app (or the Emergency Stop is engaged), DON'T ring the
        # producer's cell on a call-back — send the caller to voicemail instead, so
        # "turn calls off" actually stops the phone from ringing both ways.
        from .. import auto_dial, control
        forward = auto_dial.auto_dial_enabled() and not control.is_paused_safe(db)
        return Response(voice.inbound_twiml(forward=forward), media_type=_XML)
    except Exception:  # never hand the carrier a 5xx — that surfaces as 11200
        return Response(voice._xml("<Say>Thank you for calling Thrust Insurance. "
                                   "Please try again shortly.</Say>"), media_type=_XML)


@router.api_route("/twiml/announce", methods=["GET", "POST"], dependencies=[Depends(require_twilio_callback)])
def twiml_announce():
    """Played to the lead on answer — the recording-consent notice."""
    try:
        return Response(voice.announce_twiml(), media_type=_XML)
    except Exception:
        return Response(voice._xml('<Pause length="1"/>'), media_type=_XML)


@router.api_route("/twiml/amd", methods=["GET", "POST"], dependencies=[Depends(require_twilio_callback)])
async def twiml_amd(request: Request, lead_id: str = "", db: Session = Depends(get_db)):
    """Auto-dial answer webhook: Twilio tells us who answered (AnsweredBy). Human →
    transfer to your phone; machine → leave your recorded voicemail. Refreshes config
    so the voice number / voicemail URL are loaded on any instance."""
    try:
        _refresh(db)
        answered_by = ""
        if request.method == "POST":
            form = await request.form()
            answered_by = form.get("AnsweredBy") or ""
        answered_by = answered_by or request.query_params.get("AnsweredBy") or ""
        return Response(voice.amd_twiml(answered_by or None, lead_id or None), media_type=_XML)
    except Exception:  # fall back to bridging YOU in rather than dropping the call
        return Response(voice.amd_twiml(None, lead_id or None), media_type=_XML)


@router.api_route("/twiml/record-vm", methods=["GET", "POST"], dependencies=[Depends(require_twilio_callback)])
def twiml_record_vm(db: Session = Depends(get_db)):
    """Played when we call you to record your voicemail drop."""
    try:
        _refresh(db)
        return Response(voice.record_vm_twiml(), media_type=_XML)
    except Exception:
        return Response(voice.record_vm_twiml(), media_type=_XML)


@router.post("/vm-saved", dependencies=[Depends(require_twilio_callback)])
async def vm_saved(request: Request, db: Session = Depends(get_db)):
    """Save the producer's recorded voicemail so the auto-dialer plays it on machines."""
    form = await request.form()
    rec_url = form.get("RecordingUrl")
    if rec_url:
        try:
            from .. import runtime_config
            # Twilio recording URLs serve audio at the .mp3 variant; <Play> fetches it.
            runtime_config.save(db, "producer_voicemail_url", rec_url + ".mp3")
        except Exception:
            db.rollback()
    return Response(voice._xml("<Say>Got it — your voicemail is saved. Goodbye.</Say>"), media_type=_XML)


@router.api_route("/twiml/outbound", methods=["GET", "POST"], dependencies=[Depends(require_twilio_callback)])
async def twiml_outbound(request: Request, db: Session = Depends(get_db)):
    """TwiML App voiceUrl for the browser softphone — dials the number the SDK
    passed as 'To'. Reads 'To'/'lead_id' from the POST form OR the query string
    (GET), so it works whichever HTTP method the carrier is configured to use."""
    try:
        _refresh(db)  # load the connected voice number so callerId isn't empty
        to = lead_id = ""
        if request.method == "POST":
            form = await request.form()
            to = (form.get("To") or "").strip()
            lead_id = (form.get("lead_id") or "").strip()
        to = to or (request.query_params.get("To") or "").strip()
        lead_id = lead_id or (request.query_params.get("lead_id") or "").strip()
        if not to:
            return Response(voice._xml("<Say>No number to call.</Say>"), media_type=_XML)
        return Response(voice.outbound_twiml(to, lead_id or None), media_type=_XML)
    except Exception:
        return Response(voice._xml("<Say>Sorry, we hit a problem placing the call.</Say>"),
                        media_type=_XML)


@router.post("/dial-status", dependencies=[Depends(require_twilio_callback)])
async def dial_status(request: Request, lead_id: str = "", db: Session = Depends(get_db)):
    """<Dial action> callback — the real outcome of dialing the lead (completed /
    no-answer / busy / failed). Records it on the call row so a dropped call shows
    WHY, and returns empty TwiML so the call just ends. CallSid here is the parent
    (producer) leg = the sid we stored when we placed the call."""
    form = await request.form()
    sid = form.get("CallSid")
    dial = (form.get("DialCallStatus") or "").strip().lower()
    if sid and dial:
        msg = db.query(Message).filter(Message.provider_id == sid,
                                       Message.channel == "call").first()
        if msg:
            msg.delivery_status = dial
            if dial != "completed" and msg.status == "Dialing":
                msg.status = "Missed"
            db.commit()
    return Response("", media_type=_XML)


@router.api_route("/amd-transfer-result", methods=["GET", "POST"], dependencies=[Depends(require_twilio_callback)])
async def amd_transfer_result(request: Request, lead_id: str = "", db: Session = Depends(get_db)):
    """<Dial action> for an auto-dial LIVE answer — fired after we tried to transfer the
    lead to the producer's cell. If the transfer connected, end quietly. If it WASN'T
    answered (the 'my phone never rang' failure — cell screened / on DND / forwarded),
    don't leave the live lead in dead air: play a callback message + our recorded
    voicemail, and record on the timeline that a live answer couldn't be transferred, so
    a silently-failing producer line is visible instead of just lost leads."""
    try:
        _refresh(db)
        form = await request.form()
        sid = form.get("CallSid")
        dial = (form.get("DialCallStatus") or "").strip().lower()
        if dial == "completed":
            return Response("", media_type=_XML)  # transfer connected — nothing to add
        if sid:
            msg = (db.query(Message).filter(Message.provider_id == sid,
                                            Message.channel == "call").first())
            if msg:
                msg.body = ("📞 Live answer — but the transfer to your cell wasn't picked up "
                            f"({dial or 'no-answer'}); left the caller a callback message. If "
                            "this repeats, your cell isn't ringing (screening / DND / forwarding).")
                db.commit()
        return Response(voice.transfer_missed_twiml(), media_type=_XML)
    except Exception:  # never hand the carrier a 5xx — leave the caller a message anyway
        return Response(voice.transfer_missed_twiml(), media_type=_XML)


@router.post("/status", dependencies=[Depends(require_twilio_callback)])
async def call_status(request: Request, lead_id: str = "", db: Session = Depends(get_db)):
    """Call status callback — record what SignalWire/Twilio ACTUALLY did with the
    call, not just that we handed it off. Captures the ringing event (proof the
    phone rang) and the terminal outcome + failure reason (SIP code / error), and
    writes it in plain English onto the timeline so 'my phone never rang' stops
    being a black box: you see 'rang, no answer' vs 'carrier rejected — 403'."""
    form = await request.form()
    sid = form.get("CallSid")
    status = (form.get("CallStatus") or "").strip().lower()
    if not sid or not status:
        return Response("", media_type=_XML)
    msg = (db.query(Message).filter(Message.provider_id == sid, Message.channel == "call")
           .first())
    if not msg:
        return Response("", media_type=_XML)
    sip = (form.get("SipResponseCode") or "").strip()
    err_code = (form.get("ErrorCode") or "").strip()
    err_msg = (form.get("ErrorMessage") or "").strip()
    duration = (form.get("CallDuration") or form.get("DialCallDuration") or "").strip()
    msg.delivery_status = status
    # 'ringing' is proof the carrier reached the phone; keep the row Dialing but record it.
    if status == "ringing" and msg.status == "Dialing":
        # Report the REAL carrier + caller-ID number — not a hard-coded "SignalWire"
        # (a leftover from the SignalWire-only days that made Twilio calls look like
        # they went out on SignalWire / the old number).
        try:
            from ..integrations import telco, twilio_voice
            carrier = telco.label("voice")
            num = twilio_voice.pretty_phone(twilio_voice._voice_number())
            via = carrier + (f" · {num}" if num else "")
        except Exception:
            via = "your carrier"
        msg.body = f"📞 Ringing your phone now ({via} connected the call)…"
    elif status in ("completed", "answered") and int(duration or 0) > 0:
        if msg.status == "Dialing":
            msg.status = "Sent"
        msg.body = f"📞 Call connected ({duration}s)."
    elif status in ("completed", "busy", "no-answer", "failed", "canceled"):
        if msg.status == "Dialing":
            msg.status = "Missed"
        # Explain WHY in a way that points at the actual fix.
        detail = ", ".join(p for p in [
            f"status={status}",
            (f"SIP {sip}" if sip else ""),
            (f"error {err_code}" if err_code else ""),
            (err_msg if err_msg else ""),
        ] if p)
        hint = ""
        if status in ("failed", "canceled") or sip in ("403", "603") or err_code:
            hint = (" — SignalWire accepted the call but did NOT ring the number. "
                    "Usual cause: the SignalWire project is in trial / the destination "
                    "isn't a verified number, or outbound calling isn't enabled. Check "
                    "SignalWire → Call Logs for this call, and verify the number / upgrade "
                    "the project.")
        elif status == "no-answer":
            hint = " — it rang but wasn't answered."
        elif status == "busy":
            hint = " — the line was busy."
        msg.body = f"📞 Call did not connect ({detail}){hint}"
    db.commit()
    return Response("", media_type=_XML)


@router.post("/recording", dependencies=[Depends(require_twilio_callback)])
async def call_recording(request: Request, lead_id: str = "", db: Session = Depends(get_db)):
    """Recording-ready callback → transcribe + AI-summarize + log to the lead."""
    form = await request.form()
    rec_url = form.get("RecordingUrl")
    duration = form.get("RecordingDuration")
    sid = form.get("CallSid")
    if not rec_url:
        return Response("", media_type=_XML)
    _refresh(db)
    try:
        from .. import call_intelligence
        call_intelligence.process_recording(
            db, lead_id=lead_id or None, recording_url=rec_url,
            duration=int(duration) if (duration or "").isdigit() else None, call_sid=sid)
    except Exception:  # never 500 a Twilio webhook
        db.rollback()
    return Response("", media_type=_XML)


# ── Public Plivo webhooks (Plivo XML) — used when voice_provider routes to Plivo ─
@router.post("/plivo/amd", dependencies=[Depends(require_plivo_callback)])
async def plivo_amd(request: Request, lead_id: str = "", db: Session = Depends(get_db)):
    """Plivo auto-dial answer webhook. Plivo's machine detection reports the result;
    human → transfer to your phone (if enabled), machine → leave your recorded drop.
    Reads several possible param names so it's robust to Plivo's AMD payload."""
    _refresh(db)
    form = await request.form()
    raw = (form.get("Machine") or form.get("AnsweredBy") or form.get("MachineDetection")
           or form.get("CallStatus") or "").strip().lower()
    answered_by = "machine" if raw in ("true", "machine", "machine_start", "machine_end") else "human"
    return Response(plivo_voice.amd_xml(answered_by, lead_id or None), media_type=_XML)


@router.post("/plivo/bridge", dependencies=[Depends(require_plivo_callback)])
def plivo_bridge(lead_phone: str = "", lead_id: str = "", db: Session = Depends(get_db)):
    """Returned to Plivo after YOU answer a bridge call — dials + records the lead."""
    _refresh(db)
    return Response(plivo_voice.bridge_xml(lead_phone, lead_id or None), media_type=_XML)


@router.post("/plivo/record-vm", dependencies=[Depends(require_plivo_callback)])
def plivo_record_vm(db: Session = Depends(get_db)):
    """Played when we call you to record your voicemail drop (Plivo)."""
    _refresh(db)
    return Response(plivo_voice.record_vm_xml(), media_type=_XML)


@router.post("/plivo/vm-saved", dependencies=[Depends(require_plivo_callback)])
async def plivo_vm_saved(request: Request, db: Session = Depends(get_db)):
    """Save the producer's recorded voicemail (Plivo posts RecordUrl)."""
    form = await request.form()
    rec_url = form.get("RecordUrl") or form.get("RecordingUrl")
    if rec_url:
        try:
            from .. import runtime_config
            runtime_config.save(db, "producer_voicemail_url", rec_url)
        except Exception:
            db.rollback()
    return Response("", media_type=_XML)


@router.post("/plivo/status", dependencies=[Depends(require_plivo_callback)])
async def plivo_status(request: Request, lead_id: str = "", db: Session = Depends(get_db)):
    """Plivo hangup callback — mark the call row done when it completes."""
    form = await request.form()
    uuid = form.get("CallUUID") or form.get("RequestUUID")
    status = (form.get("CallStatus") or form.get("HangupCause") or "").strip().lower()
    if uuid:
        msg = db.query(Message).filter(Message.provider_id == uuid,
                                       Message.channel == "call").first()
        if msg and msg.status == "Dialing":
            msg.status = "Sent" if status in ("completed", "normal_hangup") else "Missed"
            db.commit()
    return Response("", media_type=_XML)


# ── Public Vonage webhooks (NCCO / JSON) — used when voice_provider routes to Vonage ─
@router.post("/vonage/amd", dependencies=[Depends(reject_unverified_mutation_callback)])
async def vonage_amd(request: Request, lead_id: str = "", db: Session = Depends(get_db)):
    """Vonage auto-dial answer webhook → returns the NCCO (JSON). Transfer-off default
    leaves the recorded voicemail; transfer-on connects a live answer to your cell."""
    _refresh(db)
    answered = ""
    try:
        body = await request.json()
        answered = (body.get("machine") and "machine") or ""
    except Exception:
        pass
    return vonage_voice.amd_ncco(answered or None, lead_id or None)


@router.post("/vonage/bridge", dependencies=[Depends(reject_unverified_mutation_callback)])
async def vonage_bridge(request: Request, lead_phone: str = "", lead_id: str = "",
                        db: Session = Depends(get_db)):
    """Returned to Vonage after YOU answer a bridge call — dials the lead."""
    _refresh(db)
    return vonage_voice.bridge_ncco(lead_phone, lead_id or None)


@router.post("/vonage/record-vm", dependencies=[Depends(reject_unverified_mutation_callback)])
async def vonage_record_vm(db: Session = Depends(get_db)):
    """Played when we call you to record your voicemail drop (Vonage)."""
    _refresh(db)
    return vonage_voice.record_vm_ncco()


@router.post("/vonage/vm-saved", dependencies=[Depends(reject_unverified_mutation_callback)])
async def vonage_vm_saved(request: Request, db: Session = Depends(get_db)):
    """Save the producer's recorded voicemail (Vonage posts recording_url)."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    rec_url = body.get("recording_url") if isinstance(body, dict) else None
    if rec_url:
        try:
            from .. import runtime_config
            runtime_config.save(db, "producer_voicemail_url", rec_url)
        except Exception:
            db.rollback()
    return {}


@router.post("/vonage/event", dependencies=[Depends(reject_unverified_mutation_callback)])
async def vonage_event(request: Request, lead_id: str = "", db: Session = Depends(get_db)):
    """Vonage call-status events — mark the call row done when it completes."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    uuid_ = body.get("uuid") if isinstance(body, dict) else None
    status = (body.get("status") or "").strip().lower() if isinstance(body, dict) else ""
    if uuid_ and status:
        msg = db.query(Message).filter(Message.provider_id == uuid_,
                                       Message.channel == "call").first()
        if msg and msg.status == "Dialing" and status in ("completed", "answered", "failed",
                                                           "timeout", "rejected", "busy", "unanswered"):
            msg.status = "Sent" if status in ("completed", "answered") else "Missed"
            db.commit()
    return {}


@router.get("/sip/health")
def sip_health(db: Session = Depends(get_db), _=Depends(_read)):
    """Test the app → self-hosted FreeSWITCH link (Setup 'Test connection' button):
    ESL auth + whether the BYOC trunk gateway is registered, before any real call."""
    _refresh(db)
    return sip_voice.health()


# ── Public self-hosted SIP softswitch webhooks (FreeSWITCH HTTAPI / XML) ───────
# Served when voice_provider routes to our own FreeSWITCH. Same fetch-instructions
# shape as TwiML/NCCO, but FreeSWITCH's HTTAPI XML dialect. See integrations/sip_voice.py.
@router.post("/sip/amd", dependencies=[Depends(reject_unverified_mutation_callback)])
async def sip_amd(request: Request, lead_id: str = "", db: Session = Depends(get_db)):
    """Auto-dial answer → machine gets the recorded drop; a live human transfers to
    your cell (when enabled). Reads mod_amd's result, which FreeSWITCH HTTAPI posts
    as the amd_result channel variable."""
    _refresh(db)
    raw = ""
    try:
        form = await request.form()
        raw = (form.get("amd_result") or form.get("variable_amd_result") or "").strip().lower()
    except Exception:
        pass
    answered_by = "machine" if "machine" in raw else ("human" if raw else "")
    return Response(sip_voice._httapi(sip_voice.amd_work(answered_by or None, lead_id or None)),
                    media_type=_XML)


@router.post("/sip/bridge", dependencies=[Depends(reject_unverified_mutation_callback)])
def sip_bridge(lead_phone: str = "", lead_id: str = "", db: Session = Depends(get_db)):
    """Returned after YOU answer a bridge call — consent, then dial the lead."""
    _refresh(db)
    return Response(sip_voice._httapi(sip_voice.bridge_work(lead_phone, lead_id or None)),
                    media_type=_XML)


@router.post("/sip/record-vm", dependencies=[Depends(reject_unverified_mutation_callback)])
def sip_record_vm(db: Session = Depends(get_db)):
    """Played when we call you to record your voicemail drop (FreeSWITCH)."""
    _refresh(db)
    return Response(sip_voice._httapi(sip_voice.record_vm_work()), media_type=_XML)


@router.post("/sip/vm-saved", dependencies=[Depends(reject_unverified_mutation_callback)])
async def sip_vm_saved(request: Request, db: Session = Depends(get_db)):
    """FreeSWITCH POSTs the recorded greeting here (multipart). Store it and point
    the voicemail drop at the hosted URL. Best-effort; always returns a valid doc."""
    try:
        form = await request.form()
        rec = form.get("vm-greeting.wav") or form.get("recording") or form.get("file")
        data = await rec.read() if hasattr(rec, "read") else None
        if data:
            from ..integrations import storage
            url = storage.upload_public(data, "voicemail/sip-greeting.wav", "audio/wav")
            if url:
                from .. import runtime_config
                runtime_config.save(db, "producer_voicemail_url", url)
    except Exception:
        db.rollback()
    return Response(sip_voice._httapi("<hangup/>"), media_type=_XML)


@router.post("/sip/event", dependencies=[Depends(reject_unverified_mutation_callback)])
async def sip_event(request: Request, lead_id: str = "", db: Session = Depends(get_db)):
    """FreeSWITCH call-status callback — mark the call row done when it completes."""
    try:
        form = await request.form()
    except Exception:
        form = {}
    uuid_ = (form.get("uuid") or form.get("Unique-ID") or "") if form else ""
    status = (form.get("status") or form.get("hangup_cause") or "").strip().lower() if form else ""
    if uuid_ and status:
        msg = db.query(Message).filter(Message.provider_id == uuid_,
                                       Message.channel == "call").first()
        if msg and msg.status == "Dialing":
            msg.status = "Sent" if status in ("completed", "answered", "normal_clearing") else "Missed"
            db.commit()
    return Response("", media_type=_XML)
