from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from easyverein import (
    AccessDeniedError,
    ApiError,
    AuthenticationError,
    NotFoundError,
    RateLimitError,
    ValidationError,
    to_id,
)
from easyverein._fields import to_query

from .fake_api import URL_PREFIX, Answer, Call, FakeApi, page


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waits: list[float] = []
    monkeypatch.setattr("easyverein._http.time.sleep", waits.append)
    return waits


def test_loads_all_pages_and_sends_filters_and_fields() -> None:
    api = FakeApi(
        lambda _call, index: (
            page([{"id": 1}], f"{URL_PREFIX}member?page=2") if index == 0 else page([{"id": 2}])
        )
    )

    members = api.client().list(
        "member",
        filters={
            "id__in": [1, 2],
            "is_application": False,
            "created_at__gte": datetime(1970, 1, 1, tzinfo=UTC),
        },
        fields=["id", {"contact_details": ["name"]}],
    )

    assert members == [{"id": 1}, {"id": 2}]
    assert api.calls[0].params == {
        "id__in": "1,2",
        "is_application": "false",
        "created_at__gte": "1970-01-01T00:00:00.000Z",
        "limit": "100",
        "query": "{id,contact_details{name}}",
    }
    assert api.calls[1].params == {"page": "2"}


def test_stops_loading_pages_when_the_loop_ends() -> None:
    api = FakeApi(lambda _call, _index: page([{"id": 1}], f"{URL_PREFIX}member?page=2"))

    for member in api.client().iterate("member"):
        assert member["id"] == 1
        break

    assert len(api.calls) == 1


def test_ends_when_the_last_page_disappears_while_loading() -> None:
    api = FakeApi(
        lambda _call, index: page([{"id": 1}], f"{URL_PREFIX}member?page=2") if index == 0 else Answer(404)
    )

    assert api.client().list("member") == [{"id": 1}]


@pytest.mark.parametrize("email", ["", None, []])
def test_refuses_an_empty_filter_value_which_the_api_would_ignore(email: Any) -> None:
    api = FakeApi(lambda _call, _index: page([]))

    with pytest.raises(ValueError, match="email is empty"):
        api.client().list("member", filters={"email": email})
    assert api.calls == []


def test_refuses_a_filter_that_the_endpoint_does_not_know() -> None:
    api = FakeApi(lambda _call, _index: page([]))

    with pytest.raises(ValueError, match="member has no filter email_or_user_name"):
        api.client().list("member", filters={"email_or_user_name": "erika"})
    assert api.calls == []


def test_counts_without_loading_the_entries() -> None:
    api = FakeApi(lambda _call, _index: page([{"id": 1}], count=42))

    assert api.client().count("member", filters={"is_application": True}) == 42
    assert api.calls[0].params == {
        "is_application": "true",
        "limit": "1",
        "show_count": "true",
        "query": "{id}",
    }


def test_refuses_to_count_without_a_count() -> None:
    api = FakeApi(lambda _call, _index: page([]))

    with pytest.raises(TypeError, match="member does not report a count"):
        api.client().count("member")


def test_sends_the_key_only_to_easyverein() -> None:
    api = FakeApi(lambda _call, _index: page([]))
    client = api.client()

    for url in ["https://example.org/api/v3.0/member", "//example.org/x", "http://easyverein.com/api/v3.0/"]:
        with pytest.raises(ValueError, match="only sent to https://easyverein.com"):
            client.request("GET", url)
    assert api.calls == []


def test_waits_as_long_as_the_api_asks_for(no_waiting: list[float]) -> None:
    api = FakeApi(
        lambda _call, index: Answer(429, headers={"Retry-After": "13"}) if index == 0 else page([{"id": 1}])
    )

    assert api.client().list("member") == [{"id": 1}]
    assert no_waiting == [13.0]


def test_gives_up_when_waiting_does_not_help(no_waiting: list[float]) -> None:
    api = FakeApi(lambda _call, _index: Answer(429, body={"detail": "Throttled"}))

    with pytest.raises(RateLimitError, match="Throttled"):
        api.client().list("member")
    assert len(no_waiting) == 4


def test_uses_patch_in_the_wastebasket_to_restore_an_entry() -> None:
    api = FakeApi(lambda _call, _index: Answer())

    api.client().restore("member", f"{URL_PREFIX}member/12/")

    assert (api.calls[0].method, api.calls[0].path, api.calls[0].body) == (
        "PATCH",
        "wastebasket/member/12",
        {},
    )


def test_uploads_a_file_as_form_field() -> None:
    api = FakeApi(lambda _call, _index: Answer(body={"id": 5}))

    api.client().upload("invoice", 5, "path", b"%PDF-1.4", "rechnung.pdf")

    call = api.calls[0]
    assert (call.method, call.path) == ("PATCH", "invoice/5")
    assert b'name="path"; filename="rechnung.pdf"' in call.content
    assert b"%PDF-1.4" in call.content


