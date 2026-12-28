"""Uvicorn access records must stay format-compatible while masking secrets."""
import logging

import pytest
from uvicorn.logging import AccessFormatter

from app import log_redact

FAKE_SECRET = "synthetic-test-value-042"
FAKE_KEY = "sk-proj-FAKEfakeFAKEfake0123456789"
ACCESS_TEMPLATE = '%s - "%s %s HTTP/%s" %d'
ACCESS_FORMAT = '%(client_addr)s - "%(request_line)s" %(status_code)s'


@pytest.mark.parametrize(
    "msg,args,expected,passes",
    [
        (ACCESS_TEMPLATE, ("127.0.0.1", "GET", "/health", "1.1", 200),
         ("GET /health HTTP/1.1", "200 OK"), 1),
        (ACCESS_TEMPLATE, ("127.0.0.1", "GET",
                           f"/health?token={FAKE_SECRET}&api_key={FAKE_KEY}", "1.1", 200),
         ("[redacted]", "200 OK"), 1),
        (ACCESS_TEMPLATE, (FAKE_SECRET, "GET", "/x", "1.1", 404),
         ("[redacted]", "404"), 1),
        (ACCESS_TEMPLATE, ("127.0.0.1", "GET", f"/x?token={FAKE_SECRET}", "2", 503),
         ("[redacted]", "503"), 2),
        ("unexpected %s", (FAKE_SECRET,), ("[unknown]",), 1),
        ("%s %s %s %s %s", ("client", "GET", "/x", "1.1", FAKE_SECRET),
         ("0",), 1),
    ],
)
def test_access_message_keeps_formatter_shape(monkeypatch, msg, args, expected, passes):
    monkeypatch.setattr(log_redact, "_secret_source", lambda: [FAKE_SECRET])
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                               msg, args, None)
    for _ in range(passes):
        assert log_redact.RedactingFilter().filter(record)
    # Exercise the real formatter, not just logging.Formatter.
    formatted = AccessFormatter(ACCESS_FORMAT, use_colors=False).format(record)
    assert all(fragment in formatted for fragment in expected)
    assert FAKE_SECRET not in formatted and FAKE_KEY not in formatted


def test_non_access_message_still_masks_args(monkeypatch):
    monkeypatch.setattr(log_redact, "_secret_source", lambda: [FAKE_SECRET])
    record = logging.LogRecord("app", logging.INFO, __file__, 1,
                               "example %s", (FAKE_SECRET,), None)
    assert log_redact.RedactingFilter().filter(record)
    formatted = logging.Formatter().format(record)
    assert FAKE_SECRET not in formatted
    assert "[redacted]" in formatted


def test_non_access_traceback_still_masks_secrets(monkeypatch):
    monkeypatch.setattr(log_redact, "_secret_source", lambda: [FAKE_SECRET])
    try:
        raise ValueError(FAKE_SECRET)
    except ValueError as error:
        record = logging.LogRecord("app", logging.ERROR, __file__, 1,
                                   "boom: %s", (FAKE_KEY,),
                                   (type(error), error, error.__traceback__))
    assert log_redact.RedactingFilter().filter(record)
    formatted = logging.Formatter().format(record)
    assert FAKE_SECRET not in formatted and FAKE_KEY not in formatted
    assert "[redacted]" in formatted
