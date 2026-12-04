"""Point the business number's inbound webhooks at THIS app — hands-free.

The classic "texting isn't two-way" / "the number just rings the demo greeting"
bug is NOT an app bug: the carrier number's *inbound* webhooks still point at the
carrier's own demo responder (e.g. ``demo.twilio.com``) instead of our endpoints,
so a reply text or a return call never reaches us. Fixing it used to mean a manual
click in the Twilio/SignalWire console.

Since the app already holds the carrier credentials, it can set those webhooks
itself through the Compatibility API's ``IncomingPhoneNumbers`` resource — the
identical call on Twilio and SignalWire (see ``telco.py``). We point:

  • inbound SMS  → ``{base}/sms/inbound``          (two-way texting)
  • inbound Voice→ ``{base}/calls/twiml/inbound``  (the warm greeting + forward)

It is idempotent — a number whose webhook already matches is left untouched — and
no-ops cleanly when a carrier or ``PUBLIC_BASE_URL`` isn't set, so it is safe to
run on every boot and daily from the self-check.
"""
from __future__ import annotations

import logging
import re

import httpx

from ..config import settings
from . import telco

log = logging.getLogger("bruno.telco.provision")


def _base() -> str:
    return (settings.public_base_url or "").rstrip("/")


def _digits(phone: str | None) -> str:
    """Last 10 digits — match a number regardless of how the carrier formats it."""
    return re.sub(r"\D", "", phone or "")[-10:]


def _e164(phone: str | None) -> str:
    from . import sms as sms_int
    return sms_int._e164(phone)


def _plan(base: str) -> dict[tuple[str, str], dict]:
    """Which carrier number gets which inbound webhook. Keyed by (provider, E.164) so
    a number used for BOTH SMS and voice on one carrier is updated in a single call."""
    from . import sms as sms_int, twilio_voice

    sms_url = f"{base}/sms/inbound"
    voice_url = f"{base}/calls/twiml/inbound"
    plan: dict[tuple[str, str], dict] = {}

    sprov = telco.provider("sms")
    if sprov:
        for acct in ("insurance", "personal"):
            num = _e164(sms_int.number_for(acct, sprov))
            if num:
                p = plan.setdefault((sprov, num), {})
                p["SmsUrl"], p["SmsMethod"] = sms_url, "POST"

    vprov = telco.provider("voice")
    if vprov:
        num = _e164(twilio_voice._voice_number())
        if num:
            p = plan.setdefault((vprov, num), {})
            p["VoiceUrl"], p["VoiceMethod"] = voice_url, "POST"

    return plan


def _find_number(prov: str, e164: str) -> dict | None:
    """Look up the carrier's IncomingPhoneNumber record for a number (its SID + the
    currently-configured webhooks). Returns None if the carrier doesn't own it."""
    url = telco.api_url("IncomingPhoneNumbers.json", prov=prov)
    r = httpx.get(url, params={"PhoneNumber": e164, "PageSize": 50},
                  auth=telco.auth(prov=prov), timeout=15)
    if r.status_code >= 400:
        raise RuntimeError(f"{telco.label('sms', prov)} {r.status_code}: {(r.text or '')[:160]}")
    want = _digits(e164)
    for rec in (r.json().get("incoming_phone_numbers") or []):
        if _digits(rec.get("phone_number")) == want:
            return rec
    return None


def _needs_update(rec: dict, params: dict) -> bool:
    """True when any webhook we'd set differs from what the number already has, so an
    already-correct number is never re-written (and never dismisses a working setup)."""
    field = {"SmsUrl": "sms_url", "SmsMethod": "sms_method",
             "VoiceUrl": "voice_url", "VoiceMethod": "voice_method"}
    for key, value in params.items():
        cur = (rec.get(field[key]) or "").strip()
        if key.endswith("Method"):
            if cur.upper() != value.upper():
                return True
        elif cur.rstrip("/") != value.rstrip("/"):
            return True
    return False


def ensure_inbound_webhooks(*, force: bool = False) -> dict:
    """Set the business number's inbound SMS + Voice webhooks to this app on the
    active carrier(s). Idempotent; ``force`` rewrites even a matching number.

    Returns a structured report: ``{ok, updated, summary, numbers:[...]}`` — never
    raises (any carrier error is captured per-number) so callers can run it blindly."""
    base = _base()
    if not base:
        return {"ok": False, "updated": 0, "summary": "PUBLIC_BASE_URL not set — can't set webhooks.", "numbers": []}
    plan = _plan(base)
    if not plan:
        return {"ok": True, "updated": 0, "summary": "No carrier/number connected — nothing to point.", "numbers": []}

    numbers: list[dict] = []
    updated = 0
    for (prov, e164), params in plan.items():
        entry = {"number": e164, "provider": telco.label("sms", prov),
                 "set": sorted(k for k in params if not k.endswith("Method"))}
        try:
            rec = _find_number(prov, e164)
            if not rec:
                entry.update(status="not_found",
                             detail=f"{telco.label('sms', prov)} doesn't own {e164}.")
                numbers.append(entry)
                continue
            if not force and not _needs_update(rec, params):
                entry.update(status="already_set", detail="Webhooks already point here.")
                numbers.append(entry)
                continue
            sid = rec.get("sid")
            url = telco.api_url(f"IncomingPhoneNumbers/{sid}.json", prov=prov)
            r = httpx.post(url, data=params, auth=telco.auth(prov=prov), timeout=15)
            if r.status_code >= 400:
                entry.update(status="error",
                             detail=f"{telco.label('sms', prov)} {r.status_code}: {(r.text or '')[:160]}")
            else:
                updated += 1
                entry.update(status="updated", detail="Inbound webhooks now point at the app.")
        except Exception as exc:  # pragma: no cover - network guard
            entry.update(status="error", detail=str(exc)[:160])
        numbers.append(entry)

    errors = [n for n in numbers if n["status"] == "error"]
    ok = not errors
    if updated:
        summary = f"Pointed {updated} number(s)' inbound webhooks at the app."
    elif errors:
        summary = f"{len(errors)} number(s) could not be updated — see details."
    else:
        summary = "Inbound webhooks already correct."
    return {"ok": ok, "updated": updated, "summary": summary, "numbers": numbers}


def current_inbound_webhooks() -> dict:
    """Read-only view of what each business number's inbound webhooks point at RIGHT
    NOW — so Setup/diagnostics can show 'texts go to … / calls go to …' instead of a
    black box. Never raises; returns per-number status."""
    base = _base()
    plan = _plan(base) if base else {}
    out: list[dict] = []
    for (prov, e164), _params in plan.items():
        row = {"number": e164, "provider": telco.label("sms", prov)}
        try:
            rec = _find_number(prov, e164)
            if rec:
                row.update(sms_url=rec.get("sms_url") or None,
                           voice_url=rec.get("voice_url") or None)
            else:
                row["detail"] = f"{telco.label('sms', prov)} doesn't own {e164}."
        except Exception as exc:  # pragma: no cover - network guard
            row["detail"] = str(exc)[:160]
        out.append(row)
    return {"base_url": base or None, "expected_sms": f"{base}/sms/inbound" if base else None,
            "expected_voice": f"{base}/calls/twiml/inbound" if base else None, "numbers": out}
