"""Credentials must never reach the logs, and Setup must refuse a non-OpenAI key."""
import logging

import pytest

from app import log_redact, runtime_config
from app.ai import client as ai_client

FAKE_PASSWORD = "Hunter2-not-a-real-value-for-tests"
FAKE_KEY = "sk-proj-FAKEfakeFAKEfake0123456789"


class _ProviderError(Exception):
    def __init__(self, message, status_code=None, code=None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def test_describe_error_never_includes_message_body():
    exc = _ProviderError(f"Error code: 401 - Incorrect API key provided: {FAKE_PASSWORD}",
                         status_code=401, code="invalid_api_key")
    summary = log_redact.describe_error(exc)
    assert summary == "_ProviderError (HTTP 401, invalid_api_key)"
    assert FAKE_PASSWORD not in summary


def test_describe_error_ignores_untrusted_code_values():
    exc = _ProviderError("boom", code=f"weird code {FAKE_PASSWORD}")
    assert log_redact.describe_error(exc) == "_ProviderError"


@pytest.mark.parametrize("text", [
    f"Incorrect API key provided: {FAKE_PASSWORD}.",
    f"Authorization: Bearer {FAKE_PASSWORD}",
    f"request failed api_key={FAKE_PASSWORD}&x=1",
    f'{{"password": "{FAKE_PASSWORD}"}}',
])
def test_redact_patterns(text):
    assert FAKE_PASSWORD not in log_redact.redact(text)


def test_redact_openai_style_key_and_known_secret():
    text = f"key {FAKE_KEY} then {FAKE_PASSWORD}"
    out = log_redact.redact(text, secrets=[FAKE_PASSWORD, "short"])
    assert FAKE_KEY not in out and FAKE_PASSWORD not in out


def test_filter_masks_message_args_and_traceback(monkeypatch):
    monkeypatch.setattr(log_redact, "_secret_source", lambda: [FAKE_PASSWORD])
    try:
        raise _ProviderError(f"upstream said {FAKE_PASSWORD}")
    except _ProviderError as exc:
        record = logging.LogRecord("bruno.test", logging.WARNING, __file__, 1,
                                   "call failed: %s", (exc,), (type(exc), exc, exc.__traceback__))
    assert log_redact.RedactingFilter().filter(record) is True
    formatted = logging.Formatter().format(record)
    assert FAKE_PASSWORD not in formatted
    assert "[redacted]" in formatted


def test_installed_filter_covers_child_loggers(monkeypatch):
    import io
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    root = logging.getLogger()
    root.addHandler(handler)
    # install() replaces the global secret source; restore it after this test.
    monkeypatch.setattr(log_redact, "_secret_source", log_redact._secret_source)
    try:
        log_redact.install(lambda: [FAKE_PASSWORD])
        logging.getLogger("bruno.ai").warning("OpenAI failed: %s", FAKE_PASSWORD)
    finally:
        root.removeHandler(handler)
    assert FAKE_PASSWORD not in stream.getvalue()


@pytest.mark.parametrize("value", [FAKE_PASSWORD, "sk-", "sk-short", "sk-has space inside-123"])
def test_setup_rejects_values_that_are_not_openai_keys(value):
    problem = runtime_config.validate("openai_api_key", value)
    assert problem and "sk-" in problem
    assert value.strip() not in problem or value.strip() == "sk-"


def test_setup_accepts_openai_key_shape_and_other_fields():
    assert runtime_config.validate("openai_api_key", FAKE_KEY) is None
    assert runtime_config.validate("resend_api_key", FAKE_PASSWORD) is None
    assert ai_client.looks_like_openai_key(FAKE_KEY)
    assert not ai_client.looks_like_openai_key(FAKE_PASSWORD)
