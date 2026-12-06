"""Критерии и расчёт результатов по исходным баллам."""

from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Competition, Score
from .schemas import ScoreIn
from .utils import mean, round2

LEGACY_CRITERIA = [
    {"id": "artistry", "name": "Артистизм"},
    {"id": "technique", "name": "Техника"},
]


def competition_criteria(competition: Competition) -> list[dict]:
    return LEGACY_CRITERIA if competition.criteria is None else competition.criteria


def score_values(score: Score) -> dict[str, int]:
    if score.criterion_values is None:
        return {"artistry": score.artistry, "technique": score.technique}
    return score.criterion_values


def validate_values(competition: Competition, data: ScoreIn) -> dict[str, int]:
    expected = [item["id"] for item in competition_criteria(competition)]
    if data.values is None:
        if expected == ["artistry", "technique"] and None not in (data.artistry, data.technique):
            return {"artistry": data.artistry, "technique": data.technique}
    elif data.artistry is None and data.technique is None:
        values = {item.criterion_id: item.value for item in data.values}
        if len(values) == len(data.values) and values.keys() == set(expected):
            return {key: values[key] for key in expected}
    raise HTTPException(status_code=422, detail="Нужен один балл по каждому критерию")


def score_groups(db: Session, competition_id: int) -> dict[int, list[Score]]:
    groups = defaultdict(list)
    for score in db.scalars(
        select(Score).where(Score.competition_id == competition_id).order_by(Score.id)
    ):
        groups[score.participant_id].append(score)
    return groups


def averages(criteria: list[dict], scores: list[Score]) -> tuple[dict, float | None]:
    marks = [score_values(score) for score in scores]
    values = {
        criterion["id"]: round2(mean([mark[criterion["id"]] for mark in marks]))
        for criterion in criteria
    }
    return values, round2(mean([sum(mark.values()) for mark in marks]))
