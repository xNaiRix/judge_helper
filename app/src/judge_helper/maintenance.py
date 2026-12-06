"""Повторяемые фоновые задачи приложения."""

import asyncio
import logging
from time import monotonic

from .mail import process_outbox
from .push import process_push
from .services import sweep_expired

logger = logging.getLogger("judge_helper.maintenance")


def _cleanup(session_factory):
    with session_factory() as db:
        sweep_expired(db)


async def maintain(app, stop: asyncio.Event):
    next_cleanup = 0.0
    while not stop.is_set():
        try:
            if monotonic() >= next_cleanup:
                await asyncio.to_thread(_cleanup, app.state.session_factory)
                next_cleanup = monotonic() + 86_400
            await asyncio.to_thread(process_outbox, app.state.session_factory, 3)
            await asyncio.to_thread(process_push, app.state.session_factory)
        except Exception as exc:
            logger.error("Сбой фоновой задачи: %s", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=5)
        except TimeoutError:
            pass
