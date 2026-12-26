"""Playwright flow for the isolated Workforce QA runner, never a production account."""
import os
import re
from urllib.parse import urlparse

import httpx
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import func, select

DB = "postgresql+psycopg://bruno:bruno@127.0.0.1:5432/bruno_workforce_e2e"
API = "http://127.0.0.1:8000"
WEB = "http://127.0.0.1:3000"
EMAIL = "workforce-qa@example.com"
PASSWORD = "qa-local-only-password"


def main():
    if (os.environ.get("DATABASE_URL") != DB or os.environ.get("ENABLE_SCHEDULER") != "false"
            or os.environ.get("ENVIRONMENT") != "test" or os.environ.get("ADMIN_EMAIL") != EMAIL):
        raise SystemExit("Refusing to run outside the isolated synthetic QA environment")

    from app import control
    from app.database import SessionLocal
    from app.models import ActionLog, Message

    with SessionLocal() as db:
        control.set_mode(db, "semi")
        control.set_outreach_autopilot(db, True)
        control.set_paused(db, False)
        db.add(Message(channel="email", direction="outbound", status="Drafted",
                       to_email="demo@example.invalid", subject="Synthetic QA draft, never send"))
        db.add(ActionLog(actor="QA fixture", action="Synthetic review recorded"))
        db.commit()
        message_count = db.scalar(select(func.count()).select_from(Message))
        assert not db.scalar(select(func.count()).select_from(Message).where(Message.sent_at.is_not(None)))

    with httpx.Client(timeout=10) as client:
        assert client.get(API + "/health").json()["status"] == "ok"
        assert client.get(API + "/health/db").json()["db"] == "ok"
        assert client.get(API + "/workforce/map").status_code == 401
    print("backend: health, PostgreSQL and anonymous rejection passed")

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        context = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
        forbidden_mutations = []

        def intercept(route):
            request = route.request
            url = urlparse(request.url)
            if request.method not in {"GET", "HEAD", "OPTIONS"} and not (
                request.method == "POST" and request.url == API + "/auth/token"
            ):
                forbidden_mutations.append(request.method)
                return route.abort()
            if url.scheme == "http" and url.netloc in {"127.0.0.1:3000", "127.0.0.1:8000"}:
                return route.continue_()
            return route.abort()

        context.route("**/*", intercept)
        page = context.new_page()
        page.goto(WEB + "/workforce")
        page.wait_for_url(WEB + "/login")
        page.get_by_label("Email").fill(EMAIL)
        page.get_by_label("Password").fill(PASSWORD)
        with page.expect_response(lambda r: r.url == API + "/auth/token") as login:
            page.get_by_role("button", name="Sign in", exact=True).click()
        assert login.value.status == 200
        page.wait_for_url(WEB + "/")
        with page.expect_response(lambda r: r.url == API + "/workforce/map") as state:
            page.goto(WEB + "/workforce")
        assert state.value.status == 200
        data = state.value.json()
        assert data["waits_for_you"]["mode"] == "semi"
        assert data["waits_for_you"]["autopilot"] is True
        assert data["waits_for_you"]["pending_drafts"] == 1
        assert data["today"]["email"] == 0
        expect(page.get_by_role("heading", name="Workforce", exact=True)).to_be_visible()
        expect(page.get_by_text("Control mode: Semi-automatic.", exact=True)).to_be_visible()
        expect(page.get_by_text("outreach autopilot on", exact=True)).to_be_visible()
        expect(page.get_by_text("1 drafts pending", exact=True)).to_be_visible()
        expect(page.get_by_text("Synthetic review recorded", exact=True)).to_be_visible()
        expect(page.get_by_text(re.compile(r"[1-6] departments enabled"))).to_be_visible()
        expect(page.get_by_text("Full autopilot", exact=False)).to_have_count(0)
        print("frontend + backend: mobile-width login, status, draft count and recent activity passed")

        with SessionLocal() as db:
            control.set_paused(db, True)  # only this disposable QA database
        page.reload()
        expect(page.get_by_text("Emergency Stop is on.", exact=True)).to_be_visible()
        expect(page.get_by_text("0 departments enabled", exact=True)).to_be_visible()
        expect(page.get_by_text("1 drafts pending", exact=True)).to_be_visible()
        assert not forbidden_mutations
        browser.close()

    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Message)) == message_count
        assert not db.scalar(select(func.count()).select_from(Message).where(Message.sent_at.is_not(None)))
    print("paused state passed; no browser action except fake login and no new or sent messages")


if __name__ == "__main__":
    main()
