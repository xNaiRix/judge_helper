"""Снимки SQLite, шифрование архивов и восстановление в отдельный каталог."""

from __future__ import annotations

import argparse
import io
import os
import re
import sqlite3
import tarfile
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"JUDGE-HELPER-BACKUP-1"
NAME = re.compile(r"judge-helper-(\d{8}T\d{6}Z)\.tar\.gz\.aes")
DATE_FORMAT = "%Y%m%dT%H%M%SZ"


def encryption_key() -> bytes:
    try:
        key = bytes.fromhex(os.environ.get("BACKUP_KEY", ""))
    except ValueError as exc:
        raise ValueError("BACKUP_KEY должен содержать 64 шестнадцатеричных символа") from exc
    if len(key) != 32:
        raise ValueError("BACKUP_KEY должен содержать 64 шестнадцатеричных символа")
    return key


def _archives(directory: Path) -> list[tuple[datetime, Path]]:
    items = []
    for file in directory.iterdir():
        match = NAME.fullmatch(file.name)
        if match and file.is_file() and not file.is_symlink():
            items.append(
                (datetime.strptime(match.group(1), DATE_FORMAT).replace(tzinfo=UTC), file)
            )
    return sorted(items, reverse=True)


def _prune(items: list[tuple[datetime, Path]]) -> None:
    keep = {file for _, file in items[:10]}
    groups = (
        (8, lambda dt: dt.isocalendar()[:2]),
        (6, lambda dt: (dt.year, dt.month)),
        (6, lambda dt: (dt.year, (dt.month - 1) // 3)),
    )
    for limit, group in groups:
        selected = set()
        for when, file in items[10:]:
            bucket = group(when)
            if file not in keep and bucket not in selected:
                keep.add(file)
                selected.add(bucket)
            if len(selected) == limit:
                break
    for _, file in items:
        if file not in keep:
            file.unlink()


def create_backup(
    database: Path,
    directory: Path,
    key: bytes,
    *,
    extras: dict | None = None,
    scratch_dir: Path | None = None,
    now=None,
) -> Path | None:
    now = now or datetime.now(UTC)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    items = _archives(directory)
    if items and now - items[0][0] < timedelta(days=3):
        return None
    output = io.BytesIO()
    with NamedTemporaryFile(
        dir=scratch_dir or database.parent, suffix=".snapshot", delete=False
    ) as scratch:
        snapshot = Path(scratch.name)
    try:
        with closing(
            sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
        ) as source:
            with closing(sqlite3.connect(snapshot)) as target:
                source.backup(target)
                if target.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise ValueError("Снимок SQLite повреждён")
        with tarfile.open(fileobj=output, mode="w:gz") as archive:
            archive.add(snapshot, arcname="judge_helper.db")
            for name, source in (extras or {}).items():
                if source.exists() and not source.is_symlink():
                    archive.add(source, arcname=name)
    finally:
        snapshot.unlink(missing_ok=True)
    nonce = os.urandom(12)
    data = MAGIC + nonce + AESGCM(key).encrypt(nonce, output.getvalue(), MAGIC)
    path = directory / ("judge-helper-" + now.strftime(DATE_FORMAT) + ".tar.gz.aes")
    with NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as scratch:
        pending = Path(scratch.name)
        scratch.write(data)
        scratch.flush()
        os.fsync(scratch.fileno())
    try:
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)
    _prune(_archives(directory))
    return path


def restore_backup(archive: Path, directory: Path, key: bytes) -> None:
    blob = archive.read_bytes()
    if not blob.startswith(MAGIC):
        raise ValueError("Неизвестный формат резервной копии")
    offset = len(MAGIC)
    data = AESGCM(key).decrypt(blob[offset : offset + 12], blob[offset + 12 :], MAGIC)
    directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as packed:
        members = packed.getmembers()
        if not any(member.isfile() and member.name == "judge_helper.db" for member in members):
            raise ValueError("Резервная копия не содержит базы")
        for member in members:
            name = Path(member.name)
            if (
                not (member.isfile() or member.isdir())
                or name.is_absolute()
                or ".." in name.parts
                or not (directory / name).resolve().is_relative_to(directory.resolve())
            ):
                raise ValueError("Недопустимая запись в резервной копии")
            target = directory / name
            if member.isdir():
                target.mkdir(mode=0o700, parents=True, exist_ok=True)
            else:
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with target.open("xb") as result:
                    result.write(packed.extractfile(member).read())
                target.chmod(0o600)
    with closing(sqlite3.connect(directory / "judge_helper.db")) as db:
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("Восстановленная база повреждена")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    restore_backup(args.archive, args.new_directory, encryption_key())


if __name__ == "__main__":
    main()
