from __future__ import annotations

import copy
import pickle
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from easyverein import ApiError, ValidationError, key_file
from easyverein.types import Member, MemberFilter

from .fake_api import Answer, FakeApi, page

EXPIRING = {"token_refresh_needed": "True"}


class HangingStore:
    def __init__(self) -> None:
        self.release = threading.Event()

    def load(self) -> str:
        return "old"

    def update(self, exchange: Callable[[str], str]) -> None:
        self.release.wait(10)


def test_does_not_hold_back_an_answer_when_the_key_store_hangs() -> None:
    store = HangingStore()
    api = FakeApi(lambda call, index: Answer(body={"next": None, "results": [{"id": 1}]}, headers=EXPIRING))
    client = api.client(key_store=store, timeout=0.2)

    started = time.monotonic()
    first = client.list("member")
    second = client.list("task")

    assert first == second == [{"id": 1}]
    assert time.monotonic() - started < 2
    store.release.set()


def test_does_not_hold_back_an_answer_when_a_lock_file_is_left_behind(tmp_path: Path) -> None:
    key = tmp_path / "my.key"
    key.write_text("old")
    tmp_path.joinpath("my.key.lock").write_text("")
    api = FakeApi(lambda call, index: Answer(body={"next": None, "results": []}, headers=EXPIRING))

    started = time.monotonic()
    api.client(key_store=key_file(key), timeout=0.2).list("member")

    assert time.monotonic() - started < 2


@pytest.mark.parametrize("make", [pickle.loads, copy.copy, copy.deepcopy])
def test_errors_survive_other_processes_and_copies(make: Any) -> None:
    api = FakeApi(lambda call, index: Answer(400, body={"name": ["fehlt"]}))
    with pytest.raises(ValidationError) as caught:
        api.client().create("task", {})
    error = caught.value

    restored = make(pickle.dumps(error)) if make is pickle.loads else make(error)

    assert type(restored) is ValidationError
    assert (restored.status, restored.field_errors, str(restored)) == (400, {"name": ["fehlt"]}, str(error))


def test_sends_dates_and_decimals_in_the_body() -> None:
    api = FakeApi(lambda call, index: Answer(200, body={"id": 1}))

    api.client().update(
        "member",
        1,
        {
            "join_date": date(2027, 1, 1),
            "updated": datetime(2027, 1, 1, 12, tzinfo=UTC),
            "amount": Decimal("1.50"),
        },
    )

    assert api.calls[0].body == {
        "join_date": "2027-01-01",
        "updated": "2027-01-01T12:00:00.000Z",
        "amount": "1.50",
    }


def test_invoice_items_may_use_decimals() -> None:
    api = FakeApi(lambda call, index: Answer(201, body={"id": 77}))

    api.client().invoices.create(
        kind="expense",
        contact=3,
        description="x",
        items=[{"title": "t", "quantity": Decimal("2"), "unit_price": Decimal("1.50")}],
    )

    assert api.calls[0].body["invoice_items"] == [{"title": "t", "quantity": "2", "unit_price": "1.50"}]
    assert api.calls[0].body["total_price"] == "3.00"


def test_creates_no_contact_when_the_member_data_cannot_be_sent() -> None:
    api = FakeApi(lambda call, index: Answer(201, body={"id": 10}))

    with pytest.raises(TypeError, match="cannot be sent"):
        api.client().members.create(
            {"first_name": "Erika"}, email_or_user_name="e@example.org", note=object()
        )
    assert api.calls == []


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (range(1, 4), "1,2,3"),
        (deque([1, 2]), "1,2"),
        ({3: None}.keys(), "3"),
        ((number for number in (4, 5)), "4,5"),
        ([True, False], "true,false"),
        (5.0, "5"),
    ],
)
def test_sends_every_kind_of_sequence_as_list(value: Any, text: str) -> None:
    api = FakeApi(lambda call, index: page([]))

    api.client().list("member", filters={"id__in": value})

    assert api.calls[0].params["id__in"] == text


