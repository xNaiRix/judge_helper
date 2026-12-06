"""Повтор запроса возвращает первоначальный результат операции."""

import hashlib
import json

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ActionReceipt


class Action:
    def __init__(self, db: Session, request: Request, user_id: int, data=None) -> None:
        self.db = db
        self.user_id = user_id
        self.scope = f"{request.method} {request.url.path}"
        self.key = request.headers.get("Idempotency-Key", "")
        if len(self.key) > 128:
            raise HTTPException(status_code=422, detail="Недопустимый идентификатор запроса")
        canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        self.request_hash = hashlib.sha256(canonical.encode()).hexdigest()

    def previous(self) -> dict | None:
        if not self.key:
            return None
        receipt = self.db.scalar(
            select(ActionReceipt).where(
                ActionReceipt.user_id == self.user_id,
                ActionReceipt.scope == self.scope,
                ActionReceipt.key == self.key,
            )
        )
        if receipt is None:
            return None
        if receipt.request_hash != self.request_hash:
            raise HTTPException(
                status_code=409, detail="Идентификатор уже использован с другими данными"
            )
        return receipt.result

    def store(self, result: dict) -> dict:
        if self.key:
            self.db.add(
                ActionReceipt(
                    user_id=self.user_id,
                    scope=self.scope,
                    key=self.key,
                    request_hash=self.request_hash,
                    result=result,
                )
            )
        return result
