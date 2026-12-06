"""Итоговые результаты завершённого соревнования."""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..deps import get_current_user, get_db
from ..models import Category, Competition, CompetitionStatus, Participant, User
from ..schemas import JudgeScoreOut, ParticipantOut, ResultRow
from ..scoring import averages, competition_criteria, score_groups, score_values
from ..services import comp_judge_users, require_member

router = APIRouter(prefix="/competitions/{competition_id}/results", tags=["Результаты"])


def final_results(db: Session, comp: Competition, breakdown: bool = False) -> list[ResultRow]:
    criteria = competition_criteria(comp)
    grouped = score_groups(db, comp.id)
    judges = {judge.id: judge for judge in comp_judge_users(db, comp.id)} if breakdown else {}
    rows = []
    for participant in db.scalars(
        select(Participant).where(Participant.competition_id == comp.id).order_by(Participant.id)
    ):
        scores = grouped.get(participant.id, [])
        criteria_scores, total = averages(criteria, scores)
        details = [] if breakdown else None
        for score in scores if breakdown else ():
            judge = judges.get(score.judge_id)
            if judge is not None:
                values = score_values(score)
                details.append(
                    JudgeScoreOut(
                        judge=judge.full_name,
                        email=judge.email,
                        values=values,
                        artistry=values.get("artistry"),
                        technique=values.get("technique"),
                        total=sum(values.values()),
                        comment=score.comment,
                    )
                )
        rows.append(
            ResultRow(
                participant=ParticipantOut.model_validate(participant),
                competition_score=total,
                artistry_score=criteria_scores.get("artistry"),
                technique_score=criteria_scores.get("technique"),
                criteria_scores=criteria_scores,
                judges=details,
            )
        )
    return rows


def sort_results(rows: list[ResultRow], key: str, order: str = "desc") -> list[ResultRow]:
    def value(row):
        return (
            row.competition_score if key == "competition_score" else row.criteria_scores.get(key)
        )

    present = [row for row in rows if value(row) is not None]
    missing = [row for row in rows if value(row) is None]
    return sorted(present, key=value, reverse=order == "desc") + missing


@router.get("", response_model=list[ResultRow], summary="Результаты после завершения")
def get_results(
    competition_id: int,
    sort_by: str = Query("competition_score"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    category: Category | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comp = require_member(db, competition_id, user)
    if comp.status != CompetitionStatus.finished.value:
        raise HTTPException(
            status_code=409, detail="Результаты доступны только после завершения соревнования"
        )
    key = {"artistry_score": "artistry", "technique_score": "technique"}.get(sort_by, sort_by)
    if key != "competition_score" and key not in {c["id"] for c in competition_criteria(comp)}:
        raise HTTPException(status_code=422, detail="Неизвестный критерий сортировки")
    rows = final_results(db, comp, breakdown=comp.admin_id == user.id)
    if category is not None:
        rows = [row for row in rows if row.participant.category == category.value]
    return sort_results(rows, key, order)
