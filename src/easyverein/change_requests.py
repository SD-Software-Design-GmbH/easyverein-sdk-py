from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from .ids import to_id

if TYPE_CHECKING:
    from .client import Client

ChangeRequestResource = Literal[
    "contact-details-change-request", "member-custom-field-assignment-change-request"
]
_RESOURCES: tuple[ChangeRequestResource, ...] = (
    "contact-details-change-request",
    "member-custom-field-assignment-change-request",
)
_URL_RESOURCE = re.compile(r"/api/[^/]+/([a-z-]+-change-request)/[0-9]+/?$")


class ChangeRequests:
    """Change requests of members that an admin accepts or denies, as `client.change_requests`.

    See https://docs.easyverein.com/api/change-requests.
    """

    def __init__(self, client: Client) -> None:
        self._client = client

    def list(
        self, *, since: datetime | None = None, resource: ChangeRequestResource | None = None
    ) -> list[dict[str, Any]]:
        """Loads the open change requests for bank details and custom fields.

        Each one has `resource`, the endpoint it belongs to. With `since`, only those created since then.
        `resource` loads only one kind, for admin roles that may see only contacts or only members.
        """
        requests: list[dict[str, Any]] = []
        for kind in _RESOURCES:
            if resource is not None and kind != resource:
                continue
            params: dict[str, object] = {"limit": 100}
            if since is not None:
                params["created_at__gte"] = since
            page = self._client.request("GET", kind, params=params)
            while True:
                requests.extend({**entry, "resource": kind} for entry in page["results"])
                if not page.get("next"):
                    break
                page = self._client.request("GET", page["next"])
        return requests

    def accept(self, request: Mapping[str, Any] | str) -> None:
        """Accepts a change request. easyVerein takes over the value and deletes the request."""
        self._client.request("GET", f"{_path(request)}/accept/")

    def deny(self, request: Mapping[str, Any] | str) -> None:
        """Denies a change request."""
        self._client.request("GET", f"{_path(request)}/deny/")


def _path(request: Mapping[str, Any] | str) -> str:
    if isinstance(request, str):
        match = _URL_RESOURCE.search(request)
        resource = match.group(1) if match else None
    else:
        resource = request.get("resource")
    if resource not in _RESOURCES:
        raise ValueError("Pass a change request from list() or its API URL")
    return f"{resource}/{to_id(request, resource)}"
