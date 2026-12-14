"""Fail-closed provider reservations; independent transactions survive caller rollback.

Pending/unknown outcomes hold the recipient indefinitely, including across a restart
or a new operation key. They require provider reconciliation, never a timeout retry.
This provides at-most-one invocation per key, NOT exactly-once external delivery.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import wraps
from inspect import signature
from typing import NamedTuple
from hashlib import sha256
import json
import zlib

from sqlalchemy import delete, select, text, update, func
from sqlalchemy.dialects.postgresql import insert

from . import suppression_boundary
from .database import engine
from .models import OutboundAttempt, OutboundHold, OutboundQuota, Message, OutboundMessagePolicy


class DeliveryIssue(str):
    """String-compatible error with explicit outcome metadata for queue decisions."""
    def __new__(cls, message, *, kind="held", code="held", attempt_key=None, retryable=False):
        value = super().__new__(cls, message)
        value.kind, value.code = kind, code
        value.attempt_key, value.retryable = attempt_key, retryable
        return value

    def __getnewargs_ex__(self):
        return (str(self),), {"kind": self.kind, "code": self.code,
                              "attempt_key": self.attempt_key, "retryable": self.retryable}


class DeliveryResult(NamedTuple):
    provider_id: str | None
    error: str | None

    @property
    def outcome(self):
        return "accepted" if self.provider_id else getattr(self.error, "kind", "uncertain")


def no_attempt(message, code, *, retryable=True):
    return DeliveryResult(None, DeliveryIssue(message, kind="not_attempted", code=code, retryable=retryable))


def retryable_without_reconciliation(error):
    # Unknown legacy strings must never imply a safe retry.
    return isinstance(error, DeliveryIssue) and error.kind == "not_attempted" and error.retryable


def held(message, key, *, kind="held", code="held"):
    return DeliveryResult(None, DeliveryIssue(message, kind=kind, code=code, attempt_key=key))


def voice_preflight():
    from .config import settings
    from urllib.parse import urlparse
    base = urlparse((settings.public_base_url or "").strip())
    if base.scheme not in ("http", "https") or not base.netloc:
        return no_attempt("PUBLIC_BASE_URL must be an absolute callback URL; no call made", "configuration").error
    return None


class DeferredDelivery(str):
    """External worker owns the action; keep pending until its authenticated result."""


class RejectedDelivery(str):
    """Provider explicitly rejected before acceptance; safe to try another provider."""


_active = ContextVar("outbound_active", default=None)


class _Busy(Exception):
    pass


def digest(*parts) -> str:
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":"),
                             sort_keys=True).encode()).hexdigest()


def recipient_scope(channel, recipient):
    value = (recipient or "").strip().lower()
    if channel in ("sms", "whatsapp", "auto-call", "call"):
        from .integrations.sms import _e164
        value = _e164(value.removeprefix("whatsapp:"))
    family = "email" if channel == "campaign" else "sms" if channel == "whatsapp" else "call" if channel == "auto-call" else channel
    return digest(family, value)


def quota_limit(channel):
    from .config import settings
    if channel in ("email", "campaign"):
        from .outreach import daily_send_cap
        return daily_send_cap()
    if channel in ("sms", "whatsapp"):
        return settings.sms_daily_send_cap
    if channel in ("auto-call", "call"):
        return min(settings.call_daily_cap, settings.auto_dial_daily_cap)
    return None


def provider(channel, *, result="tuple", recipient="to", ready=None, validate=None, normalize=None):
    """Guard public transport entry points, sharing a caller's matching reservation.

    Optional operation_key/replay_accepted keywords are consumed by this wrapper.
    Direct legacy calls use permanent content identity and do not replay success.
    """
    def decorate(fn):
        sig = signature(fn)
        @wraps(fn)
        def wrapped(*args, **kwargs):
            operation = kwargs.pop("operation_key", None)
            replay = kwargs.pop("replay_accepted", False)
            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()
            values = bound.arguments
            if normalize:
                normalize(values)
            target = recipient(values) if callable(recipient) else values.get(recipient)
            def refused(reason, code="validation", retryable=False):
                issue = reason if isinstance(reason, DeliveryIssue) else no_attempt(reason, code, retryable=retryable).error
                return DeliveryResult(None, issue) if result == "tuple" else False if result == "bool" else None
            if channel in ("sms", "whatsapp") and not (values.get("body") or "").strip():
                return refused("Empty message; no provider call made", "empty_body")
            if validate:
                reason = validate(values)
                if reason:
                    return refused(reason)
            if not target:
                return refused("No recipient configured")
            if channel in ("sms", "whatsapp", "call", "auto-call"):
                from .integrations.sms import _e164
                if not _e164(target.removeprefix("whatsapp:")):
                    return refused("Invalid recipient number; no provider call made")
            if ready and not ready(values):
                return refused("Provider not connected; no provider call made", "configuration", retryable=True)
            scope = recipient_scope(channel, target)
            if _active.get() == scope:
                return fn(*bound.args, **bound.kwargs)
            account = values.get("account", "direct")
            payload = {k: v for k, v in values.items() if k != recipient}
            if channel == "call":
                payload["purpose"] = fn.__name__
                operation = operation or digest(str(datetime.now(timezone.utc).date()), payload)
            if channel == "auto-call":
                from .integrations.sms import _e164
                account = "voice"
                operation = str(datetime.now(timezone.utc).date())
                payload = [_e164(target).lstrip("+")]
            def send():
                value = fn(*bound.args, **bound.kwargs)
                if result == "tuple":
                    return value
                # SMTP exposes acceptance without a provider receipt; store a local
                # acceptance reference, not a fabricated carrier receipt.
                return ("local-acceptance:" + digest(scope, payload) if result == "bool" and value else value or None), None
            receipt, error = invoke(channel, target, account,
                                    operation or digest(payload), payload, send,
                                    replay_accepted=replay)
            if result == "tuple":
                return DeliveryResult(receipt, error)
            return bool(receipt) if result == "bool" else receipt
        return wrapped
    return decorate


def persist_message_intent(values, *, daily_intent=None):
    """Commit the stable draft before any provider work, independent of its caller."""
    from .database import engine as intent_engine
    with intent_engine.begin() as conn:
        if not conn.execute(select(Message.id).where(Message.id == values["id"])).scalar():
            conn.execute(insert(Message).values(**values).on_conflict_do_nothing())
        if daily_intent:
            conn.execute(insert(OutboundMessagePolicy).values(message_id=values["id"], daily_intent=daily_intent)
                         .on_conflict_do_nothing())


def invoke(channel, recipient, account, operation, payload, send, *, replay_accepted=True, budget=None, daily_intent=None):
    """Return (provider_id, error). A replay never invokes `send` again.

    The callback must not retry or fail over after an ambiguous outcome. We store
    recipient/account for reconciliation and payload hashes, never bodies or raw
    provider errors. No caller transaction is committed here. DB errors before/after sending fail closed.
    """
    scope = recipient_scope(channel, recipient)
    key = digest(scope, account, operation)
    fingerprint = digest(payload)
    try:
        with engine.begin() as conn:
            reason = suppression_boundary.blocked(conn, *suppression_boundary.identity(channel, recipient))
            if reason:
                return no_attempt("Recipient suppressed; no provider call made", reason, retryable=False)
            if str(operation).startswith("message:"):
                from uuid import UUID
                try:
                    message_id = UUID(str(operation).split(":", 1)[1])
                except ValueError:
                    message_id = None
                if message_id:
                    persisted = conn.execute(select(OutboundMessagePolicy.daily_intent).where(
                        OutboundMessagePolicy.message_id == message_id)).scalar()
                    if not persisted and channel in ("email", "campaign"):
                        # Recognize unchanged stable first-touch drafts written by
                        # earlier versions of this draft PR, before policy storage.
                        original = conn.execute(select(Message.entity_type, Message.entity_id,
                            Message.to_email).where(Message.id == message_id)).first()
                        if original and original.entity_type in ("lead", "restaurant", "contact") and original.entity_id:
                            expected = digest("email-intent", (original.to_email or "").strip().lower(),
                                              f"first-touch:{original.entity_type}:{original.entity_id}")[:32]
                            if message_id.hex == expected:
                                persisted = "first-touch"
                                conn.execute(insert(OutboundMessagePolicy).values(
                                    message_id=message_id, daily_intent=persisted).on_conflict_do_nothing())
                    # Callers cannot clear the durable policy by omitting a flag.
                    daily_intent = persisted or daily_intent
            inserted = conn.execute(insert(OutboundAttempt).values(
                key=key, scope=scope, payload_hash=fingerprint, channel=channel,
                state="pending", recipient=(recipient or "").strip(), account=account,
                operation_ref=operation if str(operation).startswith("message:") else None
            ).on_conflict_do_nothing().returning(OutboundAttempt.key)).scalar()
            if not inserted:
                row = conn.execute(select(OutboundAttempt.__table__).where(
                    OutboundAttempt.key == key)).mappings().one()
                if row["payload_hash"] != fingerprint:
                    return held(f"Delivery held: operation payload changed ({key}).", key, code="payload_changed")
                if row["state"] == "accepted" and replay_accepted:
                    return DeliveryResult(row["provider_id"], None)
                return held(f"Delivery held: {row['state']}; reconcile attempt {key} before retrying.", key, code=row["state"])
            claimed = conn.execute(insert(OutboundHold).values(scope=scope, attempt_key=key)
                                   .on_conflict_do_nothing().returning(OutboundHold.scope)).scalar()
            if not claimed:
                raise _Busy()
            limit = quota_limit(channel) if budget is None else budget
            if limit is not None:
                # Messaging and all calls share their channel family budget across
                # accounts/providers/processes. Count attempts, not reported success.
                family = "email" if channel == "campaign" else "sms" if channel == "whatsapp" else "call" if channel == "auto-call" else channel
                quota_key = digest(family, str(datetime.now(timezone.utc).date()))
                start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
                channels = ["sms", "whatsapp"] if family == "sms" else [family]
                historical = conn.execute(select(func.count()).select_from(Message).where(
                    Message.direction == "outbound", Message.channel.in_(channels),
                    Message.sent_at >= start)).scalar() or 0
                conn.execute(insert(OutboundQuota).values(key=quota_key, used=historical,
                             capacity=max(0, limit)).on_conflict_do_nothing())
                # Never let a stale worker raise a lower cap already observed today.
                conn.execute(update(OutboundQuota).where(OutboundQuota.key == quota_key).values(
                    capacity=func.least(OutboundQuota.capacity, max(0, limit))))
                reserved = conn.execute(update(OutboundQuota).where(
                    OutboundQuota.key == quota_key, OutboundQuota.used < OutboundQuota.capacity
                ).values(used=OutboundQuota.used + 1).returning(OutboundQuota.key)).scalar()
                if not reserved:
                    # Commit the observed lower capacity even when this request is
                    # denied; roll back only its unused intent and recipient claim.
                    conn.execute(delete(OutboundHold).where(OutboundHold.scope == scope,
                                                            OutboundHold.attempt_key == key))
                    conn.execute(delete(OutboundAttempt).where(OutboundAttempt.key == key))
                    return no_attempt("Shared daily attempt budget exhausted; no provider call made.", "quota_exhausted")
            if daily_intent:
                # Durable recipient/account/day business budget, committed with the
                # attempt before provider work and independent of Message commits.
                slot = digest("daily-intent", scope, account, daily_intent,
                              str(datetime.now(timezone.utc).date()))
                won = conn.execute(insert(OutboundQuota).values(key=slot, used=1, capacity=1)
                                   .on_conflict_do_nothing().returning(OutboundQuota.key)).scalar()
                if not won:
                    # No provider handoff occurred. Remove only this request's
                    # provisional usage/claim, preserving the observed lower cap.
                    if limit is not None:
                        conn.execute(update(OutboundQuota).where(OutboundQuota.key == quota_key)
                                     .values(used=OutboundQuota.used - 1))
                    conn.execute(delete(OutboundHold).where(OutboundHold.scope == scope,
                                                            OutboundHold.attempt_key == key))
                    conn.execute(delete(OutboundAttempt).where(OutboundAttempt.key == key))
                    return no_attempt("Recipient already has this business action reserved today; no call made.", "daily_intent_exhausted")
    except _Busy:
        return no_attempt("Another pending/unknown action exists for this recipient; no new call made.", "recipient_busy")
    except Exception:
        return no_attempt("Reservation database unavailable; no provider call made.", "reservation_unavailable")

    token = _active.set(scope)
    try:
        with suppression_boundary.boundary(engine, channel, recipient) as reason:
            if reason:
                provider_id, error = no_attempt("Recipient suppressed; no provider call made", reason, retryable=False)
            else:
                provider_id, error = send()
        if provider_id:
            state = "accepted"
        elif isinstance(error, DeliveryIssue) and error.kind == "not_attempted":
            state = "not_attempted"
        elif isinstance(error, DeferredDelivery):
            state = "pending"
        elif isinstance(error, RejectedDelivery):
            state = "rejected"
        else:
            state = "unknown"
    except Exception:
        provider_id, state = None, "unknown"
    finally:
        _active.reset(token)
    try:
        with engine.begin() as conn:
            conn.execute(update(OutboundAttempt).where(OutboundAttempt.key == key).values(
                state=state, provider_id=provider_id, updated_at=func.now()))
            if state == "not_attempted":
                conn.execute(delete(OutboundAttempt).where(OutboundAttempt.key == key))
            if state in ("accepted", "rejected", "not_attempted"):
                conn.execute(delete(OutboundHold).where(OutboundHold.scope == scope,
                                                        OutboundHold.attempt_key == key))
    except Exception:
        # The provider may have accepted. Keep the committed pending reservation;
        # never return an ordinary retryable failure or attempt a second provider.
        return held(f"Delivery held: provider result could not be recorded; reconcile attempt {key}.", key, kind="uncertain", code="result_store_failed")
    if provider_id:
        return DeliveryResult(provider_id, None)
    if state == "not_attempted":
        return DeliveryResult(None, error)
    return held(f"Delivery held: {state}; reconcile attempt {key} before retrying.", key,
                kind="uncertain" if state == "unknown" else "held", code=state)


# The original single global scheduler lock (one-bigint advisory key space).
_LEGACY_SLOT = 741920316
# Per-job and per-lane locks use the two-int advisory key space (namespace, key),
# which can never collide with the legacy bigint key above.
_SLOT_NAMESPACE = 741920317


def _slot_key(name: str) -> int:
    """Stable signed 32-bit advisory-lock key for a job/lane name."""
    value = zlib.crc32(name.encode("utf-8"))
    return value - (1 << 32) if value >= (1 << 31) else value


def _release_slots(conn, keys: list[int], legacy_shared: bool) -> None:
    try:
        for key in reversed(keys):
            conn.execute(text("SELECT pg_advisory_unlock(:ns, :k)"), {"ns": _SLOT_NAMESPACE, "k": key})
        if legacy_shared:
            conn.execute(text("SELECT pg_advisory_unlock_shared(:k)"), {"k": _LEGACY_SLOT})
        conn.commit()
    except Exception:
        conn.invalidate()  # never return a locked connection to the pool
    keys.clear()


@contextmanager
def scheduler_slot(job: str | None = None, lanes=()):
    """Serialize scheduled work across instances on a dedicated PG connection.

    ``scheduler_slot()`` (no job) takes the old single global lock exclusively.

    ``scheduler_slot(job, lanes)`` lets independent jobs run side by side: it takes
    an exclusive lock for the job itself (the same job never overlaps, on any
    instance) plus one exclusive lock per sending lane it uses ("email", "sms",
    "call", "social"), so jobs that could message the same people on the same
    channel still never run at the same time. It also takes the legacy global key
    in SHARED mode, so during a rolling deploy an instance still running the old
    code (which takes that key exclusively) excludes every new-style job, and vice
    versa. Locks are tried without waiting, in a fixed order; if any is busy,
    everything already taken is released and the job is skipped, so there is no
    deadlock and no partial hold.

    Not a fencing guarantee after connection loss; provider reservations are the
    second line of protection. No lease expiry can steal a still-running job.
    """
    with engine.connect() as conn:
        if job is None:
            acquired = conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": _LEGACY_SLOT}).scalar()
            conn.commit()
            try:
                yield bool(acquired)
            finally:
                if acquired:
                    try:
                        conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _LEGACY_SLOT})
                        conn.commit()
                    except Exception:
                        conn.invalidate()  # never return a locked connection to the pool
            return
        names = [f"job:{job}"] + sorted(f"lane:{lane}" for lane in set(lanes or ()))
        held: list[int] = []
        legacy_shared = False
        acquired = False
        try:
            legacy_shared = bool(conn.execute(
                text("SELECT pg_try_advisory_lock_shared(:k)"), {"k": _LEGACY_SLOT}).scalar())
            if legacy_shared:
                for name in names:
                    key = _slot_key(name)
                    if not conn.execute(text("SELECT pg_try_advisory_lock(:ns, :k)"),
                                        {"ns": _SLOT_NAMESPACE, "k": key}).scalar():
                        break
                    held.append(key)
                else:
                    acquired = True
            conn.commit()
        except Exception:
            _release_slots(conn, held, legacy_shared)
            raise
        if not acquired:
            _release_slots(conn, held, legacy_shared)
            legacy_shared = False
        try:
            yield acquired
        finally:
            if acquired:
                _release_slots(conn, held, legacy_shared)
