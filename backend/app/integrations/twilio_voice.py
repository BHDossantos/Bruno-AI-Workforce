"""Twilio Voice — place + record calls.

Two ways to call a lead, both bridged through Twilio so the lead sees your
business caller-ID and the call is recorded (with a spoken consent notice for
two-party-consent states like MA/FL):

  • Bridge: Twilio rings YOUR phone first; when you answer it dials the lead and
    connects you. Works from any device — no browser needed.
  • Browser softphone: the Twilio Voice JS SDK calls out from the browser using
    a short-lived access token (for when your phone's dead).

Raw REST + a hand-rolled access-token JWT (PyJWT) — no Twilio SDK dependency.
No-ops cleanly when unconfigured.
"""
from __future__ import annotations

import logging
import re
import time
from urllib.parse import urlencode

import httpx
import jwt

from ..config import settings
from .. import outbound_guard, phone_numbers

log = logging.getLogger("bruno.voice")


# '(978) 254-1435' -> '+19782541435'. One shared normalizer (app/phone_numbers.py).
_e164 = phone_numbers.e164

_CONSENT = ("This call is with a licensed insurance producer and may be "
            "recorded for quality and training purposes.")


def _voice_number() -> str:
    from . import telco
    if telco.provider("voice") == "signalwire":
        return (settings.signalwire_voice_number or settings.signalwire_insurance_number
                or settings.signalwire_from_number or "")
    return (settings.twilio_voice_number or settings.twilio_insurance_number
            or settings.twilio_from_number or phone_numbers.business_number())


def _area_code(phone: str | None) -> str:
    """US area code (the 3 digits after +1), or '' if not a US number."""
    d = re.sub(r"\D", "", phone or "")
    if len(d) == 11 and d.startswith("1"):
        d = d[1:]
    return d[:3] if len(d) == 10 else ""


def local_presence_from(dest_phone: str | None) -> str:
    """Pick the caller-ID that best matches the lead's AREA CODE — 'local presence'
    dialing, which lifts answer rates 2-4x because people pick up a local number far
    more than an out-of-area one. Reads a comma-separated pool of owned SignalWire
    numbers (E.164) from ``local_presence_numbers``; returns the one whose area code
    matches the destination, else the default voice number. With no pool set it simply
    returns the default — so this is safe and a no-op until you add area-code numbers."""
    default = _voice_number()
    pool = (settings.local_presence_numbers or "").strip()
    if not pool:
        return default
    want = _area_code(dest_phone)
    if not want:
        return default
    for raw in pool.split(","):
        num = _e164(raw.strip())
        if num and _area_code(num) == want:
            return num
    return default


# US toll-free prefixes (the 3 digits after +1). A toll-free number used as the
# caller-ID (ANI) on a BRIDGED PSTN leg causes one/two-way silence on many carrier
# routes — the classic "transfer connects but there's no audio". Bridged legs must
# present a LOCAL (geographic) number, so we detect and avoid toll-free here.
_TOLLFREE_PREFIXES = {"800", "833", "844", "855", "866", "877", "888", "822", "880", "887", "889"}


def _is_tollfree(e164: str | None) -> bool:
    return _area_code(e164) in _TOLLFREE_PREFIXES


def bridge_caller_id(dest_phone: str | None = None) -> str:
    """Caller-ID for BRIDGED legs that ring the producer — the live-answer transfer
    and the inbound forward-to-cell. These MUST NOT present a toll-free number: a
    toll-free ANI on a bridged PSTN leg is dropped/one-way on most carriers, which is
    the "connected but silent" transfer. Preference order:
      1. an explicit ``transfer_caller_id`` the owner set (a local DID),
      2. a non-toll-free number from the local-presence pool (area-code match first),
      3. the default voice number — even if toll-free, as a last resort so calls still
         flow; ``bridge_audio_warning()`` then flags that audio will be silent until a
         local number is added. Must be a number owned on the ACTIVE voice carrier."""
    explicit = _e164(settings.transfer_caller_id or "")
    if explicit and not _is_tollfree(explicit):
        return explicit
    pool = (settings.local_presence_numbers or "").strip()
    local = [n for n in (_e164(x.strip()) for x in pool.split(",")) if n and not _is_tollfree(n)]
    if local:
        want = _area_code(dest_phone)
        for n in local:
            if want and _area_code(n) == want:
                return n
        return local[0]
    return _e164(_voice_number()) or _voice_number()


