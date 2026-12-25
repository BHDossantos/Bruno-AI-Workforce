"""A greeting-only email ("Hi Joy,") must never be produced or sent."""
import pytest

from app import email_template, outreach, referrals
from app.sales_templates import EMAIL_TEMPLATES


def test_opening_thank_you_is_kept():
    body = "Hi Joy,\n\nThank you for requesting a quote.\n\nCan we talk?\n\nBest,\nBruno"
    assert email_template.clean_body(body) == (
        "Hi Joy,\n\nThank you for requesting a quote.\n\nCan we talk?")


def test_referral_text_survives_cleaning():
    cleaned = email_template.clean_body(referrals._fallback("Joy"))
    assert "do you know anyone" in cleaned and "take it from there." in cleaned
    assert "Bruno" not in cleaned


@pytest.mark.parametrize("tpl", EMAIL_TEMPLATES, ids=lambda t: t["id"])
def test_no_sales_template_is_blanked(tpl):
    assert not email_template.is_blank(email_template.clean_body(tpl["body"].replace("{first}", "Joy")))


@pytest.mark.parametrize("closing", ["Best,\nBruno", "Thank you!\nBruno", "Best regards,\n[Your Name]"])
def test_bare_closers_are_still_cut(closing):
    assert email_template.clean_body(f"Hi Joy,\n\nCan we talk?\n\n{closing}\n\nP.S. Bye") == (
        "Hi Joy,\n\nCan we talk?")
    assert email_template.is_blank(email_template.clean_body(f"Hi Joy,\n\n{closing}"))


@pytest.mark.parametrize("body", [None, "", "  \n", "Hi Joy,", "Hello there,\n"])
def test_blank_bodies_are_refused(body):
    assert email_template.is_blank(body)
    assert outreach._deliver_once("person@realmail.co", "s", body, "insurance")[0] is None


@pytest.mark.parametrize("body", ["Hi", "Hi there", "message", "Hi Joy, can we talk?"])
def test_real_text_is_not_blank(body):
    assert not email_template.is_blank(body)
