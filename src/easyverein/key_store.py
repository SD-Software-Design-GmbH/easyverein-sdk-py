from __future__ import annotations

import os
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

_STALE_LOCK_SECONDS = 10 * 60
_LOCK_RETRY_SECONDS = 0.2
_RENAME_ATTEMPTS = 5


class KeyStore(Protocol):
    def load(self) -> str: ...

    def update(self, exchange: Callable[[str], str]) -> None: ...


class KeyFile:
    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)

    def load(self) -> str:
        key = self.path.read_text(encoding="utf-8-sig").strip()
        if not key:
            raise ValueError(f"{self.path} is empty")
        return key

    def update(self, exchange: Callable[[str], str]) -> None:
        target = self.path.resolve(strict=True)
        temporary = target.with_name(f"{target.name}.tmp")
        with _lock(target.with_name(f"{target.name}.lock")):
            _finish_interrupted_update(temporary, target)
            current_key = self.load()
            mode = stat.S_IMODE(target.stat().st_mode)
            _write_durably(temporary, "")
            try:
                new_key = exchange(current_key)
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
            if new_key == current_key:
                temporary.unlink(missing_ok=True)
                return
            _write_durably(temporary, new_key)
            os.chmod(temporary, mode)
            _replace(temporary, target, new_key)


def key_file(path: str | os.PathLike[str]) -> KeyFile:
    return KeyFile(path)


def _finish_interrupted_update(temporary: Path, target: Path) -> None:
    try:
        new_key = temporary.read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        return
    if new_key:
        _replace(temporary, target, new_key)


def _write_durably(path: Path, content: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())


def _replace(temporary: Path, target: Path, new_key: str) -> None:
    for _ in range(_RENAME_ATTEMPTS):
        try:
            os.replace(temporary, target)
            return
        except OSError:
            time.sleep(_LOCK_RETRY_SECONDS)
    _write_durably(target, new_key)
    temporary.unlink(missing_ok=True)


@contextmanager
def _lock(path: Path) -> Iterator[None]:
    while not _create_lock(path):
        time.sleep(_LOCK_RETRY_SECONDS)
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def _create_lock(path: Path) -> bool:
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        return True
    except FileExistsError:
        try:
            if time.time() - path.stat().st_mtime > _STALE_LOCK_SECONDS:
                path.unlink(missing_ok=True)
        except FileNotFoundError:
            pass
        return False
