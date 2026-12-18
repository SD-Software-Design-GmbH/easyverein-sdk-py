from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, unquote

import httpx

from ._fields import FieldSelection, to_query
from ._http import to_url
from .errors import ApiError, to_api_error

if TYPE_CHECKING:
    from .client import Client

_VERIFY_LINK = re.compile(r"/passes/verify/([^/?#\s]+)/?(?:[?#].*)?")
_TOKEN = re.compile(r"[^/?#\s]+")
_TIMEOUT_SECONDS = 30


class Passes:
    """Checks wallet passes of members, as `client.passes`."""

    def __init__(self, client: Client) -> None:
        self._client = client

    def verify(self, scan: str, *, fields: FieldSelection | None = None) -> Any:
        """Checks a pass. `scan` is what a scanner read from the QR code: the verification link or its token.

        As an admin of the club, the result holds `pass`, and `fields` such as `["id", "member"]` select its
        fields. See https://docs.easyverein.com/api/wallet-passes.
        """
        try:
            params = {"query": to_query(fields)} if fields is not None else None
            return self._client.request("GET", _verify_path(scan), params=params)
        except ApiError as error:
            if error.status == 404:
                return {"valid": False, "card": None}
            raise


def verify_pass(scan: str, *, transport: httpx.BaseTransport | None = None) -> Any:
    """Checks a pass without an API key, for public scanners. The result never contains `pass`."""
    url = to_url(_verify_path(scan))
    with httpx.Client(timeout=_TIMEOUT_SECONDS, transport=transport, follow_redirects=False) as client:
        response = client.get(url, headers={"Accept": "application/json"})
    if response.status_code == 404:
        return {"valid": False, "card": None}
    try:
        body = response.json()
    except ValueError:
        body = response.text
    if response.is_error:
        raise to_api_error(response.status_code, "GET", str(url), body)
    return body


def _verify_path(scan: str) -> str:
    text = scan.strip()
    link = _VERIFY_LINK.search(text)
    token = link.group(1) if link else (text if _TOKEN.fullmatch(text) else None)
    if not token:
        raise ValueError("This is neither a verification link nor its token")
    return f"pass/verify/{quote(unquote(token), safe='')}/"