def bridge_audio_warning() -> str | None:
    """Non-None when bridged legs would still present a toll-free caller-ID — i.e. the
    transfer/forward will have NO audio. Names the exact one-line fix so the Call List
    and Setup can surface it instead of leaving a silent transfer unexplained."""
    cid = bridge_caller_id()
    if cid and _is_tollfree(cid):
        return ("Transfers will have NO audio: your caller-ID (" + pretty_phone(cid) +
                ") is toll-free, and a toll-free number can't carry audio on a bridged "
                "call. Add a LOCAL (non-toll-free) number owned on your calling carrier "
                "in Setup → Calling (‘Transfer caller-ID’ or the local-presence pool).")
    return None


def _transfer_number() -> str:
    """Where a live-answered auto-dial is transferred — the producer's CELL first,
    then the callback number as a fallback. So 'someone answers → my cell rings.'"""
    return _e164(settings.producer_cell or settings.producer_callback)


def _callback_number() -> str:
    """The phone the bridge / test call rings FIRST (you), then connects the lead.
    Uses the callback field, falling back to the cell — so calling works when EITHER
    is set (the callback field is often left blank while the cell is filled in)."""
    return _e164(settings.producer_callback or settings.producer_cell)


def pretty_phone(e164: str) -> str:
    """Human-readable US number for the UI: '+16039308272' -> '+1 (603) 930-8272'.
    Non-US / short numbers are returned as-is so we never mangle them."""
    d = re.sub(r"\D", "", e164 or "")
    if len(d) == 11 and d.startswith("1"):
        return f"+1 ({d[1:4]}) {d[4:7]}-{d[7:]}"
    return e164 or ""


def dial_targets() -> dict:
    """The exact numbers the calling engine will use RIGHT NOW — so the UI can show
    'we will ring THIS number' instead of leaving it a black box. This is the single
    most common reason 'the call says done but my phone never rang': the number being
    rung isn't the phone in your hand, and nothing surfaced which number it was."""
    rings = _callback_number()
    transfers = _transfer_number()
    caller = _e164(_voice_number()) or _voice_number()
    # Did the rung number come from the explicit callback field, or fall back to the
    # (possibly stale) cell default? Surfacing this tells you where to fix it.
    source = "callback" if _e164(settings.producer_callback) else (
        "cell" if _e164(settings.producer_cell) else "none")
    bridge_cid = bridge_caller_id(transfers)
    return {
        "rings_first": rings,
        "rings_first_pretty": pretty_phone(rings),
        "transfers_to": transfers,
        "transfers_to_pretty": pretty_phone(transfers),
        "caller_id": caller,
        "caller_id_pretty": pretty_phone(caller),
        "rings_source": source,
        # The caller-ID presented on the BRIDGED transfer/forward legs (must be local,
        # not toll-free) + a plain-English warning when it isn't — so a silent transfer
        # is explained and fixable right on the Call List instead of a mystery.
        "bridge_caller_id": bridge_cid,
        "bridge_caller_id_pretty": pretty_phone(bridge_cid),
        "bridge_audio_warning": bridge_audio_warning(),
    }


