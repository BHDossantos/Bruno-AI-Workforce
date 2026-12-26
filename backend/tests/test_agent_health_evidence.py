"""Offline agent health summarization: task status is not live execution evidence."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.routers.agents import HEALTH_SAMPLE_LIMIT, _summarize_tasks


def task(status, error=None, started_at=None, finished_at=None):
    return SimpleNamespace(status=status, error=error,
                           started_at=started_at, finished_at=finished_at)


def test_empty_sample_is_unknown():
    r = _summarize_tasks([])
    assert r["runs"] == 0 and r["success_rate"] is None
    assert r["last_recorded_status"] is None
    assert r["sample_limit"] == HEALTH_SAMPLE_LIMIT


def test_unfinished_latest_is_not_hidden_by_prior_success():
    r = _summarize_tasks([task("running"), task("success"), task("waiting"), task("error", "bad")])
    assert r["runs"] == 4 and r["unfinished"] == 2
    assert r["success_rate"] == 50 and r["last_status"] == "success"
    assert r["last_recorded_status"] == "running"
    assert "inspect" in r["suggestion"]


def test_successful_history_does_not_authorize_autonomy():
    r = _summarize_tasks([task("success") for _ in range(5)])
    assert r["success_rate"] == 100
    assert "safe to increase" not in r["suggestion"]
    assert "evidence" in r["suggestion"]


def test_unfinished_only_reports_no_completed_success_rate():
    r = _summarize_tasks([task("running"), task("queued")])
    assert r["unfinished"] == 2 and r["success_rate"] is None
    assert r["last_status"] is None and r["last_recorded_status"] == "running"


def test_only_completed_valid_durations_count_and_historical_error_remains():
    s = datetime(2026, 12, 24, tzinfo=timezone.utc)
    r = _summarize_tasks([task("success", started_at=s, finished_at=s+timedelta(seconds=10)),
                          task("running", started_at=s, finished_at=s+timedelta(seconds=999)),
                          task("error", "bad", s, s-timedelta(seconds=2))])
    assert r["avg_duration_sec"] == 10
    assert r["last_error"] == "bad" and r["last_recorded_status"] == "success"
