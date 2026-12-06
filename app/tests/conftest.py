"""Общие фикстуры и хелперы для API-тестов."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from judge_helper.main import create_app
from judge_helper.models import Competition

AUTO_MODULES = {
    "test_auth_api.py": ("AUTO-01", "Учётные записи и сеансы"),
    "test_competitions_api.py": ("AUTO-02", "Соревнования и состав судей"),
    "test_notifications.py": ("AUTO-03", "Приглашения и уведомления"),
    "test_participants_api.py": ("AUTO-04", "Участники"),
    "test_scores_api.py": ("AUTO-05", "Критерии, оценки и завершение"),
    "test_criteria_unit.py": ("AUTO-05", "Критерии, оценки и завершение"),
    "test_results_api.py": ("AUTO-06", "Результаты и выгрузка таблицы"),
    "test_reports.py": ("AUTO-07", "График, протокол и отправка"),
    "test_audit.py": ("AUTO-08", "Хранение, надёжность и инфраструктура"),
    "test_migrations.py": ("AUTO-08", "Хранение, надёжность и инфраструктура"),
    "test_limits.py": ("AUTO-08", "Хранение, надёжность и инфраструктура"),
    "test_web_ui.py": ("AUTO-09", "Веб-интерфейс и локализация"),
}


TEST_IT_GLOBAL_IDS = {
    "AUTO-01": 742,
    "AUTO-03": 743,
    "AUTO-05": 744,
    "AUTO-04": 745,
    "AUTO-02": 746,
    "AUTO-06": 747,
    "AUTO-09": 748,
    "AUTO-08": 749,
    "AUTO-07": 750,
}


REQUIREMENT_TESTS = {
    "test_criteria_count_preserves_every_mark_and_total": (
        "AUTO-05",
        "Критерии, оценки и завершение",
    ),
    "test_criterion_name_boundaries_are_checked_after_trim": (
        "AUTO-05",
        "Критерии, оценки и завершение",
    ),
    "test_criteria_duplicate_names_and_eleven_criteria_are_rejected": (
        "AUTO-05",
        "Критерии, оценки и завершение",
    ),
    "test_dynamic_score_rejects_values_outside_integer_zero_to_ten": (
        "AUTO-05",
        "Критерии, оценки и завершение",
    ),
    "test_criteria_and_graph_from_new_competition": ("AUTO-05", "Критерии, оценки и завершение"),
    "test_password_change_revokes_other_browser_sessions": ("AUTO-01", "Учётные записи и сеансы"),
    "test_confirmation_replacement_and_scheduled_removal": ("AUTO-01", "Учётные записи и сеансы"),
    "test_inviting_unregistered_address": ("AUTO-03", "Приглашения и уведомления"),
    "test_protocol_retries_without_duplicate_delivery": ("AUTO-07", "График, протокол и отправка"),
    "test_encrypted_backup_can_be_restored": ("AUTO-08", "Хранение, надёжность и инфраструктура"),
    "test_concurrent_score_changes_leave_one_whole_row": (
        "AUTO-05",
        "Критерии, оценки и завершение",
    ),
    "test_browser_subscription_queues_a_notification": ("AUTO-03", "Приглашения и уведомления"),
}


def _test_module(item):
    filename = item.path.name
    if filename == "test_requirements.py":
        return REQUIREMENT_TESTS.get(item.name.split("[")[0])
    module = AUTO_MODULES.get(filename)
    if filename == "test_auth_api.py" and item.name == "test_health":
        return "AUTO-08", "Хранение, надёжность и инфраструктура"
    if filename == "test_competitions_api.py" and "TestInvites" in item.nodeid:
        return "AUTO-03", "Приглашения и уведомления"
    if filename == "test_utils.py":
        if any(word in item.name for word in ("normalize", "fio", "category")):
            return "AUTO-04", "Участники"
        return "AUTO-06", "Результаты и выгрузка таблицы"
    if filename == "test_criteria_unit.py":
        return "AUTO-05", "Критерии, оценки и завершение"
    return module


def _test_kind(item, module):
    if item.path.name in {"test_utils.py", "test_criteria_unit.py"}:
        return "Юнит-тесты", "Функциональные"
    if item.path.name == "test_web_ui.py":
        return "Сквозные тесты", "Функциональные"
    if any(
        word in item.name.lower() for word in ("concurrent", "backup", "limit", "rate", "push")
    ):
        return "Интеграционные тесты", "Нефункциональные"
    return "Интеграционные тесты", "Функциональные"


@pytest.fixture(autouse=True)
def allure_metadata(request):
    """Записывает структуру теста в Allure во время выполнения теста."""
    module = _test_module(request.node)
    if module is None:
        return
    module_id, module_name = module
    kind, category = _test_kind(request.node, module)
    try:
        import allure
    except ImportError:
        return
    allure.dynamic.parent_suite("Помощник судьи")
    allure.dynamic.feature(f"{module_id} {module_name}")
    allure.dynamic.suite(kind)
    allure.dynamic.sub_suite(category)
    allure.dynamic.label("testType", "Автоматический")
    allure.dynamic.tag(module_id, kind, category)
    allure.dynamic.link(
        f"https://team-z0ku.testit.software/browse/{TEST_IT_GLOBAL_IDS[module_id]}",
        name=f"Test IT — {module_id}",
    )
    if "smoke" in request.node.keywords:
        allure.dynamic.tag("smoke")


def pytest_collection_modifyitems(items):
    """Добавляет стабильные признаки для Allure и локальной фильтрации pytest."""
    for item in items:
        module = _test_module(item)
        if module is None:
            continue
        module_id, module_name = module
        kind, category = _test_kind(item, module)
        item.user_properties.extend(
            [
                ("auto_module", module_id),
                ("test_level", kind),
                ("test_category", category),
            ]
        )
        item.add_marker(getattr(pytest.mark, module_id.lower().replace("-", "_")))
        item.add_marker(
            getattr(pytest.mark, "functional" if category == "Функциональные" else "nonfunctional")
        )
        item.add_marker(
            getattr(
                pytest.mark,
                "unit"
                if kind == "Юнит-тесты"
                else "integration"
                if kind == "Интеграционные тесты"
                else "e2e",
            )
        )
        if item.name in {
            "test_health",
            "test_index_served",
            "test_create_competition",
            "test_login_blocked_until_confirmed",
            "test_invite_and_accept",
            "test_add_participant",
            "test_save_ok",
            "test_default_sort_desc_by_competition_score",
            "test_pdf_generated",
            "test_delete_before_start",
        }:
            item.add_marker(pytest.mark.smoke)


@pytest.fixture(autouse=True)
def fast_password_hashing(monkeypatch):
    """Ускоренные параметры хеширования для тестовой базы."""
    from judge_helper import security

    monkeypatch.setattr(security, "ITERATIONS", 1_000)
    monkeypatch.setattr(security, "BCRYPT_ROUNDS", 4)


@pytest.fixture(autouse=True)
def demo_echo_tokens(monkeypatch):
    """Демо-режим включается ТОЛЬКО в тестах (в production по умолчанию выключен)."""
    from judge_helper import settings as settings_module

    monkeypatch.setattr(settings_module.settings, "ECHO_EMAIL_TOKENS", True)


@pytest.fixture()
def client() -> TestClient:
    """Клиент с изолированной in-memory базой (каждый тест — чистая БД)."""
    app = create_app(database_url="sqlite+pysqlite:///:memory:")
    with TestClient(app) as c:
        yield c


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def raw_register(
    client: TestClient, email: str, full_name: str, password: str = "Passw0rd!", adult: bool = True
) -> dict:
    """Регистрация без подтверждения email — для тестов самого флоу авторизации."""
    r = client.post(
        "/auth/register",
        json={"email": email, "full_name": full_name, "password": password, "adult": adult},
    )
    assert r.status_code == 201, r.text
    return r.json()


def register_user(
    client: TestClient, email: str, full_name: str, password: str = "Passw0rd!"
) -> dict:
    """Полный цикл: регистрация → подтверждение email (демо-режим) → вход.

    Возвращает {"token": access, "refresh_token": ..., "user": ...}."""
    reg = raw_register(client, email, full_name, password)
    assert reg["confirmation_token"], "ECHO_EMAIL_TOKENS должен быть включён в тестах"
    r = client.post("/auth/confirm-email", json={"token": reg["confirmation_token"]})
    assert r.status_code == 200, r.text
    r = client.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    body = r.json()
    return {
        "token": body["access_token"],
        "refresh_token": body["refresh_token"],
        "user": body["user"],
    }


def create_competition(
    client: TestClient,
    token: str,
    name: str = "Кубок города",
    place: str = "ДК Железнодорожников",
    dates: str = "20.12.2026",
) -> dict:
    r = client.post(
        "/competitions",
        json={"name": name, "place": place, "dates": dates},
        headers=auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def add_participant(
    client: TestClient,
    token: str,
    competition_id: int,
    last_name: str = "Кузнецов",
    first_name: str = "Алексей",
    patronymic: str = "Сергеевич",
    category: str = "Взрослые",
    comment: str = "",
) -> dict:
    r = client.post(
        f"/competitions/{competition_id}/participants",
        json={
            "last_name": last_name,
            "first_name": first_name,
            "patronymic": patronymic,
            "category": category,
            "comment": comment,
        },
        headers=auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def invite_judge(
    client: TestClient, admin_token: str, judge_email: str, competition_id: int
) -> int:
    r = client.post(
        f"/competitions/{competition_id}/invites",
        json={"email": judge_email},
        headers=auth(admin_token),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def accept_invite(client: TestClient, judge_token: str, competition_id: int, invite_id: int):
    r = client.post(
        f"/competitions/{competition_id}/invites/{invite_id}/accept",
        headers=auth(judge_token),
    )
    assert r.status_code == 200, r.text
    return r.json()


def add_judge(client: TestClient, admin_token: str, judge: dict, competition_id: int) -> None:
    """Полный цикл: приглашение администратором + принятие судьёй."""
    invite_id = invite_judge(client, admin_token, judge["user"]["email"], competition_id)
    accept_invite(client, judge["token"], competition_id, invite_id)


def start_competition(client: TestClient, token: str, competition_id: int) -> dict:
    r = client.post(f"/competitions/{competition_id}/start", headers=auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def save_score(
    client: TestClient,
    token: str,
    competition_id: int,
    participant_id: int,
    artistry: int,
    technique: int,
    comment: str = "",
):
    return client.put(
        f"/competitions/{competition_id}/scores/participants/{participant_id}",
        json={"artistry": artistry, "technique": technique, "comment": comment},
        headers=auth(token),
    )


def finish_competition(client: TestClient, token: str, competition_id: int):
    return client.post(f"/competitions/{competition_id}/finish", headers=auth(token))


@pytest.fixture()
def users(client) -> dict:
    """Три пользователя: администратор соревнования, второй судья, посторонний."""
    return {
        "admin": register_user(client, "admin@example.com", "Иванов Иван Иванович"),
        "judge": register_user(client, "judge@example.com", "Петров Пётр Петрович"),
        "outsider": register_user(client, "other@example.com", "Сидоров Сидор Сидорович"),
    }


@pytest.fixture()
def competition(client, users) -> dict:
    """Старое соревнование для проверки совместимости с двумя критериями."""
    headers = users["admin"]["token"]
    data = create_competition(client, headers)
    with client.app.state.session_factory() as db:
        db.get(Competition, data["id"]).criteria = None
        db.commit()
    return client.get(f"/competitions/{data['id']}", headers=auth(headers)).json()


@pytest.fixture()
def started_competition(client, users, competition) -> dict:
    """Начатое соревнование: 2 судьи (админ + приглашённый), 2 участника."""
    add_judge(client, users["admin"]["token"], users["judge"], competition["id"])
    p1 = add_participant(
        client,
        users["admin"]["token"],
        competition["id"],
        last_name="Кузнецов",
        first_name="Алексей",
        patronymic="Сергеевич",
        category="Взрослые",
    )
    p2 = add_participant(
        client,
        users["admin"]["token"],
        competition["id"],
        last_name="Морозова",
        first_name="Анна",
        patronymic="Игоревна",
        category="Юниоры",
    )
    start_competition(client, users["admin"]["token"], competition["id"])
    return {"comp": competition, "p1": p1, "p2": p2}


@pytest.fixture()
def finished_competition(client, users, started_competition) -> dict:
    """Завершённое соревнование: оба участника оценены обоими судьями."""
    comp = started_competition["comp"]
    for p in (started_competition["p1"], started_competition["p2"]):
        save_score(client, users["admin"]["token"], comp["id"], p["id"], 5, 5)
        save_score(client, users["judge"]["token"], comp["id"], p["id"], 7, 3)
    r = finish_competition(client, users["admin"]["token"], comp["id"])
    assert r.status_code == 200, r.text
    return started_competition