def _config_gap() -> str | None:
    """The SPECIFIC missing piece for bridge calling, so the UI can name the exact
    fix instead of a generic 'not connected'. Returns None when fully configured."""
    from . import telco
    if not telco.configured("voice"):
        return ("Telephony isn't connected — add your Twilio Account SID and Auth "
                "Token in Setup (both are required; the Auth Token field shows blank "
                "on reload, so re-enter it).")
    if not _voice_number():
        return "No caller-ID number set — add your Twilio voice number in Setup."
    if not _callback_number():
        return ("No callback number — add YOUR cell in E.164 form (e.g. +16035551234) "
                "in Setup → Calling; it rings first, then connects the lead.")
    return None


def is_configured() -> bool:
    """Bridge calling: a Twilio-compatible carrier (Twilio or SignalWire) + a
    caller-ID number + a phone to ring you back on (callback or cell)."""
    return _config_gap() is None


def browser_configured() -> bool:
    """Browser softphone: also needs an API Key + a TwiML App SID."""
    return bool(settings.twilio_account_sid and _voice_number()
                and settings.twilio_api_key_sid and settings.twilio_api_key_secret
                and settings.twilio_twiml_app_sid)


def _base_url() -> str:
    return (settings.public_base_url or "").rstrip("/")


def _xml(body: str) -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>'


def _dial_lead(lead_phone: str, lead_id: str | None) -> str:
    """TwiML that dials the lead with our caller-ID, plays the consent notice TO
    the lead when they answer, and records the bridged call."""
    base, rec = _base_url(), settings.call_recording_enabled
    num = _e164(lead_phone) or lead_phone
    announce = (f'<Number url="{base}/calls/twiml/announce">{num}</Number>'
                if (rec and base) else f'<Number>{num}</Number>')
    # answerOnBridge keeps YOUR leg on ringback until the lead actually answers
    # (without it the call can drop in a few seconds); timeout gives the lead time
    # to pick up. callerId must be a Twilio number you own, in E.164 — a value stored
    # with formatting ("(978)…") is an invalid callerId and Twilio drops the <Dial>.
    caller_id = _e164(_voice_number()) or _voice_number()
    attrs = f' callerId="{caller_id}" answerOnBridge="true" timeout="30"'
    if base:
        # After the Dial ends, Twilio POSTs the real outcome (completed / no-answer /
        # busy / failed) here — so a dropped call records WHY instead of us guessing.
        attrs += (f' action="{base}/calls/dial-status'
                  f'{("?lead_id=" + lead_id) if lead_id else ""}"')
    if rec and base:
        attrs += (' record="record-from-answer-dual"'
                  f' recordingStatusCallback="{base}/calls/recording'
                  f'{("?lead_id=" + lead_id) if lead_id else ""}"')
    return _xml(f'<Dial{attrs}>{announce}</Dial>')


def announce_twiml() -> str:
    """Played to the lead on answer, before bridging — the recording consent."""
    return _xml(f'<Say>{_CONSENT}</Say>')


def bridge_twiml(lead_phone: str, lead_id: str | None) -> str:
    return _dial_lead(lead_phone, lead_id)


def outbound_twiml(to: str, lead_id: str | None) -> str:
    """TwiML for a browser-softphone outbound call (Twilio hits the TwiML App)."""
    return _dial_lead(to, lead_id)


