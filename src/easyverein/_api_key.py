from __future__ import annotations

import contextlib
import re
import threading
from collections.abc import Callable

from .key_store import KeyStore

_VALID_KEY = re.compile(r"[\x21-\x7e]+")


class ApiKey:
    def __init__(
        self,
        api_key: str | None,
        key_store: KeyStore | None,
        request_new_key: Callable[[str], str],
        warn: Callable[[str], None],
        maximum_wait_seconds: float,
    ) -> None:
        api_key = (api_key or "").strip()
        if bool(api_key) == (key_store is not None):
            raise TypeError("Pass either api_key or key_store")
        self._key = _checked(api_key) if api_key else None
        self._store = key_store
        self._request_new_key = request_new_key
        self._warn = warn
        self._maximum_wait_seconds = maximum_wait_seconds
        self._lock = threading.Lock()
        self._renewal: threading.Thread | None = None
        self._is_unsaved = False
        self._has_warned = False

    def current(self) -> str:
        if self._is_unsaved:
            self._start(self._save)
        self._wait_for_renewal()
        with self._lock:
            if self._key is None:
                assert self._store is not None
                self._key = _checked(self._store.load())
            return self._key

    def expires_soon(self, used_key: str) -> None:
        if self._store is None:
            if not self._has_warned:
                self._has_warned = True
                self._warn(
                    "The API key expires soon. Pass a key_store instead of api_key to renew it automatically."
                )
            return
        if self._key == used_key:
            self._start(self._renew)
        self._wait_for_renewal()

    def after_rejection(self, rejected_key: str) -> str | None:
        self._wait_for_renewal()
        store = self._store
        if self._key == rejected_key and store is not None and not self._is_unsaved:
            self._key = _checked(store.load())
            if self._key == rejected_key:
                self._start(lambda: store.update(lambda stored_key: stored_key))
                self._wait_for_renewal()
                self._key = _checked(store.load())
        return None if self._key == rejected_key else self._key

    def _start(self, action: Callable[[], None]) -> None:
        with self._lock:
            if self._renewal is not None and self._renewal.is_alive():
                return

            def run() -> None:
                with contextlib.suppress(Exception):
                    action()

            renewal = threading.Thread(target=run, name="easyverein-key-renewal", daemon=True)
            renewal.start()
            self._renewal = renewal

    def _wait_for_renewal(self) -> None:
        renewal = self._renewal
        if renewal is not None:
            renewal.join(self._maximum_wait_seconds)

    def _renew(self) -> None:
        assert self._store is not None

        def exchange(stored_key: str) -> str:
            key = _checked(stored_key)
            new_key = _checked(self._request_new_key(key)) if key == self._key else key
            self._is_unsaved = new_key != key
            self._key = new_key
            return new_key

        try:
            self._store.update(exchange)
            self._is_unsaved = False
        except Exception as error:
            if self._is_unsaved:
                self._warn(
                    "The API key was renewed, but the new one could not be saved yet. The old one no longer "
                    f"works. The next request tries to save it again. {error}"
                )
            else:
                self._warn(f"The API key could not be renewed. {error}")

    def _save(self) -> None:
        assert self._store is not None and self._key is not None
        key = self._key
        try:
            self._store.update(lambda _stored_key: key)
            self._is_unsaved = False
        except Exception:
            self._is_unsaved = True


def _checked(key: str) -> str:
    trimmed = key.strip().lstrip("\ufeff")
    if not _VALID_KEY.fullmatch(trimmed):
        raise ValueError("The API key is empty or contains spaces or line breaks")
    return trimmed
