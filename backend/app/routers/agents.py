"""Agent management: list agents, trigger runs, and per-agent performance health."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..agents import AGENTS
from ..database import get_db
from ..models import Agent, Task
from ..schemas import AgentOut
from ..security import require_role

router = APIRouter(prefix="/agents", tags=["agents"])


@router.get("", response_model=list[AgentOut])
def list_agents(db: Session = Depends(get_db), _=Depends(require_role("admin", "operator", "viewer"))):
    return db.query(Agent).order_by(Agent.schedule_cron).all()


class BlueprintIn(BaseModel):
    url: str


@router.post("/blueprint")
def create_blueprint(body: BlueprintIn, db: Session = Depends(get_db),
                     _=Depends(require_role("admin", "operator"))):
    """Create an AI sales agent from a business URL — scans the site and generates
    the offer, ICP, target industries, pain points, angles and message scripts."""
    from .. import agent_builder
    return agent_builder.build_from_url(db, body.url)


@router.get("/blueprints")
def list_blueprints(db: Session = Depends(get_db),
                    _=Depends(require_role("admin", "operator", "viewer"))):
    from .. import agent_builder
    return agent_builder.list_blueprints(db)


# Task records are sampled from the newest entries; they do not establish that
# an agent is currently executing or that its outputs are verified.
HEALTH_SAMPLE_LIMIT = 200


def _suggest(runs: int, success_rate: int | None, last_error: str | None,
             unfinished: int = 0) -> str:
    """Describe recorded outcomes, not authorization to increase autonomy."""
    if runs == 0:
        return "No run records yet."
    if unfinished:
        return "Unfinished or unknown run records — inspect their status before starting another run."
    if success_rate is None:
        return "No completed run records in this sample."
    if success_rate < 60:
        return f"High recorded failure rate — investigate: {(last_error or 'No error detail recorded')[:120]}"
    if last_error:
        return f"Recorded error — review: {last_error[:120]}"
    return "Review completed-run evidence and outputs before increasing cadence or autonomy."


def _summarize_tasks(tasks: list[Task]) -> dict:
    """Summarize newest-first task rows; no external actions or live claims."""
    done = [t for t in tasks if t.status in ("success", "error")]
    successes = sum(t.status == "success" for t in done)
    errors = sum(t.status == "error" for t in done)
    unfinished = len(tasks) - len(done)
    success_rate = round(100 * successes / len(done)) if done else None
    durs = [(t.finished_at - t.started_at).total_seconds()
            for t in done if t.finished_at and t.started_at and t.finished_at >= t.started_at]
    last_error = next((t.error for t in done if t.status == "error" and t.error), None)
    return {
        "runs": len(tasks), "successes": successes, "errors": errors,
        "unfinished": unfinished, "sample_limit": HEALTH_SAMPLE_LIMIT,
        "success_rate": success_rate,
        "avg_duration_sec": round(sum(durs) / len(durs), 1) if durs else None,
        "last_status": done[0].status if done else None,
        "last_recorded_status": tasks[0].status if tasks else None,
        "last_error": last_error,
        "suggestion": _suggest(len(tasks), success_rate, last_error, unfinished),
    }


@router.get("/health")
def agents_health(db: Session = Depends(get_db),
                  _=Depends(require_role("admin", "operator", "viewer"))):
    """Each agent's self-report: run count, success/failure rate, avg duration, last
    error — so the workforce (and you) can see what's working and tune it."""
    out = []
    for a in db.query(Agent).all():
        tasks = (db.query(Task).filter(Task.agent_id == a.id)
                 .order_by(Task.created_at.desc()).limit(HEALTH_SAMPLE_LIMIT).all())
        out.append({
            "key": a.key, "name": a.name,
            "last_run_at": a.last_run_at.isoformat() if a.last_run_at else None,
            **_summarize_tasks(tasks),
        })
    out.sort(key=lambda x: (x["success_rate"] is None, x["success_rate"] or 0))
    return out


@router.post("/{key}/run")
def run_agent(key: str, db: Session = Depends(get_db), _=Depends(require_role("admin", "operator"))):
    """Run a single agent immediately (manual trigger)."""
    cls = AGENTS.get(key)
    if not cls:
        raise HTTPException(status_code=404, detail=f"Unknown agent '{key}'")
    result = cls(db).run()
    return {"agent": key, "result": result}


@router.post("/run-all")
def run_all(db: Session = Depends(get_db), _=Depends(require_role("admin"))):
    """Run the full daily cycle through the CEO → Commander → Agent hierarchy."""
    from .. import commanders
    return commanders.run_ceo(db)