def inbound_twiml(forward: bool = True) -> str:
    """Played when someone CALLS OUR NUMBER back. Greets them as Thrust Insurance
    and forwards the call to the producer's cell (E.164 caller-ID = our own number
    so the carrier accepts the <Dial>); if it isn't answered, takes a short
    voicemail. Point your SignalWire number's 'When a call comes in' webhook here.

    ``forward=False`` (calls paused in-app, or the Emergency Stop) does NOT ring the
    cell — the caller gets a short message and voicemail instead, so pausing calls in
    the app actually stops the producer's phone from ringing on call-backs too."""
    # Greet as "<producer first name> with Thrust Insurance" (editable via the
    # producer_name setting; defaults to Bruno).
    producer_first = (settings.producer_name or "Bruno").split()[0] or "Bruno"
    # A natural, non-robotic neural TTS voice for every spoken prompt.
    say = 'voice="Polly.Matthew-Neural"'
    greeting = (f"<Say {say}>Hi there, and thank you so much for calling! I hope you're "
                f"having a great day. You've reached {producer_first} with Thrust Insurance. "
                "Hang tight for just a moment while I connect you with a licensed "
                "producer who'd love to help you out.</Say>")
    to = _transfer_number()
    if not forward or not to:  # paused, or no forwarding number — take a message
        msg = (f"Hi there, and thank you so much for calling {producer_first} with Thrust "
               "Insurance. I hope you're having a great day! We're sorry we just missed you "
               "— everyone's with other clients right now. Please leave your name and "
               "number after the tone, and we'll give you a call right back. Thanks again, "
               "and take care.")
        return _xml(f"<Say {say}>{msg}</Say>"
                    '<Record maxLength="120" playBeep="true"/>')
    # Local (non-toll-free) caller-ID so the forwarded leg to the cell carries audio.
    caller_id = bridge_caller_id(to)
    cid = f' callerId="{caller_id}"' if caller_id else ""
    # timeout=20: ring the cell ~20s. If unanswered the document continues to the
    # voicemail prompt below (a completed/answered call never reaches it).
    dial = f'<Dial{cid} timeout="20">{to}</Dial>'
    voicemail = (f"<Say {say}>Aw, sorry we missed you — thanks so much for your patience! "
                 "Please leave your name and number after the tone, and we'll give you a "
                 'call right back. Have a wonderful day.</Say>'
                 '<Record maxLength="120" playBeep="true"/>')
    return _xml(greeting + dial + voicemail)


@outbound_guard.provider("call", result="tuple", recipient="lead_phone", ready=lambda _: is_configured(),
                         validate=lambda _: outbound_guard.voice_preflight())
def place_bridge_call(lead_phone: str, lead_id: str | None) -> tuple[str | None, str | None]:
    """Ring the producer's phone; on answer, Twilio bridges to the lead. Returns
    (call_sid, error)."""
    if not is_configured():
        return None, _config_gap() or "Calling not connected — check Setup → Calling."
    base = _base_url()
    if not base:
        return None, "PUBLIC_BASE_URL is not set, so Twilio can't reach the call webhooks."
    to_lead = _e164(lead_phone)
    if not to_lead:
        return None, "lead has no valid phone number"
    # URL-encode the query params — a raw '(978) 254-1435' makes Twilio reject the
    # callback URL (code 21205 'Url is not a valid URL').
    bridge_q = urlencode({k: v for k, v in {"lead_phone": to_lead, "lead_id": lead_id}.items() if v})
    status_q = urlencode({"lead_id": lead_id}) if lead_id else ""
    from . import telco
    url = telco.api_url("Calls.json", "voice")
    data = {
        "To": _callback_number(),                  # ring YOU first (callback or cell)
        "From": _e164(_voice_number()),            # E.164 required — SignalWire 21212 otherwise
        "Url": f"{base}/calls/twiml/bridge?{bridge_q}",
        "StatusCallback": f"{base}/calls/status" + (f"?{status_q}" if status_q else ""),
        # Capture ringing + terminal events so the timeline shows whether SignalWire
        # actually RANG the phone (vs. accepting the call then dropping it), and the
        # real failure reason if it never connected.
        "StatusCallbackEvent": ["initiated", "ringing", "answered", "completed"],
    }
    try:
        r = httpx.post(url, data=data, auth=telco.auth("voice"), timeout=20)
        if r.status_code >= 400:
            return None, f"{telco.label('voice')} {r.status_code}: {(r.text or '')[:160]}"
        return r.json().get("sid"), None
    except Exception as exc:  # pragma: no cover - network guard
        return None, f"Call failed: {str(exc)[:160]}"


def test_twiml() -> str:
    """What the test call plays when you answer — a plain confirmation."""
    return _xml("<Say>Your Bruno A I calling is set up and working. "
                "The auto dialer will call your leads and connect them to this phone. "
                "Goodbye.</Say>")