@pytest.mark.parametrize("value", [[None, 1], [""], object()])
def test_refuses_values_that_cannot_be_a_filter(value: Any) -> None:
    api = FakeApi(lambda call, index: page([]))

    with pytest.raises((ValueError, TypeError)):
        api.client().list("member", filters={"id__in": value})
    assert api.calls == []


def redirect(location: str | None, status: int = 302) -> Answer:
    return Answer(status, headers={"Location": location} if location else {})


@pytest.mark.parametrize(
    "answer",
    [redirect(None), redirect(None, 304), redirect("https://easyverein.com/api/v3.0/member/1")],
)
def test_reports_redirects_that_lead_nowhere(answer: Answer) -> None:
    api = FakeApi(lambda call, index: answer)

    with pytest.raises(ApiError):
        api.client().download("https://easyverein.com/api/v3.0/member/1")
    assert len(api.calls) <= 6


def test_reports_a_redirect_after_a_change_instead_of_success() -> None:
    api = FakeApi(lambda call, index: redirect("https://easyverein.com/app/"))

    with pytest.raises(ApiError, match="DELETE"):
        api.client().delete("member", 1)


@pytest.mark.parametrize("url", ["https://user:pw@easyverein.com/x", "https://evil.com\\@easyverein.com/x"])
def test_refuses_urls_with_credentials(url: str) -> None:
    api = FakeApi(lambda call, index: page([]))

    with pytest.raises(ValueError, match="only sent to"):
        api.client().request("GET", url)
    assert api.calls == []


@pytest.mark.parametrize(("header", "expected"), [("-5", 0.0), ("nan", 60.0), ("inf", 60.0), ("1e9", 300.0)])
def test_keeps_waiting_times_within_reason(
    monkeypatch: pytest.MonkeyPatch, header: str, expected: float
) -> None:
    waits: list[float] = []
    monkeypatch.setattr("easyverein._http.time.sleep", waits.append)
    api = FakeApi(
        lambda call, index: Answer(429, headers={"Retry-After": header}) if index == 0 else page([])
    )

    api.client().list("member")

    assert waits == [expected]


def test_accepts_a_server_time_without_zone() -> None:
    api = FakeApi(
        lambda call, index: Answer(
            body={"next": None, "results": []}, headers={"Date": "18 Dec 2026 10:00:00"}
        )
    )

    assert api.client().list("member") == []


def test_reads_a_key_file_written_by_a_windows_editor(tmp_path: Path) -> None:
    key = tmp_path / "my.key"
    key.write_bytes("\ufeffkey\r\n".encode())
    api = FakeApi(lambda call, index: page([]))

    api.client(key_store=key_file(key)).list("member")

    assert api.calls[0].key == "key"


def test_uploads_a_file_given_by_its_path(tmp_path: Path) -> None:
    picture = tmp_path / "bild.png"
    picture.write_bytes(b"PNG")
    api = FakeApi(lambda call, index: Answer(body={"id": 1}))

    api.client().upload("member", 1, "profile_picture", str(picture), "bild.png")
    api.client().upload("member", 1, "profile_picture", bytearray(b"PNG"), "bild.png")

    assert all(b"PNG" in call.content for call in api.calls)


def test_types_from_the_openapi_document_fit_the_client() -> None:
    api = FakeApi(
        lambda call, index: (
            Answer(body={"id": 1, "join_date": None}) if call.method == "GET" and index == 1 else page([])
        )
    )
    client = api.client()
    filters: MemberFilter = {"is_application": False}

    client.list("member", filters=filters)
    member: Member = client.get("member", 1)

    assert member["join_date"] is None


def test_never_shows_an_entry_without_id_in_an_error() -> None:
    api = FakeApi(lambda call, index: page([]))

    with pytest.raises(ValueError, match="^The entry has no id$"):
        api.client().get("member", {"name": "Erika", "iban": "DE00"})


def test_warns_only_once_about_a_fixed_key(recwarn: pytest.WarningsRecorder) -> None:
    api = FakeApi(lambda call, index: Answer(body={"next": None, "results": []}, headers=EXPIRING))
    client = api.client()

    client.list("member")
    client.list("member")

    assert len(recwarn) == 1