def test_explains_an_entry_without_a_file_and_an_answer_that_is_not_json() -> None:
    api = FakeApi(lambda _call, _index: Answer())
    client = api.client()
    api.transport.handler = lambda _request: httpx.Response(200, content=b"<html>")

    with pytest.raises(ValueError, match="The entry has no file"):
        client.download("")
    with pytest.raises(ValueError, match="did not answer with JSON"):
        client.get("member", 1)


@pytest.mark.parametrize(
    ("status", "error_type"),
    [
        (400, ValidationError),
        (401, AuthenticationError),
        (403, AccessDeniedError),
        (404, NotFoundError),
        (500, ApiError),
    ],
)
def test_maps_status_codes_to_error_types(status: int, error_type: type[ApiError]) -> None:
    api = FakeApi(lambda _call, _index: Answer(status, body={"detail": "Nope"}))

    with pytest.raises(error_type, match="GET /api/v3.0/member/3 failed with .*: Nope") as caught:
        api.client().get("member", 3)
    assert type(caught.value) is error_type


def test_explains_rejected_fields() -> None:
    body = {"name": ["Dieses Feld ist erforderlich."], "items": [{"title": ["Zu lang."]}]}
    api = FakeApi(lambda _call, _index: Answer(400, body=body))

    with pytest.raises(ValidationError) as caught:
        api.client().create("task", {"name": ""})
    assert caught.value.field_errors == {
        "name": ["Dieses Feld ist erforderlich."],
        "items[0].title": ["Zu lang."],
    }
    assert "name: Dieses Feld ist erforderlich." in str(caught.value)


def test_keeps_messages_without_a_field() -> None:
    api = FakeApi(lambda _call, _index: Answer(400, body=["['Es existiert bereits eine Querverbindung.']"]))

    with pytest.raises(ValidationError, match=r"400: Es existiert bereits eine Querverbindung\.$") as caught:
        api.client().create("member-group-assignment", {"user_object": 1, "member_group": 2})
    assert caught.value.field_errors == {}


def test_reports_the_changes_since_a_point_in_time_with_overlap() -> None:
    server_date = "Fri, 18 Dec 2026 12:00:00 GMT"
    api = FakeApi(
        lambda _call, _index: Answer(body={"next": None, "results": []}, headers={"Date": server_date})
    )

    since = datetime(2026, 12, 1, tzinfo=UTC)
    changes = api.client().changes("member", since)

    assert api.calls[0].params["updated_at__gte"] == "2026-12-01T00:00:00.000Z"
    assert changes.entries == []
    assert abs((changes.next_since - datetime(2026, 12, 18, 11, 50, tzinfo=UTC)).total_seconds()) < 5


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        (12, 12),
        ("12", 12),
        ({"id": 12}, 12),
        (f"{URL_PREFIX}member/12/", 12),
        ("https://easyverein.com/api/v3.0/wastebasket/member/12", 12),
    ],
)
def test_reads_ids_from_references(reference: Any, expected: int) -> None:
    assert to_id(reference, "member") == expected


@pytest.mark.parametrize(
    "reference", [0, -1, "", "abc", True, {"name": "x"}, "https://example.org/api/v3.0/member/1"]
)
def test_refuses_what_is_not_an_id(reference: Any) -> None:
    with pytest.raises(ValueError, match="neither an id nor the URL"):
        to_id(reference)


def test_refuses_the_url_of_another_endpoint() -> None:
    with pytest.raises(ValueError, match="entry of contact-details, not of member"):
        to_id(f"{URL_PREFIX}contact-details/3/", "member")


def test_builds_the_field_selection() -> None:
    assert (
        to_query(["id", {"contact_details": ["name", {"member": ["id"]}]}])
        == "{id,contact_details{name,member{id}}}"
    )
    invalid_selections: list[Any] = [[], "id", ["id,name"], [{"contact details": ["x"]}]]
    for invalid in invalid_selections:
        with pytest.raises(ValueError):
            to_query(invalid)


def test_sends_json_and_the_bearer_key() -> None:
    def handler(call: Call, _index: int) -> Answer:
        return Answer(201, body={"id": 7, **call.body})

    api = FakeApi(handler)
    created = api.client(api_key=" key \n").create("task", {"name": "Halle buchen"})

    assert created == {"id": 7, "name": "Halle buchen"}
    assert (api.calls[0].method, api.calls[0].path, api.calls[0].key) == ("POST", "task", "key")


def test_follows_redirects_only_within_easyverein() -> None:
    def handler(call: Call, index: int) -> Answer:
        if call.path == "app/file":
            return Answer(301, headers={"Location": "/app/file/?category=invoice&path=x.pdf"})
        if call.path == "app/file/":
            return Answer(body={"pdf": True})
        return Answer(302, headers={"Location": "https://example.org/steal"})

    api = FakeApi(handler)
    client = api.client()

    assert client.download("https://easyverein.com/app/file?category=invoice&path=x.pdf") == b'{"pdf": true}'
    assert api.calls[1].params == {"category": "invoice", "path": "x.pdf"}
    with pytest.raises(ValueError, match="only sent to https://easyverein.com"):
        client.download("https://easyverein.com/app/other")
    assert all(call.path != "steal" for call in api.calls)