def _test_call_preflight(_):
    from . import telco
    if not telco.configured("voice"):
        return "Calling carrier not connected — add carrier credentials in Setup."
    if not _voice_number():
        return "No caller-ID number set — add your carrier number in Setup."
    if not _callback_number():
        return "No callback cell number — enter your cell in Setup."
    if not _base_url():
        return "PUBLIC_BASE_URL is not set; carrier cannot reach the webhook."
    return None


@outbound_guard.provider("call", recipient=lambda _: _callback_number(), validate=_test_call_preflight)
def place_test_call() -> tuple[str | None, str | None]:
    """Ring the producer's own phone with a confirmation message — a one-tap way to
    prove the carrier credentials + caller-ID + callback number all work end to end,
    without touching a real lead. Returns (call_sid, error)."""
    from . import telco
    if not telco.configured("voice"):
        return None, ("Calling carrier not connected — paste your SignalWire API Token "
                      "(or Twilio creds) in Setup.")
    if not _voice_number():
        return None, "No caller-ID number set — add your SignalWire/Twilio number in Setup."
    to = _callback_number()
    if not to:
        return None, "No callback number — enter your cell in Setup → Calling ('Your cell to ring')."
    base = _base_url()
    if not base:
        return None, f"PUBLIC_BASE_URL is not set, so {telco.label('voice')} can't reach the webhook."
    data = {"To": to, "From": _e164(_voice_number()),
            "Url": f"{base}/calls/twiml/test"}
    try:
        r = httpx.post(telco.api_url("Calls.json", "voice"), data=data,
                       auth=telco.auth("voice"), timeout=20)
        if r.status_code >= 400:
            return None, f"{telco.label('voice')} {r.status_code}: {(r.text or '')[:200]}"
        return r.json().get("sid"), None
    except Exception as exc:  # pragma: no cover - network guard
        return None, f"Call failed: {str(exc)[:160]}"


# ── Auto-dial with answering-machine detection: leave a voicemail or transfer ──
def get_call_status(sid: str) -> dict:
    """Read a call's REAL outcome back from the carrier (SignalWire/Twilio) — so the
    app can tell you what actually happened instead of guessing. Returns status
    (queued/ringing/in-progress/completed/busy/no-answer/failed/canceled) + duration."""
    from . import telco
    if not sid:
        return {"status": None, "error": "no sid"}
    try:
        r = httpx.get(telco.api_url(f"Calls/{sid}.json", "voice"),
                      auth=telco.auth("voice"), timeout=15)
        if r.status_code >= 400:
            return {"status": None, "error": f"{telco.label('voice')} {r.status_code}: {(r.text or '')[:160]}"}
        j = r.json()
        return {"status": (j.get("status") or "").lower(), "duration": j.get("duration"),
                "to": j.get("to"), "from": j.get("from"),
                "sip_code": j.get("sip_response_code") or j.get("answered_by")}
    except Exception as exc:  # pragma: no cover - network guard
        return {"status": None, "error": str(exc)[:160]}


