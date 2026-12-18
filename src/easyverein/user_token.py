from __future__ import annotations

from typing import Any

import httpx

from ._http import to_json, to_url
from .errors import to_api_error

_TIMEOUT_SECONDS = 60


class TwoFactorRequiredError(Exception):
    """The member has two-factor sign-in. Ask for the code and call `get_user_token` again with it."""

    def __init__(self, two_factor_type: Any) -> None:
        super().__init__("The member has two-factor sign-in. Call get_user_token again with two_factor_code.")
        self.type = two_factor_type

    def __reduce__(self) -> tuple[Any, ...]:
        return type(self), (self.type,)


def get_user_token(
    *,
    club: str,
    username: str,
    password: str,
    two_factor_code: str | int | None = None,
    transport: httpx.BaseTransport | None = None,
) -> str:
    """Signs a member in and returns a user token, valid for 30 days.

    `club` is the short name of the club, `username` what the member enters to sign in, usually the email
    address. Store the token like an API key, for example with `key_file`, and never store the password.
    With a user token, the client may do exactly what the member may do in easyVerein.
    See https://docs.easyverein.com/api/authentication#benutzer-token.
    """
    if not club.strip() or not username.strip() or not password:
        raise ValueError("club, username and password are required")
    body: dict[str, str] = {"username": f"{club.strip()}_{username.strip()}", "password": password}
    code = str(two_factor_code if two_factor_code is not None else "").strip()
    if code:
        body["two_fa"] = code
    url = to_url("get-token")
    with httpx.Client(timeout=_TIMEOUT_SECONDS, transport=transport, follow_redirects=False) as client:
        response = client.post(
            url,
            content=to_json(body),
            headers={"Accept": "application/json", "Content-Type": "application/json"},
        )
    try:
        answer = response.json()
    except ValueError:
        answer = response.text
    if isinstance(answer, dict) and answer.get("needs_two_fa"):
        raise TwoFactorRequiredError(answer.get("two_fa_type"))
    if response.is_error or 300 <= response.status_code < 400:
        raise to_api_error(response.status_code, "POST", str(url), answer)
    token = answer.get("token") if isinstance(answer, dict) else None
    if not isinstance(token, str):
        raise ValueError("The answer contains no token")
    return token
