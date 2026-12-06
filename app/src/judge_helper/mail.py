"""Доставка исходящей почты через SMTP с шифрованием."""

import logging
import os
import smtplib
import ssl
from datetime import timedelta
from email.message import EmailMessage

from sqlalchemy import or_, select

from .database import lock_for_write
from .models import EmailOutbox, ProtocolJob, utcnow
from .settings import settings

logger = logging.getLogger("judge_helper.mail")
RETRY_DELAYS = (30, 300, 1200)


def _deliver(message: EmailMessage) -> str:
    sending = False
    smtp = None
    try:
        smtp = smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=12)
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
        sending = True
        smtp.send_message(message)
    except smtplib.SMTPRecipientsRefused as exc:
        codes = [details[0] for details in exc.recipients.values()]
        return "retry" if any(400 <= code < 500 for code in codes) else "failed"
    except smtplib.SMTPResponseException as exc:
        return "retry" if 400 <= exc.smtp_code < 500 else "failed"
    except OSError:
        return "unknown" if sending else "retry"
    finally:
        if smtp is not None:
            smtp.close()
    return "sent"


def process_outbox(session_factory, limit: int = 25) -> None:
    if not settings.SMTP_ENABLED:
        return
    for _ in range(limit):
        now = utcnow()
        with session_factory() as db:
            lock_for_write(db)
            db.query(EmailOutbox).filter(
                EmailOutbox.status == "sending", EmailOutbox.next_attempt_at <= now
            ).update({EmailOutbox.status: "unknown"}, synchronize_session=False)
            item = db.scalar(
                select(EmailOutbox)
                .where(
                    EmailOutbox.status == "pending",
                    or_(EmailOutbox.next_attempt_at.is_(None), EmailOutbox.next_attempt_at <= now),
                )
                .order_by(EmailOutbox.id)
                .limit(1)
            )
            if item is None:
                db.commit()
                return
            message = EmailMessage()
            message["From"] = settings.SMTP_USERNAME
            message["To"] = item.to_email
            message["Subject"] = item.subject
            message.set_content(item.body)
            if item.protocol_job_id is not None:
                job = db.get(ProtocolJob, item.protocol_job_id)
                if job is None or job.pdf is None:
                    item.status = "failed"
                    db.commit()
                    continue
                message.add_attachment(
                    job.pdf,
                    maintype="application",
                    subtype="pdf",
                    filename=f"protocol_{job.competition_id}.pdf",
                )
            item.attempts += 1
            item.status = "sending"
            item.next_attempt_at = now + timedelta(minutes=3)
            item_id = item.id
            db.commit()

        result = _deliver(message)
        with session_factory() as db:
            lock_for_write(db)
            item = db.get(EmailOutbox, item_id)
            if item is None or item.status not in ("sending", "unknown"):
                continue
            if result == "retry" and item.attempts <= len(RETRY_DELAYS):
                item.status = "pending"
                item.next_attempt_at = utcnow() + timedelta(
                    seconds=RETRY_DELAYS[item.attempts - 1]
                )
            else:
                item.status = "failed" if result == "retry" else result
                item.next_attempt_at = None
                item.body = ""
            db.commit()
        if result in ("failed", "unknown"):
            logger.warning("Письмо %s: статус %s", item_id, result)


def alert_operator(subject: str, body: str) -> None:
    address = os.environ.get("OPS_EMAIL", "").strip()
    if not address or not settings.SMTP_ENABLED:
        return
    alert = EmailMessage()
    alert["From"] = settings.SMTP_USERNAME
    alert["To"] = address
    alert["Subject"] = subject
    alert.set_content(body)
    if _deliver(alert) != "sent":
        logger.warning("Не удалось отправить служебное уведомление")