def poll_call_outcome(sid: str, *, tries: int = 9, delay: float = 2.0) -> dict:
    """Poll the carrier for a call's terminal outcome (up to ~tries*delay seconds) and
    return a plain-English verdict that names the fix — used by the Test button so one
    click reads SignalWire's own result without you digging in its dashboard."""
    from . import telco
    terminal = {"completed", "busy", "no-answer", "failed", "canceled"}
    last = {"status": None}
    for _ in range(max(1, tries)):
        last = get_call_status(sid)
        st = last.get("status")
        if st in terminal:
            break
        if last.get("error"):
            break
        time.sleep(delay)
    st = last.get("status")
    label = telco.label("voice")
    if st == "completed":
        verdict = f"✅ {label} says the call COMPLETED — your phone rang and connected. If you didn't hear it, check Do-Not-Disturb / silent mode on the phone."
    elif st == "no-answer":
        verdict = f"📴 {label} says NO-ANSWER — meaning it DID ring but wasn't picked up. So the number/route works; just answer next time (or it went to voicemail)."
    elif st == "busy":
        verdict = f"📵 {label} says BUSY — the line was busy. The route works; try again."
    elif st in ("failed", "canceled"):
        verdict = (f"❌ {label} says the call FAILED/CANCELED — it never rang. This is a "
                   "SignalWire number/config issue, almost always: the FROM number isn't "
                   "Voice-enabled (SMS-only), or outbound calling to that destination is "
                   "blocked. In SignalWire → Phone Numbers, confirm the number is Voice-capable, "
                   "and that it's the number saved in Setup → Calling.")
    elif st in ("in-progress", "ringing", "queued", "initiated"):
        # The call is LIVE on the carrier — it wasn't rejected. 'in-progress' means it
        # actually CONNECTED (something answered): your handset, or your carrier's
        # voicemail. So creds / token / space / project / caller-ID / webhook are all
        # correct — nothing left to fix in the app. If your phone never audibly rang,
        # the call was answered before it reached you, which is the classic signature of
        # your MOBILE carrier flagging the SignalWire caller-ID as spam and routing it
        # straight to voicemail — not an app problem.
        connected = st == "in-progress"
        lead = ("✅ CONNECTED" if connected else f"'{st}'")
        verdict = (
            f"{'✅' if connected else '⏳'} {label} shows the call as {lead} — the call went "
            "through and was NOT rejected, so your credentials, caller-ID number, and "
            "webhook are all correct (nothing left to fix in the app). "
            + ("Since it connected but your handset didn't audibly ring, the call was "
               "answered before it reached you — almost always your mobile carrier "
               "sending the SignalWire number to voicemail as suspected spam. Fixes: "
               "register the number for branded/verified caller-ID (CNAM / 10DLC) in "
               "SignalWire, or try calling a landline/second phone to confirm it rings there. "
               if connected else
               "Give it a few more seconds and re-check; if it stays like this, open the "
               "SignalWire → Voice → Logs entry for this call for the final status.")
        )
    elif last.get("error"):
        verdict = f"⚠️ Couldn't read the call status from {label}: {last['error']}"
    else:
        verdict = (f"⏳ {label} still shows the call as '{st or 'unknown'}' after a few seconds "
                   "(not a final result yet). If your phone didn't ring, check the SignalWire "
                   "Voice logs for this call.")
    return {"status": st, "verdict": verdict, "raw": last}


def voicemail_configured() -> bool:
    """True once the producer has recorded their voicemail drop."""
    return bool(settings.producer_voicemail_url)


def _amd_is_human(answered_by: str | None) -> bool:
    """Treat human AND unknown as 'human' — better to connect you to a real person
    than to accidentally leave a voicemail for someone who's actually on the line."""
    return (answered_by or "").strip().lower() in ("human", "", "unknown")


def _vm_fallback_text() -> str:
    return (f"Hi, this is {settings.producer_name} with Thrust Insurance. I'm following up on the "
            "insurance quote you requested. Please give me a call back whenever you have a moment. "
            "Thank you and talk soon.")


def _transfer_missed_text() -> str:
    """Said to a LIVE lead when the transfer to the producer's cell wasn't answered."""
    return (f"I'm sorry, {settings.producer_name} just stepped away for a moment. "
            "He'll call you right back very shortly about your insurance quote. "
            "Thank you for your patience.")


def transfer_missed_twiml() -> str:
    """Played to a LIVE lead when the transfer to the producer's cell isn't picked up —
    so an interested human who answered hears a real callback promise (plus the recorded
    voicemail if we have one) instead of dead air. A dropped live answer is the single
    worst outcome of the transfer leg failing (the producer's cell is screened / on DND /
    forwarded), so we always leave the caller something."""
    body = f'<Say>{_transfer_missed_text()}</Say>'
    if settings.producer_voicemail_url:
        body += f'<Play>{settings.producer_voicemail_url}</Play>'
    return _xml(body)


