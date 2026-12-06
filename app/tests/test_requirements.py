"""Проверки новых сценариев приёмки."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from judge_helper import mail, push
from judge_helper.backup import create_backup, restore_backup
from judge_helper.main import create_app
from judge_helper.models import AuthToken, EmailOutbox, Score, User, utcnow
from judge_helper.services import notify_user, sweep_expired
from tests.conftest import add_participant, auth, create_competition, raw_register, register_user


@pytest.mark.parametrize("criterion_count", [1, 2, 3, 10])
def test_criteria_count_preserves_every_mark_and_total(client, users, criterion_count):
    """AUTO-05: один и тот же сценарий работает для всех допустимых размеров набора."""
    token = users["admin"]["token"]
    comp = create_competition(client, token)
    path = f"/competitions/{comp['id']}"
    criteria = [{"name": f"Показатель {number}"} for number in range(criterion_count)]
    response = client.put(path + "/criteria", json={"criteria": criteria}, headers=auth(token))
    assert response.status_code == 200
    saved_criteria = response.json()
    participant = add_participant(client, token, comp["id"])
    assert client.post(path + "/start", headers=auth(token)).status_code == 200

    values = [{"criterion_id": item["id"], "value": 10} for item in saved_criteria]
    score = client.put(
        path + f"/scores/participants/{participant['id']}",
        json={"values": values, "comment": "Контрольная оценка"},
        headers=auth(token),
    )
    assert score.status_code == 200
    assert score.json()["total"] == criterion_count * 10
    with client.app.state.session_factory() as db:
        stored = db.scalar(select(Score).where(Score.participant_id == participant["id"]))
        assert stored is not None
        assert stored.criterion_values == {item["id"]: 10 for item in saved_criteria}


@pytest.mark.parametrize(
    ("name", "status"),
    [("А", 200), ("А" * 50, 200), ("А" * 51, 422), ("   ", 422)],
)
def test_criterion_name_boundaries_are_checked_after_trim(client, users, name, status):
    token = users["admin"]["token"]
    comp = create_competition(client, token)
    response = client.put(
        f"/competitions/{comp['id']}/criteria",
        json={"criteria": [{"name": name}]},
        headers=auth(token),
    )
    assert response.status_code == status


def test_criteria_duplicate_names_and_eleven_criteria_are_rejected(client, users):
    token = users["admin"]["token"]
    comp = create_competition(client, token)
    path = f"/competitions/{comp['id']}/criteria"
    duplicate = client.put(
        path,
        json={"criteria": [{"name": "Техника"}, {"name": " техника "}]},
        headers=auth(token),
    )
    assert duplicate.status_code == 422
    too_many = client.put(
        path,
        json={"criteria": [{"name": f"Критерий {number}"} for number in range(11)]},
        headers=auth(token),
    )
    assert too_many.status_code == 422


@pytest.mark.parametrize("value", [-1, 11, 1.5, "текст", None])
def test_dynamic_score_rejects_values_outside_integer_zero_to_ten(client, users, value):
    token = users["admin"]["token"]
    comp = create_competition(client, token)
    participant = add_participant(client, token, comp["id"])
    path = f"/competitions/{comp['id']}"
    assert client.post(path + "/start", headers=auth(token)).status_code == 200
    score = client.put(
        path + f"/scores/participants/{participant['id']}",
        json={"values": [{"criterion_id": "score", "value": value}]},
        headers=auth(token),
    )
    assert score.status_code == 422


def test_criteria_and_graph_from_new_competition(client, users):
    headers = auth(users["admin"]["token"])
    comp = create_competition(client, users["admin"]["token"])
    assert comp["criteria"] == [{"id": "score", "name": "Балл"}]
    assert comp["date_periods"][0]["start"] == "2026-12-20"
    path = f"/competitions/{comp['id']}"
    assert client.post(path + "/start", headers=headers).status_code == 409
    participant = add_participant(client, users["admin"]["token"], comp["id"])
    assert (
        client.put(path + "/criteria", json={"criteria": []}, headers=headers).status_code == 200
    )
    assert client.post(path + "/start", headers=headers).status_code == 409
    duplicate = [{"name": " Техника "}, {"name": "техника"}]
    assert (
        client.put(path + "/criteria", json={"criteria": duplicate}, headers=headers).status_code
        == 422
    )
    criteria = [{"name": " Форма "}, {"name": "Техника"}]
    updated = client.put(path + "/criteria", json={"criteria": criteria}, headers=headers)
    assert updated.status_code == 200
    first, second = updated.json()
    assert first["name"] == "Форма"
    repeat_headers = {**headers, "Idempotency-Key": "start"}
    one = client.post(path + "/start", headers=repeat_headers)
    two = client.post(path + "/start", headers=repeat_headers)
    assert one.status_code == two.status_code == 200
    assert one.json() == two.json()
    assert (
        client.put(path + "/criteria", json={"criteria": []}, headers=headers).status_code == 403
    )
    score = path + f"/scores/participants/{participant['id']}"
    for values in (
        [{"criterion_id": first["id"], "value": 0}],
        [{"criterion_id": first["id"], "value": 10.0}, {"criterion_id": second["id"], "value": 1}],
        [{"criterion_id": first["id"], "value": 0}, {"criterion_id": first["id"], "value": 11}],
    ):
        assert client.put(score, json={"values": values}, headers=headers).status_code == 422
    values = [
        {"criterion_id": first["id"], "value": 0},
        {"criterion_id": second["id"], "value": 10},
    ]
    assert client.put(score, json={"values": values}, headers=headers).json()["total"] == 10
    assert client.post(path + "/finish", headers=headers).status_code == 200
    result = client.get(path + "/results", headers=headers).json()[0]
    assert result["criteria_scores"] == {first["id"]: 0.0, second["id"]: 10.0}
    assert result["competition_score"] == 10

    for query, count in (
        ("?mode=categories&criterion_id=" + first["id"], 8),
        ("?mode=criteria&category=Взрослые", 3),
    ):
        graph = client.get(path + "/reports/chart" + query, headers=headers).json()
        assert graph["total_max"] == 20
        assert len(graph["points"]) == count
        assert {point["panel"] for point in graph["points"]} == {"criteria", "total"}
        assert (
            client.get(path + "/reports/chart.png" + query, headers=headers).content[:4]
            == b"\x89PNG"
        )
    assert (
        "Форма;Техника;Соревновательный балл"
        in client.get(path + "/results.csv", headers=headers).text
    )


def test_password_change_revokes_other_browser_sessions(client, users):
    old = users["admin"]
    headers = auth(old["token"])
    result = client.post(
        "/auth/change-password",
        headers=headers,
        json={
            "current_password": "Passw0rd!",
            "new_password": "Updated-password",
        },
    )
    assert result.status_code == 200
    assert client.get("/auth/me", headers=auth(result.json()["access_token"])).status_code == 200
    attempted = client.post(
        "/competitions",
        headers=headers,
        json={
            "name": "Закрытый сеанс",
            "place": "Зал",
            "date_periods": [{"start": "2026-01-01"}],
        },
    )
    assert attempted.status_code == 401
    assert (
        client.post("/auth/refresh", json={"refresh_token": old["refresh_token"]}).status_code
        == 401
    )


def test_confirmation_replacement_and_scheduled_removal(client):
    email = "pending@example.com"
    data = {"email": email, "password": "Passw0rd!"}
    first = raw_register(client, email, "Судья")
    with client.app.state.session_factory() as db:
        db.scalar(
            select(AuthToken).where(AuthToken.token == first["confirmation_token"])
        ).expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    second = client.post("/auth/resend-confirmation", json=data)
    assert second.status_code == 200
    assert client.post("/auth/resend-confirmation", json=data).status_code == 409
    with client.app.state.session_factory() as db:
        db.scalar(select(User).where(User.email == email)).created_at = utcnow() - timedelta(
            days=3
        )
        db.commit()
        sweep_expired(db)
        assert db.scalar(select(User).where(User.email == email)) is None
    assert raw_register(client, email, "Судья")["confirmation_token"]


def test_inviting_unregistered_address(client, users):
    headers = auth(users["admin"]["token"])
    competition = create_competition(client, users["admin"]["token"])
    path = f"/competitions/{competition['id']}/invites"
    address = "new-judge@example.com"
    created = client.post(path, headers=headers, json={"email": address})
    assert created.status_code == 201
    with client.app.state.session_factory() as db:
        body = db.scalar(select(EmailOutbox).where(EmailOutbox.to_email == address)).body
    lines = [line.split(": ", 1)[1] for line in body.splitlines()[1:]]
    entry, refusal = [next(iter(parse_qs(urlsplit(line).fragment).values()))[0] for line in lines]
    check = client.post("/competitions/invitation-links/check", json={"token": entry})
    assert check.json() == {"email": address, "registered": False}
    assert (
        client.post(
            "/competitions/invitation-links/check?decline=true", json={"token": refusal}
        ).status_code
        == 200
    )
    assert (
        client.post("/competitions/invitation-links/decline", json={"token": refusal}).status_code
        == 204
    )
    assert client.get(path, headers=headers).json() == []
    assert client.post(path, headers=headers, json={"email": address}).status_code == 201


def test_protocol_retries_without_duplicate_delivery(
    client, users, finished_competition, monkeypatch
):
    monkeypatch.setattr(mail.settings, "SMTP_ENABLED", True)
    monkeypatch.setattr(mail.settings, "SMTP_USERNAME", "app@example.com")
    deliveries = []

    def fake_delivery(message):
        if list(message.iter_attachments()):
            deliveries.append(message)
            if message["To"] == "two@example.com" and len(deliveries) == 2:
                return "retry"
        return "sent"

    monkeypatch.setattr(mail, "_deliver", fake_delivery)
    root = f"/competitions/{finished_competition['comp']['id']}/protocol"
    headers = {**auth(users["admin"]["token"]), "Idempotency-Key": "first"}
    body = {
        "addresses": ["one@example.com", "one@example.com", "two@example.com"],
        "comment": "Правила",
    }
    first = client.post(root + "/requests", json=body, headers=headers)
    assert first.status_code == 202
    assert client.post(root + "/requests", json=body, headers=headers).json() == first.json()
    for suffix, status in (("second", 202), ("third", 429)):
        assert (
            client.post(
                root + "/requests",
                json={"addresses": ["three@example.com"]},
                headers={**headers, "Idempotency-Key": suffix},
            ).status_code
            == status
        )
    session_factory = client.app.state.session_factory
    mail.process_outbox(session_factory)
    assert [message["To"] for message in deliveries] == [
        "one@example.com",
        "two@example.com",
        "three@example.com",
    ]
    assert "Комментарий отправителя:" in deliveries[0].get_body().get_content()
    assert next(deliveries[0].iter_attachments()).get_payload(decode=True).startswith(b"%PDF")
    judge_headers = auth(users["judge"]["token"])
    assert set(client.get(root + "/recipients", headers=judge_headers).json()) == {
        "one@example.com",
        "three@example.com",
    }
    with session_factory() as db:
        item = db.scalars(
            select(EmailOutbox).where(EmailOutbox.to_email == "two@example.com")
        ).one()
        assert item.status == "pending"
        item.next_attempt_at = utcnow() - timedelta(seconds=1)
        db.commit()
    mail.process_outbox(session_factory)
    assert [message["To"] for message in deliveries[3:]] == ["two@example.com"]
    assert set(client.get(root + "/recipients", headers=judge_headers).json()) == {
        "one@example.com",
        "two@example.com",
        "three@example.com",
    }


def test_encrypted_backup_can_be_restored(tmp_path):
    db_path = tmp_path / "data.db"
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("CREATE TABLE example (value TEXT)")
        db.execute("INSERT INTO example VALUES ('test-only marker')")
        db.commit()
    key = b"x" * 32
    archive = create_backup(db_path, tmp_path / "backups", key)
    assert b"test-only marker" not in archive.read_bytes()
    assert create_backup(db_path, tmp_path / "backups", key) is None
    restore_backup(archive, tmp_path / "restored", key)
    with closing(sqlite3.connect(tmp_path / "restored" / "judge_helper.db")) as db:
        assert db.execute("SELECT value FROM example").fetchone() == ("test-only marker",)


def test_concurrent_score_changes_leave_one_whole_row(tmp_path):
    app = create_app(database_url=f"sqlite:///{tmp_path / 'concurrent.db'}")
    with TestClient(app) as client:
        judge = register_user(client, "current@example.com", "Тестовый судья")
        headers = auth(judge["token"])
        comp = create_competition(client, judge["token"])
        participant = add_participant(client, judge["token"], comp["id"])
        root = f"/competitions/{comp['id']}"
        assert client.post(root + "/start", headers=headers).status_code == 200

        def save(value):
            return client.put(
                root + f"/scores/participants/{participant['id']}",
                headers=headers,
                json={
                    "values": [{"criterion_id": "score", "value": value}],
                    "comment": str(value),
                },
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            assert list(executor.map(save, (0, 10))) == [200, 200]
        with app.state.session_factory() as db:
            score = db.scalars(select(Score)).one()
            assert score.criterion_values == {"score": int(score.comment)}


def test_browser_subscription_queues_a_notification(client, users, monkeypatch):
    headers = auth(users["judge"]["token"])
    endpoint = "https://fcm.googleapis.com/fcm/send/test"
    key = client.get("/notifications/push/key", headers=headers).json()["public_key"]
    assert len(key) == 87
    data = {"endpoint": endpoint, "keys": {"p256dh": "x" * 87, "auth": "a" * 22}}
    url = "/notifications/push/subscription"
    assert client.put(url, headers=headers, json=data).status_code == 204
    assert (
        client.put(
            url, headers=headers, json={**data, "endpoint": "https://other.example/"}
        ).status_code
        == 422
    )
    with client.app.state.session_factory() as db:
        user = db.get(User, users["judge"]["user"]["id"])
        notify_user(db, user, "started", "Соревнование началось")
        db.commit()
    delivered = []
    monkeypatch.setattr(push, "webpush", lambda info, **kwargs: delivered.append(info["endpoint"]))
    push.process_push(client.app.state.session_factory)
    assert delivered == [endpoint]
