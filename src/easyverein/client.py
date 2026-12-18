from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, Any, NamedTuple

import httpx

from ._fields import FieldSelection, to_query
from ._generated.resources import FILTER_NAMES, RESTORABLE, ResourceName
from ._http import Files, Http, ParameterValue
from .errors import ApiError
from .ids import Reference, to_id
from .invoices import Invoices
from .key_store import KeyStore
from .members import Members

_PAGE_SIZE = 100
_CHANGES_OVERLAP = timedelta(minutes=10)

Entry = dict[str, Any]
FileContent = bytes | IO[bytes] | os.PathLike[str]


class Changes(NamedTuple):
    entries: list[Entry]
    next_since: datetime


class Client:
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

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *_exception: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    @property
    def api_key(self) -> str:
        return self._http.key.current()

    def list(
        self,
        resource: ResourceName,
        *,
        filters: Mapping[str, ParameterValue] | None = None,
        fields: FieldSelection | None = None,
    ) -> list[Entry]:
        return [*self.iterate(resource, filters=filters, fields=fields)]

    def iterate(
        self,
        resource: ResourceName,
        *,
        filters: Mapping[str, ParameterValue] | None = None,
        fields: FieldSelection | None = None,
    ) -> Iterator[Entry]:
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

    def count(self, resource: ResourceName, *, filters: Mapping[str, ParameterValue] | None = None) -> int:
        _check_filters(resource, filters)
        params = {**(filters or {}), "limit": 1, "show_count": True, "query": "{id}"}
        answer = self._http.json("GET", resource, params)
        count = answer.get("count") if isinstance(answer, dict) else None
        if not isinstance(count, int) or isinstance(count, bool):
            raise TypeError(f"{resource} does not report a count")
        return count

    def get(self, resource: ResourceName, entry: Reference, *, fields: FieldSelection | None = None) -> Entry:
        return _entry(self._http.json("GET", f"{resource}/{to_id(entry, resource)}", _selection(fields)))

    def create(self, resource: ResourceName, data: Mapping[str, Any]) -> Entry:
        return _entry(self._http.json("POST", resource, body=dict(data)))

    def update(self, resource: ResourceName, entry: Reference, data: Mapping[str, Any]) -> Entry:
        return _entry(self._http.json("PATCH", f"{resource}/{to_id(entry, resource)}", body=dict(data)))

    def delete(self, resource: ResourceName, entry: Reference) -> None:
        self._http.send("DELETE", f"{resource}/{to_id(entry, resource)}")

    def restore(self, resource: ResourceName, entry: Reference) -> None:
        if resource not in RESTORABLE:
            raise ValueError(f"{resource} has no wastebasket")
        self._http.send("PATCH", f"wastebasket/{resource}/{to_id(entry, resource)}", body={})

    def changes(
        self,
        resource: ResourceName,
        since: datetime,
        *,
        filters: Mapping[str, ParameterValue] | None = None,
        fields: FieldSelection | None = None,
    ) -> Changes:
        started = datetime.now(UTC)
        entries = self.list(resource, filters={**(filters or {}), "updated_at__gte": since}, fields=fields)
        server_time = started + self._http.clock_offset
        return Changes(entries, server_time - _CHANGES_OVERLAP)

    def upload(
        self, resource: ResourceName, entry: Reference, field: str, file: FileContent, file_name: str
    ) -> Entry:
        files: Files = {field: (file_name, _read(file))}
        return _entry(self._http.json("PATCH", f"{resource}/{to_id(entry, resource)}", files=files))

    def download(self, url: str) -> bytes:
        if not url:
            raise ValueError("The entry has no file")
        return self._http.send("GET", url).content

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, ParameterValue] | None = None,
        json: Any = None,
    ) -> Any:
        return self._http.json(method, path, params, json)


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
    if isinstance(file, bytes):
        return file
    if isinstance(file, os.PathLike):
        return Path(file).read_bytes()
    return file.read()
