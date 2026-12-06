"""Сохранение и просмотр собственных оценок судьи."""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import lock_for_write
from ..deps import get_current_user, get_db
from ..models import Category, CompetitionStatus, Participant, Score, User
from ..schemas import MyScoreOut, ParticipantOut, ScoreIn, ScoreOut
from ..scoring import competition_criteria, score_values, validate_values
from ..services import audit, require_member, require_status

router = APIRouter(prefix="/competitions/{competition_id}/scores", tags=["Оценки"])


def _score_fields(score: Score) -> dict:
    values = score_values(score)
    return {
        "values": values,
        "artistry": values.get("artistry"),
        "technique": values.get("technique"),
        "total": sum(values.values()),
        "comment": score.comment,
    }


@router.put(
    "/participants/{participant_id}",
    response_model=ScoreOut,
    summary="Выставить или изменить оценку до завершения соревнования",
)
def save_score(
    competition_id: int,
    participant_id: int,
    data: ScoreIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    comp = require_member(db, competition_id, user)
    require_status(comp, CompetitionStatus.started)
    participant = db.get(Participant, participant_id)
    if participant is None or participant.competition_id != competition_id:
        raise HTTPException(status_code=404, detail="Участник не найден")
    values = validate_values(comp, data)
    comment = data.comment.strip()
    score = db.scalar(
        select(Score).where(
            Score.competition_id == competition_id,
            Score.judge_id == user.id,
            Score.participant_id == participant_id,
        )
    )
    previous = _score_fields(score) if score is not None else None
    if previous is not None and previous["values"] == values and previous["comment"] == comment:
        return ScoreOut(participant_id=participant_id, **previous)
    if score is None:
        score = Score(
            competition_id=competition_id, judge_id=user.id, participant_id=participant_id
        )
        db.add(score)
    score.criterion_values = values
    score.artistry = values.get("artistry", 0)
    score.technique = values.get("technique", 0)
    score.comment = comment
    fields = _score_fields(score)
    audit(
        db,
        request,
        user,
        "judge",
        "update" if previous else "create",
        "score",
        f"{competition_id}/{user.id}/{participant_id}",
        old_value=previous,
        new_value=fields,
    )
    db.commit()
    return ScoreOut(participant_id=participant_id, **fields)


@router.get("/my", response_model=list[MyScoreOut], summary="Свои оценки")
def my_scores(
    competition_id: int,
    sort_by: str = Query("total"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    category: Category | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comp = require_member(db, competition_id, user)
    if sort_by != "total" and sort_by not in {c["id"] for c in competition_criteria(comp)}:
        raise HTTPException(status_code=422, detail="Неизвестный критерий сортировки")
    rows = db.execute(
        select(Score, Participant)
        .join(Participant, Participant.id == Score.participant_id)
        .where(Score.competition_id == competition_id, Score.judge_id == user.id)
        .order_by(Participant.id)
    )
    items = [
        MyScoreOut(participant=ParticipantOut.model_validate(p), **_score_fields(score))
        for score, p in rows
        if category is None or p.category == category.value
    ]
    items.sort(
        key=lambda item: item.total if sort_by == "total" else item.values[sort_by],
        reverse=order == "desc",
    )
    return items
