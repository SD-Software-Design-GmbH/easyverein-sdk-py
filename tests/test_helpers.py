from __future__ import annotations

from typing import Any

import httpx
import pytest

from easyverein import ApiError, ValidationError

from .fake_api import URL_PREFIX, Answer, Call, FakeApi, page

TODAY = "2026-12-18"


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("easyverein.members._today", lambda: TODAY)


def test_creates_the_contact_first_and_links_it() -> None:
    api = FakeApi(lambda call, index: Answer(201, body={"id": 10 + index, **call.body}))

    member = api.client().members.create(
        {"first_name": "Erika", "family_name": "Muster"}, email_or_user_name="erika@example.org"
    )

    assert [(call.method, call.path) for call in api.calls] == [
        ("POST", "contact-details"),
        ("POST", "member"),
    ]
    assert api.calls[1].body == {"email_or_user_name": "erika@example.org", "contact_details": 10}
    assert member["id"] == 11


def test_removes_the_contact_when_the_member_is_rejected() -> None:
    api = FakeApi(
        lambda call, index: (
            Answer(201, body={"id": 10})
            if index == 0
            else Answer(400, body={"email_or_user_name": ["vergeben"]})
            if index == 1
            else Answer(204)
        )
    )

    with pytest.raises(ValidationError):
        api.client().members.create({"first_name": "Erika"}, email_or_user_name="erika@example.org")
    assert (api.calls[2].method, api.calls[2].path) == ("DELETE", "contact-details/10")


def test_keeps_the_contact_after_a_server_error_because_the_member_may_exist() -> None:
    api = FakeApi(lambda call, index: Answer(201, body={"id": 10}) if index == 0 else Answer(502, body={}))

    with pytest.raises(ApiError):
        api.client().members.create({"first_name": "Erika"}, email_or_user_name="erika@example.org")
    assert len(api.calls) == 2


def test_reports_the_original_error_when_the_contact_cannot_be_removed() -> None:
    api = FakeApi(
        lambda call, index: (
            Answer(201, body={"id": 10})
            if index == 0
            else Answer(400, body={"detail": "abgelehnt"})
            if index == 1
            else Answer(403, body={})
        )
    )

    with pytest.raises(ValidationError, match=r"abgelehnt \(contact-details 10 could not be removed\)"):
        api.client().members.create({"first_name": "Erika"}, email_or_user_name="erika@example.org")


def test_keeps_the_contact_when_it_is_unknown_whether_the_member_was_created() -> None:
    def handler(call: Call, index: int) -> Answer:
        if index == 1:
            raise httpx.ReadTimeout("no answer")
        return Answer(201, body={"id": 10})

    api = FakeApi(handler)

    with pytest.raises(httpx.ReadTimeout):
        api.client().members.create({"first_name": "Erika"}, email_or_user_name="erika@example.org")
    assert len(api.calls) == 2


def assignment(end: str | None, member: int = 1, group: int = 2) -> dict[str, Any]:
    return {
        "id": 5,
        "user_object": f"{URL_PREFIX}member/{member}/",
        "member_group": f"{URL_PREFIX}member-group/{group}/",
        "start": "2025-01-01",
        "end": end,
    }


def group_api(existing: list[dict[str, Any]]) -> FakeApi:
    return FakeApi(
        lambda call, index: page(existing) if call.method == "GET" else Answer(200, body={"id": 5})
    )


def test_creates_a_group_assignment() -> None:
    api = group_api([])

    api.client().members.add_to_group(1, 2, "2027-01-01")

    assert api.calls[0].params == {"user_object": "1", "member_group": "2", "limit": "100"}
    assert (api.calls[1].method, api.calls[1].body) == (
        "POST",
        {"user_object": 1, "member_group": 2, "start": "2027-01-01"},
    )


def test_leaves_a_current_member_as_it_is() -> None:
    api = group_api([assignment(None)])

    assert api.client().members.add_to_group(1, 2, "2027-01-01")["id"] == 5
    assert len(api.calls) == 1


@pytest.mark.parametrize(
    ("end", "expected"),
    [("2027-06-30", {"end": None}), (TODAY, {"end": None, "start": "2027-01-01"})],
)
def test_takes_back_a_leaving_and_restarts_after_it(end: str, expected: dict[str, Any]) -> None:
    api = group_api([assignment(end)])

    api.client().members.add_to_group(1, 2, "2027-01-01")

    assert (api.calls[1].method, api.calls[1].path, api.calls[1].body) == (
        "PATCH",
        "member-group-assignment/5",
        expected,
    )


