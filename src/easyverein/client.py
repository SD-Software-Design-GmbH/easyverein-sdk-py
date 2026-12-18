from __future__ import annotations

import builtins
import os
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, Any, Literal, NamedTuple, Self, get_args

import httpx

from ._fields import FieldSelection, to_query
from ._http import Files, Http
from .change_requests import ChangeRequests
from .errors import ApiError
from .ids import Reference, to_id
from .invoices import Invoices
from .key_store import KeyStore
from .members import Members
from .passes import Passes
from .types import FILTER_NAMES, RESTORABLE, ResourceName, RestorableResourceName

_PAGE_SIZE = 100
_CHANGES_OVERLAP = timedelta(minutes=10)
_BULK_SIZE = 100

BulkResourceName = Literal[
    "member",
    "contact-details",
    "invoice",
    "event",
    "booking",
    "lending",
    "participation",
    "participation-price-group",
    "application-form-element",
    "member-group-assignment",
    "member-custom-field-assignment",
    "contact-details-custom-field-assignment",
    "event-custom-field-assignment",
    "inventory-object-custom-field-assignment",
    "select-option",
]

Entry = dict[str, Any]
FileContent = bytes | bytearray | IO[bytes] | str | os.PathLike[str]


class Changes(NamedTuple):
    """The entries that changed, and the point in time to pass as `since` the next time."""

    entries: list[Any]
    next_since: datetime


class BulkError(Exception):
    """A bulk request stopped. `results` holds the entries that were already processed, in order.

    `failed_index` is the position of the first entry that was not processed. The cause is in `__cause__`.
    """

    def __init__(self, cause: BaseException, results: builtins.list[BulkResult], failed_index: int) -> None:
        super().__init__(f"The bulk request stopped at entry {failed_index}: {cause}")
        self.results = results
        self.failed_index = failed_index

    def __reduce__(self) -> tuple[Any, ...]:
        return _restore_bulk_error, (self.args, self.results, self.failed_index)


class BulkResult(NamedTuple):
    """The result for one entry of a bulk request, in the order of the entries.

    `status` is `201` or `200` if it worked, otherwise the status of the error, for example `400`. `data` is
    what the API answered for this entry, the error messages if it failed. `entry` is the entry that was sent.
    """

    status: int
    data: Any
    entry: Mapping[str, Any]


