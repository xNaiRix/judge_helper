"""Фоновая отправка браузерных уведомлений по подписке."""

import base64
import hashlib
import hmac
import json
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from pywebpush import WebPushException, webpush
from requests import Session
from sqlalchemy import select

from .database import lock_for_write
from .models import PushDelivery, PushSubscription, User
from .settings import settings

P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
PUSH_HOSTS = {"fcm.googleapis.com", "updates.push.services.mozilla.com", "push.yandex.ru"}


def _keys() -> tuple[str, str]:
    seed = hmac.digest(settings.SECRET_KEY.encode(), b"judge-helper:web-push", hashlib.sha256)
    secret = int.from_bytes(seed, "big") % (P256_ORDER - 1) + 1
    private = ec.derive_private_key(secret, ec.SECP256R1())
    raw = private.private_bytes(
        serialization.Encoding.DER,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public = private.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return tuple(base64.urlsafe_b64encode(key).decode().rstrip("=") for key in (raw, public))


def public_key() -> str:
    return _keys()[1]


def validate_endpoint(endpoint: str) -> None:
    try:
        url = urlsplit(endpoint)
        host = url.hostname or ""
        if (
            url.scheme == "https"
            and url.port in (None, 443)
            and not url.username
            and not url.password
            and url.path
            and not url.fragment
            and (host in PUSH_HOSTS or host.endswith(".push.apple.com"))
        ):
            return
    except ValueError:
        pass
    raise HTTPException(status_code=422, detail="Неизвестный адрес службы уведомлений")


class _PushSession(Session):
    def request(self, method, url, **kwargs):
        kwargs["allow_redirects"] = False
        return super().request(method, url, **kwargs)


def process_push(session_factory, limit: int = 5) -> None:
    for _ in range(limit):
        with session_factory() as db:
            lock_for_write(db)
            job = db.scalar(select(PushDelivery).order_by(PushDelivery.id).limit(1))
            if job is None:
                return
            subscription = db.get(PushSubscription, job.subscription_id)
            db.delete(job)
            db.commit()
            user = db.get(User, subscription.user_id) if subscription else None
            if user is None or not user.notifications_enabled:
                continue
            validate_endpoint(subscription.endpoint)
            subscription_info = {"endpoint": subscription.endpoint, "keys": subscription.keys}
            subscription_id = subscription.id
        private, _ = _keys()
        subject = (
            f"mailto:{settings.SMTP_USERNAME}"
            if settings.SMTP_USERNAME
            else settings.APP_PUBLIC_URL
        )
        try:
            with _PushSession() as session:
                webpush(
                    subscription_info,
                    data=json.dumps({"message": "Новое уведомление"}),
                    vapid_private_key=private,
                    vapid_claims={"sub": subject},
                    timeout=8,
                    ttl=86_400,
                    requests_session=session,
                )
        except WebPushException as exc:
            if exc.response is not None and exc.response.status_code in (404, 410):
                with session_factory() as db:
                    lock_for_write(db)
                    db.query(PushSubscription).filter(
                        PushSubscription.id == subscription_id
                    ).delete()
                    db.commit()