def test_never_changes_the_assignment_of_somebody_else() -> None:
    api = group_api([assignment(None, member=9)])

    api.client().members.remove_from_group(1, 2, "2027-12-31")

    assert len(api.calls) == 1


def test_moves_an_end_date_only_to_an_earlier_day() -> None:
    later = group_api([assignment("2028-01-01")])
    later.client().members.remove_from_group(1, 2, "2027-12-31")
    earlier = group_api([assignment("2027-06-30")])
    earlier.client().members.remove_from_group(1, 2, "2027-12-31")

    assert later.calls[1].body == {"end": "2027-12-31"}
    assert len(earlier.calls) == 1


@pytest.mark.parametrize(
    ("value", "text", "existing", "method"),
    [
        ("XL", "XL", [], "POST"),
        (True, "True", [], "POST"),
        (3, "3", [{"id": 8, "user_object": 1, "custom_field": 4}], "PATCH"),
    ],
)
def test_sets_a_custom_field_whether_it_exists_or_not(
    value: Any, text: str, existing: list[dict[str, Any]], method: str
) -> None:
    api = FakeApi(lambda call, index: page(existing) if call.method == "GET" else Answer(200, body={"id": 8}))

    api.client().members.set_custom_field(1, 4, value)

    assert api.calls[1].method == method
    assert api.calls[1].body["value"] == text


def test_calculates_the_total_attaches_the_pdf_and_stays_a_draft() -> None:
    api = FakeApi(lambda call, index: Answer(201, body={"id": 77, "is_draft": True}))

    api.client().invoices.create(
        kind="revenue",
        contact=f"{URL_PREFIX}contact-details/3/",
        description="Beitrag 2027",
        items=[
            {"title": "Beitrag", "quantity": 1, "unit_price": 60},
            {"title": "Trikot", "quantity": 3, "unit_price": 19.99},
        ],
        pdf=b"%PDF-1.4",
    )

    assert [(call.method, call.path) for call in api.calls] == [
        ("POST", "invoice/create-invoice"),
        ("PATCH", "invoice/77"),
        ("GET", "invoice/77"),
    ]
    body = api.calls[0].body
    assert (body["related_address"], body["total_price"], body["is_draft"]) == (3, "119.97", True)
    assert body["invoice_items"][1] == {"title": "Trikot", "quantity": 3, "unit_price": 19.99}


@pytest.mark.parametrize(
    ("items", "total"),
    [
        ([{"title": "a", "quantity": 3, "unit_price": 0.1}], "0.30"),
        ([{"title": "a", "quantity": 1, "unit_price": 1.005}], "1.01"),
        ([{"title": "a", "quantity": 2, "unit_price": -5}], "-10.00"),
    ],
)
def test_rounds_the_total_like_a_cash_register(items: list[Any], total: str) -> None:
    api = FakeApi(lambda call, index: Answer(201, body={"id": 77}))

    api.client().invoices.create(kind="expense", contact=3, description="x", items=items)

    assert api.calls[0].body["total_price"] == total


def test_removes_the_draft_when_the_pdf_is_rejected() -> None:
    api = FakeApi(
        lambda call, index: (
            Answer(400, body={"path": ["Format"]}) if call.method == "PATCH" else Answer(201, body={"id": 77})
        )
    )

    with pytest.raises(ValidationError):
        api.client().invoices.create(
            kind="revenue",
            contact=3,
            description="x",
            items=[{"title": "a", "quantity": 1, "unit_price": 1}],
            pdf=b"x",
        )
    assert (api.calls[-1].method, api.calls[-1].path) == ("DELETE", "invoice/77")


def test_finishes_the_invoice_only_after_the_pdf_is_attached() -> None:
    api = FakeApi(lambda call, index: Answer(201, body={"id": 77}))

    api.client().invoices.create(
        kind="revenue",
        contact=3,
        description="x",
        items=[{"title": "a", "quantity": 1, "unit_price": 1}],
        pdf=b"x",
        finalize=True,
    )

    assert [(call.method, call.body) for call in api.calls[1:]] == [
        ("PATCH", None),
        ("PATCH", {"is_draft": False}),
    ]
