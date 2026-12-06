"""Статистика, выгрузки и отправка протокола."""

from __future__ import annotations

import csv
import io
import statistics
import textwrap
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import lock_for_write
from ..deps import get_current_user, get_db
from ..idempotency import Action
from ..models import (
    Category,
    Competition,
    CompetitionStatus,
    EmailOutbox,
    ProtocolJob,
    User,
    utcnow,
)
from ..schemas import JudgeStatEntry, JudgeStatsRow, ProtocolShareIn
from ..scoring import averages, competition_criteria, score_groups, score_values
from ..services import audit, comp_judge_users, fio_display, require_admin, require_member
from ..settings import settings
from ..utils import mean, round2
from .results import final_results, sort_results

router = APIRouter(prefix="/competitions/{competition_id}", tags=["Отчёты и статистика"])
TOTAL = "Соревновательный балл"


def _require_finished(db: Session, competition_id: int, user: User) -> Competition:
    comp = require_member(db, competition_id, user)
    if comp.status != CompetitionStatus.finished.value:
        raise HTTPException(
            status_code=409, detail="Отчёты доступны после завершения соревнования"
        )
    return comp


@router.get("/judges/stats", response_model=list[JudgeStatsRow])
def judges_stats(
    competition_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comp = _require_finished(db, competition_id, user)
    require_admin(comp, user)
    criteria = competition_criteria(comp)
    finals = {row.participant.id: row for row in final_results(db, comp)}
    scores_by_judge = {}
    for group in score_groups(db, comp.id).values():
        for score in group:
            scores_by_judge.setdefault(score.judge_id, []).append(score)

    result = []
    for judge in comp_judge_users(db, comp.id):
        scores = scores_by_judge.get(judge.id, [])
        avg, total = averages(criteria, scores)
        entries = []
        for score in scores:
            final = finals[score.participant_id]
            values = score_values(score)
            entries.append(
                JudgeStatEntry(
                    participant=fio_display(final.participant),
                    category=final.participant.category,
                    values=values,
                    criteria_scores=final.criteria_scores,
                    artistry=values.get("artistry"),
                    technique=values.get("technique"),
                    artistry_final=final.artistry_score,
                    technique_final=final.technique_score,
                    total=sum(values.values()),
                    competition_score=final.competition_score,
                )
            )
        result.append(
            JudgeStatsRow(
                judge_id=judge.id,
                full_name=judge.full_name,
                email=judge.email,
                averages=avg,
                avg_artistry=avg.get("artistry"),
                avg_technique=avg.get("technique"),
                avg_total=total,
                entries=entries,
            )
        )
    return result


def _csv_response(filename: str, rows: list) -> Response:
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    for row in rows:
        writer.writerow([_csv_value(value) for value in row])
    return Response(
        output.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _csv_value(value):
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.2f}".replace(".", ",")
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@router.get("/results.csv", response_class=Response)
def results_csv(
    competition_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comp = _require_finished(db, competition_id, user)
    criteria = competition_criteria(comp)
    alphabetical = sorted(
        final_results(db, comp), key=lambda r: fio_display(r.participant).casefold()
    )
    rows = [["ФИО", "Категория", *[c["name"] for c in criteria], TOTAL]]
    for row in sort_results(alphabetical, "competition_score"):
        rows.append(
            [
                fio_display(row.participant),
                row.participant.category,
                *[row.criteria_scores[c["id"]] for c in criteria],
                row.competition_score,
            ]
        )
    return _csv_response(f"results_{comp.id}.csv", rows)


def _chart_data(db, comp, mode, category, criterion_id):
    criteria = competition_criteria(comp)
    mode = mode or ("criteria" if category is not None else "categories")
    if mode == "criteria":
        if category is None or criterion_id is not None:
            raise HTTPException(status_code=422, detail="Выберите одну категорию")
        categories = [category]
    else:
        if category is not None:
            raise HTTPException(status_code=422, detail="Выберите один критерий")
        criterion_id = criterion_id or criteria[0]["id"]
        categories = list(Category)

    series = criteria if mode == "criteria" else [c for c in criteria if c["id"] == criterion_id]
    if not series:
        raise HTTPException(status_code=422, detail="Критерий не найден")
    grouped = {cat.value: [] for cat in categories}
    for row in final_results(db, comp):
        if row.participant.category in grouped:
            grouped[row.participant.category].append(row)
    points = []
    for name, rows in grouped.items():
        for field in [*series, {"id": None, "name": TOTAL}]:
            key = field["id"]
            values = [
                row.criteria_scores[key] if key is not None else row.competition_score
                for row in rows
            ]
            values = [value for value in values if value is not None]
            stats = None
            if values:
                stats = {
                    "mean": round2(mean(values)),
                    "min": min(values),
                    "max": max(values),
                    "median": round2(statistics.median(values)),
                }
            points.append(
                {
                    "category": name,
                    "indicator": field["name"],
                    "panel": "criteria" if key is not None else "total",
                    "statistics": stats,
                }
            )
    return {"mode": mode, "total_max": 10 * len(criteria), "points": points}


@router.get("/reports/chart")
def chart(
    competition_id: int,
    mode: Literal["categories", "criteria"] | None = None,
    category: Category | None = None,
    criterion_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comp = _require_finished(db, competition_id, user)
    return _chart_data(db, comp, mode, category, criterion_id)


@router.get("/reports/chart.csv", response_class=Response)
def chart_csv(
    competition_id: int,
    mode: Literal["categories", "criteria"] | None = None,
    category: Category | None = None,
    criterion_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    data = chart(competition_id, mode, category, criterion_id, user, db)
    rows = [["Категория", "Показатель", "Среднее", "Минимум", "Максимум", "Медиана"]]
    for point in data["points"]:
        measures = point["statistics"] or {}
        rows.append(
            [
                point["category"],
                point["indicator"],
                *[measures.get(key) for key in ("mean", "min", "max", "median")],
            ]
        )
    return _csv_response(f"chart_{competition_id}.csv", rows)


def _image_font(size):
    for path in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


@router.get("/reports/chart.png", response_class=Response)
def chart_png(
    competition_id: int,
    mode: Literal["categories", "criteria"] | None = None,
    category: Category | None = None,
    criterion_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    data = chart(competition_id, mode, category, criterion_id, user, db)
    points = [p for p in data["points"] if p["panel"] == "criteria"]
    width = max(800, 120 * len(points) + 110)
    height = 730
    image = Image.new("RGB", (width, height), "#ffffff")
    draw = ImageDraw.Draw(image)
    small, normal, title = _image_font(12), _image_font(16), _image_font(21)
    markers = {"min": "#b91c1c", "median": "#9a5800", "max": "#087542"}
    for top, panel, limit, label in (
        (18, "criteria", 10, "Критерии"),
        (365, "total", data["total_max"], TOTAL),
    ):
        chart_points = [p for p in data["points"] if p["panel"] == panel]
        if data["mode"] == "criteria" and category is not None:
            subtitle = category.value
        else:
            subtitle = chart_points[0]["indicator"] if panel == "criteria" else ""
        draw.text(
            (50, top), " — ".join(filter(None, (label, subtitle))), font=title, fill="#182236"
        )
        floor, ceiling = top + 215, top + 51
        for position in range(6):
            y = floor - (floor - ceiling) * position / 5
            draw.line((55, y, width - 35, y), fill="#d8e0eb")
            draw.text((13, y - 6), f"{limit * position / 5:g}", fill="#182236", font=small)
        slot = (width - 100) / len(chart_points)
        for i, point in enumerate(chart_points):
            mid = 60 + slot * (i + 0.5)
            stats = point["statistics"]
            if stats is None:
                draw.text((mid, floor - 45), "Нет данных", font=small, fill="#42526b", anchor="mm")
            else:

                def height_at(value):
                    return floor - (floor - ceiling) * value / limit

                draw.rectangle(
                    (mid - 30, height_at(stats["mean"]), mid + 30, floor), fill="#3466b1"
                )
                for tick, (key, color) in enumerate(markers.items()):
                    y = height_at(stats[key])
                    draw.line(
                        (mid - 30 + 21 * tick, y, mid - 12 + 21 * tick, y), fill=color, width=3
                    )
                draw.text(
                    (mid, floor + 7),
                    f"{stats['mean']:.2f}",
                    font=small,
                    fill="#182236",
                    anchor="mt",
                )
            caption = point["category"] if data["mode"] == "categories" else point["indicator"]
            wrapped = "\n".join(textwrap.wrap(caption, width=max(14, int(slot / 8))))
            draw.multiline_text(
                (mid, floor + 28), wrapped, font=small, fill="#182236", anchor="ma", align="center"
            )
    draw.text((55, 696), "Среднее — высота столбца", font=normal, fill="#3466b1")
    for index, (caption, color) in enumerate(
        zip(("Минимум", "Медиана", "Максимум"), markers.values())
    ):
        draw.text((305 + 125 * index, 696), caption, font=normal, fill=color)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return Response(
        output.getvalue(),
        media_type="image/png",
        headers={"Content-Disposition": f'inline; filename="chart_{competition_id}.png"'},
    )


_FONT_CANDIDATES = (
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
)

_FONT_BOLD_CANDIDATES = (
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/Arialbd.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
)


def _register_font() -> tuple[str | None, str | None]:
    """Ищет системные шрифты с поддержкой кириллицы: (обычный, жирный)."""
    import os

    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    regular = None
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont("AppFont", path))
                regular = "AppFont"
                break
            except Exception:
                continue
    bold = None
    if regular:
        for path in _FONT_BOLD_CANDIDATES:
            if os.path.exists(path):
                try:
                    pdfmetrics.registerFont(TTFont("AppFontBold", path))
                    bold = "AppFontBold"
                    break
                except Exception:
                    continue
    return regular, bold


def _protocol(db: Session, comp: Competition) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    criteria = competition_criteria(comp)
    result_rows = final_results(db, comp)
    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=A4, invariant=1)
    width, height = A4
    font, bold = _register_font()
    font = font or "Helvetica"
    y = height - 42

    def line(label: str, size: int = 10, heading: bool = False):
        nonlocal y
        for element in textwrap.wrap(label, width=95 if size < 12 else 70) or [""]:
            if y < 50:
                pdf.showPage()
                y = height - 42
            pdf.setFont((bold or font) if heading else font, size)
            pdf.drawString(38, y, element)
            y -= size + 4

    line("ПРОТОКОЛ", 18, True)
    line(f"Соревнование №{comp.id} «{comp.name}»", 14, True)
    line(f"Даты: {comp.dates}. Место: {comp.place}.")
    line(f"Часовой пояс: {datetime.now().astimezone().tzname()}")
    line("Критерии", 12, True)
    for index, criterion in enumerate(criteria, 1):
        line(f"{index}. {criterion['name']}")
    for category in Category:
        rows = sort_results(
            [row for row in result_rows if row.participant.category == category.value],
            "competition_score",
        )
        if not rows:
            continue
        line(category.value, 12, True)
        line("Баллы приведены в порядке критериев, последнее значение — соревновательный балл.")
        for index, row in enumerate(rows, 1):
            line(f"{index}. {fio_display(row.participant)}")
            grades = [row.criteria_scores[c["id"]] for c in criteria] + [row.competition_score]
            line("     " + "   |   ".join("—" if v is None else f"{v:.2f}" for v in grades))
        best = rows[0].competition_score
        if best is not None:
            names = [fio_display(row.participant) for row in rows if row.competition_score == best]
            line(f"Победители ({best:.2f}): " + ", ".join(names), heading=True)
    line("Судьи", 12, True)
    for judge in comp_judge_users(db, comp.id):
        line(f"{judge.full_name} ({judge.email})")
        line("Подпись _____________   Расшифровка _____________________   Дата _____________")
    pdf.save()
    return output.getvalue()


@router.get("/protocol.pdf", response_class=Response)
def protocol_pdf(
    competition_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comp = _require_finished(db, competition_id, user)
    return Response(
        _protocol(db, comp),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="protocol_{competition_id}.pdf"'},
    )


def _job_status(db: Session, job: ProtocolJob) -> dict:
    items = db.scalars(select(EmailOutbox).where(EmailOutbox.protocol_job_id == job.id))
    return {
        "id": job.id,
        "recipients": [{"address": item.to_email, "status": item.status} for item in items],
    }


@router.get("/protocol/recipients")
def sent_recipients(
    competition_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    comp = _require_finished(db, competition_id, user)
    return list(
        db.scalars(
            select(EmailOutbox.to_email)
            .join(ProtocolJob)
            .where(ProtocolJob.competition_id == comp.id, EmailOutbox.status == "sent")
            .distinct()
            .order_by(EmailOutbox.to_email)
        )
    )


@router.get("/protocol/requests/{job_id}")
def protocol_status(
    competition_id: int,
    job_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_finished(db, competition_id, user)
    job = db.get(ProtocolJob, job_id)
    if job is None or job.competition_id != competition_id or job.user_id != user.id:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    return _job_status(db, job)


@router.post("/protocol/requests", status_code=202)
def share_protocol(
    competition_id: int,
    data: ProtocolShareIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lock_for_write(db)
    comp = _require_finished(db, competition_id, user)
    action = Action(db, request, user.id, data.model_dump())
    if (previous := action.previous()) is not None:
        return _job_status(db, db.get(ProtocolJob, previous["id"]))
    if not settings.SMTP_ENABLED:
        raise HTTPException(status_code=503, detail="Почтовая отправка не настроена")
    now = utcnow()
    daily = timedelta(days=1)
    recent = timedelta(minutes=10)
    day_jobs = list(
        db.scalars(
            select(ProtocolJob)
            .where(
                ProtocolJob.user_id == user.id,
                ProtocolJob.created_at > now - daily,
            )
            .order_by(ProtocolJob.created_at)
        )
    )
    short_jobs = [job for job in day_jobs if job.created_at > now - recent]
    if len(short_jobs) >= 2:
        seconds = max(1, int((short_jobs[-2].created_at + recent - now).total_seconds()) + 1)
        raise HTTPException(
            status_code=429,
            detail=f"Повторите отправку через {seconds} сек.",
            headers={"Retry-After": str(seconds)},
        )
    available = 200 - sum(job.address_count for job in day_jobs)
    if len(data.addresses) > available:
        raise HTTPException(
            status_code=429, detail=f"Доступно адресов за сутки: {max(0, available)}"
        )
    job = ProtocolJob(
        competition_id=comp.id,
        user_id=user.id,
        address_count=len(data.addresses),
        created_at=now,
        pdf=_protocol(db, comp),
    )
    db.add(job)
    db.flush()
    body = f"Судья {user.full_name} делится протоколом соревнования «{comp.name}»."
    if data.comment.strip():
        body += f"\n\nКомментарий отправителя:\n{data.comment.strip()}"
    for address in dict.fromkeys(data.addresses):
        db.add(
            EmailOutbox(
                to_email=address,
                subject="Протокол соревнования",
                body=body,
                protocol_job_id=job.id,
            )
        )
    audit(
        db,
        request,
        user,
        "judge",
        "share_protocol",
        "competition",
        comp.id,
        new_value={"addresses": data.addresses, "job": job.id},
    )
    action.store({"id": job.id})
    db.commit()
    return _job_status(db, job)
