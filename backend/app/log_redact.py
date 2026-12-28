"""Keep credentials out of the logs.

Provider SDKs put the request's credential into their error text (OpenAI's 401
says "Incorrect API key provided: <value>"), and a lot of code here logs
``exc`` or a provider's response body on failure. Two layers stop that text from
reaching the platform logs:

* ``describe_error(exc)`` — what call sites should log for a provider failure:
  the exception type plus HTTP status / error code, never the message body.
* ``RedactingFilter`` — installed on the log handlers at startup, so EVERY log
  line (including tracebacks) has key-like strings and the values of the app's
  configured secrets replaced with ``[redacted]`` before it is written.

Stdlib only, so it can be imported anywhere (including at logging setup) without
pulling in the app's settings at import time.
"""
from __future__ import annotations

import logging
import re
from typing import Callable, Iterable

REDACTED = "[redacted]"

# Configured secret values shorter than this are not matched literally (too likely
# to collide with ordinary words/numbers in log text).
_MIN_SECRET_LEN = 8

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # OpenAI/Anthropic-style keys: sk-..., sk-proj-..., sk-ant-...
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}"), "sk-" + REDACTED),
    # Whatever follows OpenAI's "Incorrect API key provided:" (may not be sk-…).
    (re.compile(r"(?i)(incorrect api key provided:\s*)[^\s,.'\"}]+"), r"\1" + REDACTED),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/\-]{8,}=*"), r"\1" + REDACTED),
    # key=value / "key": "value" pairs whose name says it's a credential.
    (re.compile(
        r"(?i)((?:api[_-]?key|access[_-]?token|auth[_-]?token|token|secret|password|passwd)"
        r"[\"']?\s*[:=]\s*[\"']?)[^\s\"'&,;}]{6,}"),
     r"\1" + REDACTED),
]

_secret_source: Callable[[], Iterable[str]] | None = None


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    """Return ``text`` with key-like substrings and the given secret values masked."""
    if not text:
        return text
    for value in sorted({s for s in secrets if s and len(s) >= _MIN_SECRET_LEN},
                        key=len, reverse=True):
        if value in text:
            text = text.replace(value, REDACTED)
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


_CODE_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")


def describe_error(exc: BaseException) -> str:
    """A log-safe summary of a provider error: type, HTTP status and error code.

    Deliberately ignores ``str(exc)`` — providers echo the submitted credential in
    the message body (e.g. OpenAI's 401)."""
    parts = [type(exc).__name__]
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int):
        parts.append(f"HTTP {status}")
    code = getattr(exc, "code", None)
    if isinstance(code, str) and _CODE_RE.match(code):
        parts.append(code)
    name, details = parts[0], parts[1:]
    return f"{name} ({', '.join(details)})" if details else name


def _current_secrets() -> list[str]:
    if _secret_source is None:
        return []
    try:
        return [str(s).strip() for s in _secret_source() if s]
    except Exception:  # never let redaction break logging
        return []


class RedactingFilter(logging.Filter):
    """Rewrites each record's message (and traceback text) with secrets masked."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            secrets = _current_secrets()
            if record.name == "uvicorn.access":
                # Uvicorn's AccessFormatter unpacks five positional arguments
                # and renders its own request/status fields. Flattening the
                # message clears those arguments and breaks access logging.
                args = record.args
                if isinstance(args, tuple) and len(args) == 5:
                    client, method, path, version, status = args
                    fields = tuple(redact(str(value), secrets)
                                   for value in (client, method, path, version))
                    # Status is numeric; do not echo malformed input or tokens.
                    status_text = str(status)
                    safe_status = int(status_text) if status_text.isascii() and status_text.isdecimal() and len(status_text) == 3 else 0
                else:
                    # Access records with an unexpected shape cannot be safely
                    # unpacked. Retain the formatter contract without raw text.
                    fields = ("[unknown]", "[unknown]", "[unknown]", "[unknown]")
                    safe_status = 0
                record.msg = '%s - "%s %s HTTP/%s" %d'
                record.args = (*fields, safe_status)
            else:
                message = record.getMessage()
                clean = redact(message, secrets)
                if clean != message or record.args:
                    record.msg, record.args = clean, None
            if record.exc_info and not record.exc_text:
                record.exc_text = logging.Formatter().formatException(record.exc_info)
            if record.exc_text:
                record.exc_text = redact(record.exc_text, secrets)
            if record.stack_info:
                record.stack_info = redact(record.stack_info, secrets)
        except Exception:  # pragma: no cover - logging must never raise
            pass
        return True


_FILTER = RedactingFilter()
_LOGGERS = ("", "uvicorn", "uvicorn.error", "uvicorn.access", "apscheduler")


def install(secret_source: Callable[[], Iterable[str]] | None = None) -> None:
    """Attach the redacting filter to the handlers of the root and server loggers.

    Handler-level filters see every record that reaches the handler, including
    records propagated from child loggers (``bruno.*``). Safe to call repeatedly."""
    global _secret_source
    if secret_source is not None:
        _secret_source = secret_source
    for name in _LOGGERS:
        for handler in logging.getLogger(name).handlers:
            if _FILTER not in handler.filters:
                handler.addFilter(_FILTER)