def amd_twiml(answered_by: str | None, lead_id: str | None) -> str:
    """After the carrier detects who answered our call to the lead:
      • human + transfers ON → transfer to the producer's phone (bridged + recorded);
      • machine, OR transfers OFF → play the producer's recorded voicemail (real voice).

    Honors ``auto_dial_transfer_enabled`` exactly like the Plivo/Vonage/SIP paths do —
    when it's off (the safe default), EVERY answered call gets the voicemail drop instead
    of ringing a cell that may be screened/unreachable, so leads reliably hear your
    message even when the carrier's machine-detection is unsure (it often reports
    'unknown', which we'd otherwise treat as a human and try to transfer)."""
    base = _base_url()
    if settings.auto_dial_transfer_enabled and _amd_is_human(answered_by):
        num = _transfer_number()   # transfer a live answer to the producer's cell
        # answerOnBridge: while YOUR cell rings, the lead hears real ringback (not dead
        # silence), so they stay on the line — and the call is only marked answered once
        # you pick up. Without it a lead sits in silence during the ring and hangs up,
        # so you answer to a dead line ("transfer connects but it's silent").
        # callerId must be a LOCAL (non-toll-free) number: a toll-free ANI on this
        # bridged leg is the actual cause of a two-way-silent transfer.
        attrs = f' answerOnBridge="true" callerId="{bridge_caller_id(num)}" timeout="25"'
        if settings.call_recording_enabled and base:
            attrs += (' record="record-from-answer-dual"'
                      f' recordingStatusCallback="{base}/calls/recording'
                      f'{("?lead_id=" + lead_id) if lead_id else ""}"')
        # When the transfer to your cell isn't answered, control returns here — hand it
        # to /amd-transfer-result so the LIVE lead gets a callback message instead of
        # dead air (and we log that your cell didn't ring). Needs base to be reachable.
        if base:
            attrs += (f' action="{base}/calls/amd-transfer-result'
                      f'{("?lead_id=" + lead_id) if lead_id else ""}"')
        return _xml('<Say>Please hold — connecting you with a licensed insurance producer. '
                    'This call may be recorded for quality.</Say>'
                    f'<Dial{attrs}>{num}</Dial>')
    # Machine answered, OR transfers are off → leave the recorded voicemail (your real
    # voice), else a spoken fallback. This is the path that reliably lands your message.
    vm = settings.producer_voicemail_url
    return _xml(f'<Play>{vm}</Play>' if vm else f'<Say>{_vm_fallback_text()}</Say>')


def record_vm_twiml() -> str:
    """Played when we call the producer to capture their voicemail drop."""
    base = _base_url()
    return _xml('<Say>Record the voicemail you want left for leads after the beep. '
                'Press the pound key when you are done.</Say>'
                f'<Record action="{base}/calls/vm-saved" maxLength="60" '
                'finishOnKey="#" playBeep="true"/>')


@outbound_guard.provider("auto-call", result="tuple", recipient="lead_phone", ready=lambda _: is_configured(),
                         validate=lambda _: outbound_guard.voice_preflight())
