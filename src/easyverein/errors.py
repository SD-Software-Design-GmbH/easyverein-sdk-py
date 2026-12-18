from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

_GENERAL = ""


class ApiError(Exception):
    """An error response of the API. The message contains what the API answered."""

    def __init__(self, status: int, method: str, url: str, body: Any) -> None:
        super().__init__(f"{method} {urlsplit(url).path} failed with {status}{_describe(body)}")
        self.status = status
        self.method = method
        self.url = url
        self.body = body

    def __reduce__(self) -> tuple[Any, ...]:
        return _restore, (type(self), self.status, self.method, self.url, self.body, self.args)


class AuthenticationError(ApiError):
    """The API key is wrong or has expired."""


class AccessDeniedError(ApiError):
    """The API key lacks the rights for this."""


class NotFoundError(ApiError):
    """The entry does not exist or is in the wastebasket."""


class RateLimitError(ApiError):
    """There were still too many requests after waiting several times."""


class ValidationError(ApiError):
    """The API rejected the data. `field_errors` holds the messages per field."""

    def __init__(self, status: int, method: str, url: str, body: Any) -> None:
        super().__init__(status, method, url, body)
        self.field_errors = {
            field: messages for field, messages in _read_messages(body).items() if field != _GENERAL
        }


def _restore(
    error_type: type[ApiError], status: int, method: str, url: str, body: Any, args: tuple[Any, ...]
) -> ApiError:
    error = error_type(status, method, url, body)
    error.args = args
    return error


_ERROR_TYPES: dict[int, type[ApiError]] = {
    400: ValidationError,
    401: AuthenticationError,
    403: AccessDeniedError,
    404: NotFoundError,
    429: RateLimitError,
}


def to_api_error(status: int, method: str, url: str, body: Any) -> ApiError:
    return _ERROR_TYPES.get(status, ApiError)(status, method, url, body)


def _read_messages(body: Any) -> dict[str, list[str]]:
    errors: dict[str, list[str]] = {}

    def visit(value: Any, path: str) -> None:
        if value is None:
            return
        if isinstance(value, list):
            for index, item in enumerate(value):
                visit(item, f"{path}[{index}]" if isinstance(item, (dict, list)) else path)
        elif isinstance(value, dict):
            for key, nested in value.items():
                visit(nested, f"{path}.{key}" if path else str(key))
        else:
            message = re.sub(r"^\['(.*)'\]$", r"\1", str(value))
            errors.setdefault(path or _GENERAL, []).append(message)

    visit(body, "")
    return errors


def _describe(body: Any) -> str:
    if body is None or body == "":
        return ""
    parts = [
        " ".join(messages) if field in (_GENERAL, "detail") else f"{field}: {' '.join(messages)}"
        for field, messages in _read_messages(body).items()
    ]
    return f": {'; '.join(parts)[:500]}"
