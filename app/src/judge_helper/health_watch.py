"""Отдельный процесс, проверяющий доступность приложения."""

import logging
import os
import time
from urllib.request import urlopen

from .mail import alert_operator

logger = logging.getLogger("judge_helper.health_watch")


def main() -> None:
    url = os.environ.get("WATCH_HEALTH_URL", "http://app:8000/health")
    failures = 0
    while True:
        try:
            with urlopen(url, timeout=5) as response:
                if response.status != 200:
                    raise OSError("Неправильный ответ проверки состояния")
            failures = 0
        except OSError:
            failures += 1
            if failures == 3:
                logger.warning("Приложение не ответило на три проверки подряд")
                alert_operator(
                    "Приложение недоступно", "Помощник судьи не ответил на три проверки."
                )
        time.sleep(30)


if __name__ == "__main__":
    main()