def place_auto_call(lead_phone: str, lead_id: str | None, reservation_id: str | None = None) -> tuple[str | None, str | None]:
    """Dial the LEAD directly with answering-machine detection. On answer Twilio hits
    /calls/twiml/amd, which transfers a human to your phone or drops your voicemail on
    a machine. Returns (call_sid, error)."""
    if settings.auto_dial_capacity_enabled and not reservation_id:
        return outbound_guard.no_attempt("Capacity mode requires a reserved handler", "capacity")
    if not is_configured():
        return None, _config_gap() or "Calling not connected — check Setup → Calling."
    base = _base_url()
    if not base:
        return None, "PUBLIC_BASE_URL is not set, so Twilio can't reach the call webhooks."
    to_lead = _e164(lead_phone)
    if not to_lead:
        return None, "lead has no valid phone number"
    q = urlencode({k: v for k, v in {"lead_phone": to_lead, "lead_id": lead_id}.items() if v})
    status_q = urlencode({"lead_id": lead_id}) if lead_id else ""
    from . import telco
    url = telco.api_url("Calls.json", "voice")
    data = {
        "To": to_lead,                       # dial the LEAD directly (not you first)
        # Local presence: show a caller-ID in the lead's own area code when we own one
        # (falls back to the default number) — a local number gets answered far more.
        "From": _e164(local_presence_from(to_lead)) or _e164(_voice_number()),
        "Url": f"{base}/calls/twiml/amd?{q}",
        "MachineDetection": "DetectMessageEnd",   # wait for the beep so the whole VM lands
        "MachineDetectionTimeout": "15",
        "StatusCallback": f"{base}/calls/status" + (f"?{status_q}" if status_q else ""),
        # Capture ringing + terminal events so the timeline shows whether SignalWire
        # actually RANG the phone (vs. accepting the call then dropping it), and the
        # real failure reason if it never connected.
        "StatusCallbackEvent": ["initiated", "ringing", "answered", "completed"],
    }
    if reservation_id:
        from uuid import UUID
        rid = str(UUID(reservation_id))
        data["Url"] = f"{base}/calls/capacity/amd?reservation_id={rid}"
        data["StatusCallback"] = f"{base}/calls/capacity/status?reservation_id={rid}"
    try:
        r = httpx.post(url, data=data, auth=telco.auth("voice"), timeout=20)
        if r.status_code >= 400:
            return None, f"{telco.label('voice')} {r.status_code}: {(r.text or '')[:160]}"
        return r.json().get("sid"), None
    except Exception as exc:  # pragma: no cover - network guard
        return None, f"Auto-call failed: {str(exc)[:160]}"


@outbound_guard.provider("call", recipient=lambda _: settings.producer_callback, ready=lambda _: is_configured(),
                         validate=lambda _: outbound_guard.voice_preflight())
def record_voicemail_call() -> tuple[str | None, str | None]:
    """Ring the producer's phone so they can record the voicemail drop in their own
    voice. The recording is saved via the /calls/vm-saved webhook."""
    from . import telco
    if not (telco.configured("voice") and _voice_number() and settings.producer_callback):
        return None, "Add SignalWire or Twilio + your callback number on Setup first."
    base = _base_url()
    if not base:
        return None, "PUBLIC_BASE_URL is not set, so the carrier can't reach the record webhook."
    url = telco.api_url("Calls.json", "voice")
    data = {"To": _e164(settings.producer_callback), "From": _e164(_voice_number()),
            "Url": f"{base}/calls/twiml/record-vm"}
    try:
        r = httpx.post(url, data=data, auth=telco.auth("voice"), timeout=20)
        if r.status_code >= 400:
            return None, f"{telco.label('voice')} {r.status_code}: {(r.text or '')[:160]}"
        return r.json().get("sid"), None
    except Exception as exc:  # pragma: no cover - network guard
        return None, f"Record call failed: {str(exc)[:160]}"


def access_token(identity: str) -> str | None:
    """Mint a Twilio Voice access token (JWT) for the browser softphone."""
    if not browser_configured():
        return None
    now = int(time.time())
    payload = {
        "jti": f"{settings.twilio_api_key_sid}-{now}",
        "iss": settings.twilio_api_key_sid,
        "sub": settings.twilio_account_sid,
        "iat": now, "exp": now + 3600,
        "grants": {
            "identity": identity,
            "voice": {
                "outgoing": {"application_sid": settings.twilio_twiml_app_sid},
                "incoming": {"allow": True},
            },
        },
    }
    return jwt.encode(payload, settings.twilio_api_key_secret, algorithm="HS256",
                      headers={"cty": "twilio-fpa;v=1", "typ": "JWT"})
