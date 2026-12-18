from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from easyverein import Client, KeyStore

URL_PREFIX = "https://easyverein.com/api/v3.0/"


@dataclass
class Call:
    method: str
    path: str
    params: dict[str, str]
    key: str
    body: Any
    content: bytes = b""


@dataclass
class Answer:
    status: int = 200
    body: Any = None
    headers: dict[str, str] = field(default_factory=dict)


Handler = Callable[[Call, int], Answer]


class FakeApi:
    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.calls: list[Call] = []
        self.transport = httpx.MockTransport(self._respond)

    def client(
        self, *, api_key: str | None = "key", key_store: KeyStore | None = None, **options: Any
    ) -> Client:
        return Client(
            api_key=None if key_store else api_key, key_store=key_store, transport=self.transport, **options
        )

    def _respond(self, request: httpx.Request) -> httpx.Response:
        content = request.read()
        is_json = request.headers.get("Content-Type") == "application/json"
        call = Call(
            method=request.method,
            path=request.url.path.removeprefix("/api/v3.0/").removeprefix("/"),
            params=dict(request.url.params),
            key=request.headers.get("Authorization", "").removeprefix("Bearer "),
            body=json.loads(content) if is_json and content else None,
            content=content,
        )
        self.calls.append(call)
        answer = self.handler(call, len(self.calls) - 1)
        body = b"" if answer.body is None else json.dumps(answer.body).encode()
        return httpx.Response(answer.status, content=body, headers=answer.headers)


def page(results: list[dict[str, Any]], next_url: str | None = None, **extra: Any) -> Answer:
    return Answer(body={"next": next_url, "results": results, **extra})
