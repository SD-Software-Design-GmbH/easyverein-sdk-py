from __future__ import annotations

import json
import math
import re
import time
import warnings
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from ._api_key import ApiKey
from .errors import to_api_error
from .key_store import KeyStore

HOST = "https://easyverein.com"
API_PATH = "/api/v3.0/"
_DEFAULT_WAIT_SECONDS = 60.0
_MAXIMUM_WAIT_SECONDS = 300.0
_MAX_ATTEMPTS = 5
_MAX_REDIRECTS = 5
_KEY_EXCHANGE_TIMEOUT_SECONDS = 120
_ABSOLUTE = re.compile(r"[a-z][a-z0-9+.-]*://", re.IGNORECASE)

Scalar = str | int | float | bool | date | Decimal
ParameterValue = Scalar | Iterable[Scalar] | None
Files = Mapping[str, tuple[str, bytes]]


class KeyRenewalWarning(UserWarning):
    """The API key expires soon or could not be renewed.

    Pass `on_warning` to the client to handle these messages yourself.
    """


def _warn(message: str) -> None:
    warnings.warn(message, KeyRenewalWarning, stacklevel=3)


class Http:
    def __init__(
        self,
        api_key: str | None,
        key_store: KeyStore | None,
        timeout: float,
        on_warning: Callable[[str], None] | None,
        transport: httpx.BaseTransport | None,
    ) -> None:
        self._client = httpx.Client(timeout=timeout, transport=transport, follow_redirects=False)
        self.key = ApiKey(api_key, key_store, self._request_new_key, on_warning or _warn, timeout)
        self.clock_offset = timedelta(0)

    def close(self) -> None:
        self._client.close()

    def json(
        self,
        method: str,
        path: str,
        params: Mapping[str, object] | None = None,
        body: Any = None,
        files: Files | None = None,
    ) -> Any:
        response = self.send(method, path, params, body, files)
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as error:
            raise ValueError(f"{method} {response.url.path} did not answer with JSON") from error

    def send(
        self,
        method: str,
        path: str,
        params: Mapping[str, object] | None = None,
        body: Any = None,
        files: Files | None = None,
    ) -> httpx.Response:
        url = to_url(path, params)
        content = None if body is None or files is not None else to_json(body)
        headers = {"Accept": "application/json"}
        if content is not None:
            headers["Content-Type"] = "application/json"
        key = self.key.current()
        attempt = 0
        redirects = 0
        while True:
            attempt += 1
            response = self._client.request(
                method,
                url,
                headers={**headers, "Authorization": f"Bearer {key}"},
                content=content,
                data=body if files is not None else None,
                files=files,
            )
            self._remember_server_time(response)

            if response.has_redirect_location and method in ("GET", "HEAD") and redirects < _MAX_REDIRECTS:
                redirects += 1
                attempt -= 1
                url = to_url(str(url.join(response.headers["Location"])))
                continue
            if response.status_code == 429 and attempt < _MAX_ATTEMPTS:
                time.sleep(_wait_seconds(response))
                continue
            if response.status_code == 401 and attempt < _MAX_ATTEMPTS:
                newer_key = self.key.after_rejection(key)
                if newer_key:
                    key = newer_key
                    continue
            if response.is_error or 300 <= response.status_code < 400:
                raise to_api_error(response.status_code, method, str(url), _read_body(response))
            if response.headers.get("token_refresh_needed", "").lower() == "true":
                self.key.expires_soon(key)
            return response

    def _request_new_key(self, key: str) -> str:
        url = to_url("refresh-token")
        response = self._client.get(
            url,
            headers={"Accept": "application/json", "Authorization": f"Bearer {key}"},
            timeout=_KEY_EXCHANGE_TIMEOUT_SECONDS,
        )
        body = _read_body(response)
        if response.is_error:
            raise to_api_error(response.status_code, "GET", str(url), body)
        new_key = body.get("Bearer") if isinstance(body, dict) else None
        if not isinstance(new_key, str):
            raise ValueError("The answer contains no key")
        return new_key

    def _remember_server_time(self, response: httpx.Response) -> None:
        try:
            server_time = parsedate_to_datetime(response.headers.get("Date", ""))
        except (TypeError, ValueError, IndexError):
            return
        if server_time.tzinfo is None:
            server_time = server_time.replace(tzinfo=UTC)
        self.clock_offset = server_time - datetime.now(UTC)


def to_url(path: str, params: Mapping[str, object] | None = None) -> httpx.URL:
    if not path:
        raise ValueError("The path is empty")
    if _ABSOLUTE.match(path):
        url = httpx.URL(path)
    elif path.startswith("//"):
        url = httpx.URL(f"https:{path}")
    elif path.startswith("/api/"):
        url = httpx.URL(f"{HOST}{path}")
    else:
        url = httpx.URL(f"{HOST}{API_PATH}{path.lstrip('/')}")
    if url.scheme != "https" or url.host != "easyverein.com" or url.port not in (None, 443) or url.userinfo:
        raise ValueError(f"The API key is only sent to {HOST}")
    if params:
        url = url.copy_merge_params({name: _parameter_text(name, value) for name, value in params.items()})
    return url


def to_json(body: Any) -> bytes:
    return json.dumps(body, default=_json_value, ensure_ascii=False).encode()


def _json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return _timestamp(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} cannot be sent to the API")


def _timestamp(value: datetime) -> str:
    moment = value if value.tzinfo else value.astimezone()
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parameter_text(name: str, value: object) -> str:
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes, Mapping)):
        text = ",".join(_scalar_text(name, item) for item in value)
    else:
        text = _scalar_text(name, value)
    if not text:
        raise ValueError(f"The parameter {name} is empty. The API would ignore it and return all entries.")
    return text


def _scalar_text(name: str, value: object) -> str:
    if value is None or value == "":
        raise ValueError(f"The parameter {name} is empty. The API would ignore it and return all entries.")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return _timestamp(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (str, int, float, Decimal)):
        return str(value)
    raise TypeError(f"The parameter {name} has a value of type {type(value).__name__}")


def _wait_seconds(response: httpx.Response) -> float:
    try:
        seconds = float(response.headers["Retry-After"])
    except (KeyError, ValueError):
        return _DEFAULT_WAIT_SECONDS
    if not math.isfinite(seconds):
        return _DEFAULT_WAIT_SECONDS
    return min(max(seconds, 0.0), _MAXIMUM_WAIT_SECONDS)


def _read_body(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return response.text