class Client:
    """Access to the easyVerein REST API.

    ```python
    with Client(key_store=key_file("easyverein.key")) as client:
        members = client.list("member", filters={"is_application": False})
    ```

    Every request waits when the rate limit is reached and raises an `ApiError` if the API reports an error.
    See https://docs.easyverein.com/api/.

    Pass `key_store` to renew the API key automatically, or `api_key` for a fixed key that stops working
    after 30 days.
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        key_store: KeyStore | None = None,
        timeout: float = 60.0,
        on_warning: Callable[[str], None] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._http = Http(api_key, key_store, timeout, on_warning, transport)
        self.members = Members(self)
        self.invoices = Invoices(self)
        self.change_requests = ChangeRequests(self)
        self.passes = Passes(self)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exception: object) -> None:
        self.close()

    def close(self) -> None:
        """Closes the connections. `with Client(...)` does this for you."""
        self._http.close()

    def get_api_key(self) -> str:
        """The current API key. Differs from the first one after a renewal."""
        return self._http.key.current()

    def list(
        self,
        resource: ResourceName,
        *,
        filters: Mapping[str, object] | None = None,
        fields: FieldSelection | None = None,
    ) -> list[Any]:
        """Loads all entries, over all pages.

        `fields` selects what is loaded. A dict selects fields of a related entry:
        `["id", {"contact_details": ["name"]}]`. Without it, relations are URLs.
        """
        return [*self.iterate(resource, filters=filters, fields=fields)]

    def iterate(
        self,
        resource: ResourceName,
        *,
        filters: Mapping[str, object] | None = None,
        fields: FieldSelection | None = None,
    ) -> Iterator[Any]:
        """Loads the entries page by page while you loop over them, for lists that are too long for `list`.

        Do not change or delete the entries inside the loop. If they no longer match the filters, the next
        page starts later and entries are skipped. Use `list` for that.
        """
        _check_filters(resource, filters)
        params = {**(filters or {}), "limit": _PAGE_SIZE, **_selection(fields)}
        page = self._http.json("GET", resource, params)
        while True:
            yield from page["results"]
            if not page.get("next"):
                return
            try:
                page = self._http.json("GET", page["next"])
            except ApiError as error:
                if error.status == 404:
                    return
                raise

    def count(self, resource: ResourceName, *, filters: Mapping[str, object] | None = None) -> int:
        """Counts the entries that match the filters, without loading them."""
        _check_filters(resource, filters)
        params = {**(filters or {}), "limit": 1, "show_count": True, "query": "{id}"}
        answer = self._http.json("GET", resource, params)
        count = answer.get("count") if isinstance(answer, dict) else None
        if not isinstance(count, int) or isinstance(count, bool):
            raise TypeError(f"{resource} does not report a count")
        return count

    def get(self, resource: ResourceName, entry: Reference, *, fields: FieldSelection | None = None) -> Any:
        """Loads one entry. `entry` is the entry, its id or its API URL."""
        return _entry(self._http.json("GET", f"{resource}/{to_id(entry, resource)}", _selection(fields)))

    def create(self, resource: ResourceName, data: Mapping[str, Any]) -> Any:
        """Creates an entry. For members and invoices, `members` and `invoices` are easier."""
        return _entry(self._http.json("POST", resource, body=dict(data)))

    def update(self, resource: ResourceName, entry: Reference, data: Mapping[str, Any]) -> Any:
        """Changes only the given fields of an entry."""
        return _entry(self._http.json("PATCH", f"{resource}/{to_id(entry, resource)}", body=dict(data)))

    def delete(self, resource: ResourceName, entry: Reference) -> None:
        """Deletes an entry. Where the endpoint has a wastebasket, `restore` brings it back."""
        self._http.send("DELETE", f"{resource}/{to_id(entry, resource)}")

    def restore(self, resource: RestorableResourceName, entry: Reference) -> None:
        """Brings an entry back from the wastebasket."""
        if resource not in RESTORABLE:
            raise ValueError(f"{resource} has no wastebasket")
        self._http.send("PATCH", f"wastebasket/{resource}/{to_id(entry, resource)}", body={})

    def changes(
        self,
        resource: ResourceName,
        since: datetime,
        *,
        filters: Mapping[str, object] | None = None,
        fields: FieldSelection | None = None,
    ) -> Changes:
        """Loads what was created or changed since a point in time. Pass `next_since` the next time.

        The runs overlap by ten minutes so that nothing is missed. An entry can therefore come twice, so
        update what you already have instead of adding it again. Each endpoint is separate: a new address
        changes `contact-details`, not `member`. Deleted entries are not included.
        See https://docs.easyverein.com/api/delta-sync.
        """
        started = datetime.now(UTC)
        entries = self.list(resource, filters={**(filters or {}), "updated_at__gte": since}, fields=fields)
        server_time = started + self._http.clock_offset
        return Changes(entries, server_time - _CHANGES_OVERLAP)

    def deleted(self, resource: RestorableResourceName, since: datetime) -> Changes:
        """Loads what was moved to the wastebasket since a point in time. Pass `next_since` the next time.

        Entries deleted for good no longer appear anywhere. To find those, compare all ids, see
        https://docs.easyverein.com/api/delta-sync#geloschte-eintrage.
        """
        if "updated_at__gte" not in FILTER_NAMES.get(resource, frozenset()):
            raise ValueError(
                f"{resource} cannot be filtered by time, so deleted entries cannot be told apart"
            )
        started = datetime.now(UTC)
        entries: builtins.list[Any] = []
        page = self._http.json(
            "GET", f"wastebasket/{resource}/", {"updated_at__gte": since, "limit": _PAGE_SIZE}
        )
        while True:
            entries.extend(page["results"])
            if not page.get("next"):
                break
            try:
                page = self._http.json("GET", page["next"])
            except ApiError as error:
                if error.status == 404:
                    break
                raise
        return Changes(entries, started + self._http.clock_offset - _CHANGES_OVERLAP)

    def bulk_create(
        self, resource: BulkResourceName, entries: Sequence[Mapping[str, Any]]
    ) -> builtins.list[BulkResult]:
        """Creates many entries with few requests, 100 per request.

        Each request counts once for the rate limit. The API does not create all or nothing: check
        `status` of each result, failed entries are not created.
        """
        return self._bulk("POST", resource, "bulk-create", entries)

    def bulk_update(
        self, resource: BulkResourceName, entries: Sequence[Mapping[str, Any]]
    ) -> builtins.list[BulkResult]:
        """Changes many entries with few requests, like `bulk_create`. Every entry needs its `id`."""
        if any(not entry.get("id") for entry in entries):
            raise ValueError("Every entry needs its id")
        return self._bulk("PATCH", resource, "bulk-update", entries)

    def me(self, *, fields: FieldSelection | None = None) -> Any:
        """Loads the member the token belongs to. Only works with a user token, not with an API key."""
        return _entry(self._http.json("GET", "member/me", _selection(fields)))

    def upload(
        self, resource: ResourceName, entry: Reference, field: str, file: FileContent, file_name: str
    ) -> Any:
        """Uploads a file into a field of an existing entry, for example `profile_picture` of a member.

        `file` is the content, an open binary file or the path of a file.
        """
        files: Files = {field: (file_name, _read(file))}
        return _entry(self._http.json("PATCH", f"{resource}/{to_id(entry, resource)}", files=files))

    def download(self, url: str) -> bytes:
        """Downloads the file behind a file field, for example `path` of an invoice."""
        if not url:
            raise ValueError("The entry has no file")
        return self._http.send("GET", url).content

    def _bulk(
        self, method: str, resource: str, action: str, entries: Sequence[Mapping[str, Any]]
    ) -> builtins.list[BulkResult]:
        if resource not in get_args(BulkResourceName):
            raise ValueError(f"{resource} has no bulk requests")
        results: builtins.list[BulkResult] = []
        path = f"{resource}/{action}"
        for start in range(0, len(entries), _BULK_SIZE):
            chunk = entries[start : start + _BULK_SIZE]
            try:
                try:
                    answer = self._http.json(method, path, body={"entries": [dict(entry) for entry in chunk]})
                except ApiError as error:
                    if not _is_bulk_answer(error.body, len(chunk)):
                        raise
                    answer = error.body
                if not _is_bulk_answer(answer, len(chunk)):
                    raise ValueError(f"{path} did not answer with one result per entry")
                results.extend(
                    BulkResult(result["status"], result.get("data"), entry)
                    for result, entry in zip(answer, chunk, strict=True)
                )
            except Exception as error:
                raise BulkError(error, results, start) from error
        return results

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, object] | None = None,
        json: Any = None,
    ) -> Any:
        """Sends any other request, for example `client.request("GET", "member/12/additional-info")`."""
        return self._http.json(method, path, params, json)


def _is_bulk_answer(answer: Any, length: int) -> bool:
    return (
        isinstance(answer, list)
        and len(answer) == length
        and all(
            isinstance(result, dict)
            and isinstance(result.get("status"), int)
            and not isinstance(result.get("status"), bool)
            for result in answer
        )
    )


def _restore_bulk_error(args: tuple[Any, ...], results: list[BulkResult], failed_index: int) -> BulkError:
    error = BulkError.__new__(BulkError)
    error.args = args
    error.results = results
    error.failed_index = failed_index
    return error


def _entry(answer: Any) -> Entry:
    if not isinstance(answer, dict):
        raise TypeError("The API did not answer with an entry")
    return answer


def _check_filters(resource: str, filters: Mapping[str, Any] | None) -> None:
    known = FILTER_NAMES.get(resource, frozenset())
    unknown = sorted(set(filters or {}) - known)
    if unknown:
        raise ValueError(
            f"{resource} has no filter {', '.join(unknown)}. The API would ignore it and return all entries."
        )


def _selection(fields: FieldSelection | None) -> dict[str, str]:
    return {"query": to_query(fields)} if fields is not None else {}


def _read(file: FileContent) -> bytes:
    if isinstance(file, (bytes, bytearray)):
        return bytes(file)
    if isinstance(file, (str, os.PathLike)):
        return Path(file).read_bytes()
    return file.read()
