"""Interactive interview led by the agent (SA-79), for the candidate. The agent itself is app/services/ai_interview.py."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.db.session import get_db
from app.models.models import AiInterview, User
from app.services import ai_evaluation
from app.services import ai_interview as agent

router = APIRouter(prefix="/ai-interview", tags=["ai-interview"])


class AnswerIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    text: str = Field(min_length=2, max_length=3000)


def _err(e: agent.InterviewError) -> HTTPException:
    return HTTPException(e.status, e.message)


@router.get("/current")
def current(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Resume point of the candidate: eligibility, or the interview with the question to answer now."""
    return agent.get_progress(db, user)


@router.post("/start", status_code=201)
def start(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Start the interview (or return the one already started)."""
    try:
        return agent.view(db, agent.start_interview(db, user))
    except agent.InterviewError as e:
        raise _err(e) from e


@router.post("/{interview_id}/answer")
def answer(interview_id: int, body: AnswerIn, tasks: BackgroundTasks, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Record the answer; returns the next question, a follow-up, or the end of the interview.
    At the end, the evaluation (SA-80) starts in the background: the candidate does not wait and never sees it."""
    itw = db.get(AiInterview, interview_id)
    if itw is None or itw.user_id != user.id:
        raise HTTPException(404, "Entretien introuvable")
    try:
        itw = agent.save_answer(db, itw, user, body.text)
    except agent.InterviewError as e:
        raise _err(e) from e
    if itw.status == "completed":
        ai_evaluation.schedule_after_interview(db, itw, tasks)
    return agent.view(db, itw)
