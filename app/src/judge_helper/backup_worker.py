"""Планировщик резервного копирования в отдельном контейнере."""

import logging
import os
import time
from pathlib import Path

from .backup import create_backup, encryption_key
from .mail import alert_operator

logger = logging.getLogger("judge_helper.backup")


def main() -> None:
    directory = Path(os.environ.get("BACKUP_DIR", "/backups"))
    alerted = False
    while True:
        try:
            create_backup(
                Path("/data/judge_helper.db"),
                directory,
                encryption_key(),
                extras={"certs": Path("/certs"), "logs": Path("/data/logs")},
                scratch_dir=Path("/scratch"),
            )
            alerted = False
            time.sleep(60)
        except Exception as exc:
            logger.error("Сбой резервного копирования: %s", type(exc).__name__)
            if not alerted:
                alert_operator(
                    "Сбой резервного копирования", "Не удалось создать резервную копию."
                )
                alerted = True
            time.sleep(300)


if __name__ == "__main__":
    main()
