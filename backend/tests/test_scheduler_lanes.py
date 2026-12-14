"""Offline checks: every scheduled job declares its sending lanes, and Overpass
lead sourcing backs off, respects its daily cap and stops at the job time limit."""
import pytest

from app import scheduler
from app.integrations import osm_leads


def test_every_scheduled_job_declares_its_lanes():
    jobs = set(scheduler._JOBS) | {"inbound_sync", "lead_inbox"}
    missing = jobs - set(scheduler._JOB_LANES)
    assert not missing, f"add these jobs to scheduler._JOB_LANES: {sorted(missing)}"
    for lanes in scheduler._JOB_LANES.values():
        assert set(lanes) <= set(scheduler._ALL_LANES)


def test_senders_on_the_same_channel_share_a_lane():
    lanes = scheduler._lanes_for
    assert "email" in lanes("leads") and "email" in lanes("flush_drafts")
    assert "sms" in lanes("flush_drafts") and "sms" in lanes("auto_dial")
    assert "call" in lanes("auto_dial") and "call" in lanes("everquote_cadence")
    assert "email" in lanes("agent:insurance")
    assert lanes("uptime_checks") == () and lanes("lifecycle") == ()
    assert lanes("some_future_job") == scheduler._ALL_LANES


class _Down:
    def __init__(self):
        self.calls = 0

    def __call__(self, *a, **k):
        self.calls += 1
        raise TimeoutError("read operation timed out")


@pytest.fixture
def overpass_down(monkeypatch):
    osm_leads._reset_state()
    down = _Down()
    monkeypatch.setattr(osm_leads.httpx, "post", down)
    yield down
    osm_leads._reset_state()


def test_overpass_backs_off_after_repeated_failures(overpass_down):
    mirrors = len(osm_leads.OVERPASS_MIRRORS)
    assert osm_leads._post_overpass("q") == []
    assert osm_leads._post_overpass("q") == []
    assert overpass_down.calls == 2 * mirrors
    # Backing off now: no network at all.
    assert osm_leads._post_overpass("q") == []
    assert overpass_down.calls == 2 * mirrors


def test_overpass_daily_cap(overpass_down, monkeypatch):
    monkeypatch.setattr(osm_leads.settings, "osm_daily_request_cap", 3)
    osm_leads._post_overpass("q")
    assert overpass_down.calls == 3
    osm_leads._reset_state()
    monkeypatch.setattr(osm_leads.settings, "osm_daily_request_cap", 1)
    osm_leads._post_overpass("q")
    osm_leads._post_overpass("q")
    assert overpass_down.calls == 4


def test_overpass_stops_at_the_job_time_limit(overpass_down, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(osm_leads.time, "monotonic", lambda: clock[0])
    with osm_leads.time_budget(60):
        clock[0] += 61
        assert osm_leads._post_overpass("q") == []
    assert overpass_down.calls == 0
