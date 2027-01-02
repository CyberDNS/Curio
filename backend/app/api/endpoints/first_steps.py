"""A new reader's first steps on the front page."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.first_steps import FirstSteps
from app.services import first_steps
from app.services.first_fetch import first_fetches

router = APIRouter()


def _answer(db: Session, user: User, background_tasks: BackgroundTasks) -> FirstSteps:
    progress = first_steps.progress(db, user)
    if progress.requeued:
        background_tasks.add_task(first_fetches.run)
    return FirstSteps(
        step=progress.step,
        sources=progress.sources,
        articles=progress.articles,
        rated=progress.rated,
        problem=progress.problem,
        ai_error_kind=progress.ai_error_kind,
        resets_at=progress.resets_at,
    )


@router.get("", response_model=FirstSteps)
def get_first_steps(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Whether the front page shows the setup, and how far the first newspaper is."""
    return _answer(db, current_user, background_tasks)


@router.post("/start", response_model=FirstSteps)
def start_first_newspaper(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Fetch the reader's sources, rate them by their interests, make the newspaper."""
    if first_steps.get_state(db, current_user.id) in (
        first_steps.MAKING,
        first_steps.DONE,
    ):
        raise HTTPException(status_code=409, detail="Already made or being made")
    if first_steps.progress(db, current_user).sources == 0:
        raise HTTPException(status_code=400, detail="Add a source first")
    if first_steps.start(db, current_user):
        background_tasks.add_task(first_fetches.run)
    return _answer(db, current_user, background_tasks)


@router.post("/skip", response_model=FirstSteps)
def skip_first_steps(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The reader sets Curio up in Settings; the setup does not come back."""
    if first_steps.get_state(db, current_user.id) != first_steps.DONE:
        first_steps.set_state(db, current_user.id, first_steps.SKIPPED)
    return _answer(db, current_user, background_tasks)


@router.post("/reopen", response_model=FirstSteps)
def reopen_first_steps(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Back to the sources, when the first newspaper could not be made."""
    first_steps.reopen(db, current_user.id)
    return _answer(db, current_user, background_tasks)
