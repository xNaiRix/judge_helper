"""Юнит-проверки правил имён критериев и расчёта оценок."""

import pytest
from pydantic import ValidationError

from judge_helper.models import Competition, Score
from judge_helper.schemas import CriteriaUpdateIn, CriterionIn
from judge_helper.scoring import averages, competition_criteria


def test_criterion_name_is_trimmed_before_validation():
    assert CriterionIn(name="  Техника  ").name == "Техника"


@pytest.mark.parametrize("name", ["", "   ", "А" * 51])
def test_criterion_name_rejects_empty_and_too_long_values(name):
    with pytest.raises(ValidationError):
        CriterionIn(name=name)


def test_criteria_update_allows_at_most_ten_criteria():
    with pytest.raises(ValidationError):
        CriteriaUpdateIn(criteria=[{"name": f"Критерий {index}"} for index in range(11)])


@pytest.mark.parametrize("count", [1, 2, 3, 10])
def test_average_supports_each_allowed_criteria_count(count):
    criteria = [{"id": str(index), "name": f"Критерий {index}"} for index in range(count)]
    competition = Competition(criteria=criteria)
    scores = [
        Score(criterion_values={item["id"]: 0 for item in criteria}),
        Score(criterion_values={item["id"]: 10 for item in criteria}),
    ]
    values, total = averages(competition_criteria(competition), scores)
    assert values == {item["id"]: 5.0 for item in criteria}
    assert total == count * 5
