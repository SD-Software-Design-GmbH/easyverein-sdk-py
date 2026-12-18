from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from easyverein import (
    AuthenticationError,
    TwoFactorRequired,
    ValidationError,
    get_user_token,
    verify_pass,
)

from .fake_api import URL_PREFIX, Answer, Call, FakeApi, page

SIGN_IN = {"club": "TSV1", "username": "max", "password": "secret"}


def test_signs_in_without_a_key_and_returns_the_token() -> None:
    api = FakeApi(lambda call, index: Answer(body={"token": "user-token", "expires_in": 2592000}))

    token = get_user_token(
        club="TSV1 ", username=" max@example.org", password="secret", transport=api.transport
    )

    assert token == "user-token"
    call = api.calls[0]
    assert (call.method, call.path, call.key) == ("POST", "get-token", "")
    assert call.body == {"username": "TSV1_max@example.org", "password": "secret"}


def test_asks_for_the_two_factor_code_and_sends_it() -> None:
    def handler(call: Call, index: int) -> Answer:
        if call.body.get("two_fa"):
            return Answer(body={"token": "user-token"})
        return Answer(body={"needs_two_fa": True, "two_fa_type": "totp"})

    api = FakeApi(handler)

    with pytest.raises(TwoFactorRequired) as caught:
        get_user_token(**SIGN_IN, transport=api.transport)
    assert caught.value.type == "totp"
    assert get_user_token(**SIGN_IN, two_factor_code=" 123456 ", transport=api.transport) == "user-token"
    assert api.calls[1].body["two_fa"] == "123456"


def test_reports_a_wrong_password_without_showing_it() -> None:
    api = FakeApi(lambda call, index: Answer(401, body={"detail": "Ungültige Anmeldedaten."}))

    with pytest.raises(AuthenticationError) as caught:
        get_user_token(**SIGN_IN, transport=api.transport)
    assert "secret" not in str(caught.value) and "secret" not in repr(caught.value.body)


def test_loads_the_own_member_with_a_user_token() -> None:
    api = FakeApi(lambda call, index: Answer(body={"id": 7}))

    assert api.client().me(fields=["id"]) == {"id": 7}
    assert (api.calls[0].path, api.calls[0].params) == ("member/me", {"query": "{id}"})


def bulk_handler(call: Call, index: int) -> Answer:
    results = [
        {"status": 400, "data": ["Feld: family_name"]}
        if position == 1
        else {"status": 201, "data": {"success": True}}
        for position, _ in enumerate(call.body["entries"])
    ]
    return Answer(400 if any(result["status"] == 400 for result in results) else 201, body=results)


def test_sends_100_entries_per_request_and_reports_each_result_in_order() -> None:
    api = FakeApi(bulk_handler)
    entries = [{"first_name": f"ZZ {index}", "family_name": "Test"} for index in range(150)]

    results = api.client().bulk_create("contact-details", entries)

    assert [(call.method, call.path, len(call.body["entries"])) for call in api.calls] == [
        ("POST", "contact-details/bulk-create", 100),
        ("POST", "contact-details/bulk-create", 50),
    ]
    assert len(results) == 150
    assert (results[1].status, results[1].data, results[1].entry) == (400, ["Feld: family_name"], entries[1])
    assert results[101].status == 400
    assert sum(result.status == 201 for result in results) == 148


def test_needs_the_id_of_every_entry_to_change() -> None:
    api = FakeApi(bulk_handler)

    with pytest.raises(ValueError, match="needs its id"):
        api.client().bulk_update("member", [{"join_date": "2027-01-01"}])
    assert api.calls == []


def test_reports_an_error_of_the_whole_bulk_request() -> None:
    api = FakeApi(lambda call, index: Answer(400, body={"detail": "kaputt"}))

    with pytest.raises(ValidationError):
        api.client().bulk_create("contact-details", [{"first_name": "a", "family_name": "b"}])


def test_refuses_endpoints_without_bulk_requests() -> None:
    with pytest.raises(ValueError, match="task has no bulk requests"):
        FakeApi(bulk_handler).client().bulk_create("task", [])  # type: ignore[arg-type]


def test_reads_the_wastebasket_since_a_point_in_time_over_all_pages() -> None:
    api = FakeApi(
        lambda call, index: (
            page([{"id": 1}], f"{URL_PREFIX}wastebasket/member/?page=2") if index == 0 else page([{"id": 2}])
        )
    )

    deleted = api.client().deleted("member", datetime(2026, 12, 1, tzinfo=UTC))

    assert deleted.entries == [{"id": 1}, {"id": 2}]
    assert api.calls[0].path == "wastebasket/member/"
    assert api.calls[0].params == {"updated_at__gte": "2026-12-01T00:00:00.000Z", "limit": "100"}


def test_lists_both_kinds_of_change_requests_and_accepts_or_denies_them() -> None:
    def handler(call: Call, index: int) -> Answer:
        if call.path == "contact-details-change-request":
            return page([{"id": 1, "field_name": "iban"}])
        if call.path == "member-custom-field-assignment-change-request":
            return page([{"id": 2}])
        return Answer()

    api = FakeApi(handler)
    client = api.client()

    requests = client.change_requests.list(since=datetime(2026, 12, 1, tzinfo=UTC))
    client.change_requests.accept(requests[0])
    client.change_requests.deny(f"{URL_PREFIX}member-custom-field-assignment-change-request/2/")

    assert [(request["resource"], request["id"]) for request in requests] == [
        ("contact-details-change-request", 1),
        ("member-custom-field-assignment-change-request", 2),
    ]
    assert api.calls[0].params["created_at__gte"] == "2026-12-01T00:00:00.000Z"
    assert [(call.method, call.path) for call in api.calls[2:]] == [
        ("GET", "contact-details-change-request/1/accept/"),
        ("GET", "member-custom-field-assignment-change-request/2/deny/"),
    ]


def test_refuses_what_is_not_a_change_request() -> None:
    with pytest.raises(ValueError, match="change request"):
        FakeApi(lambda call, index: Answer()).client().change_requests.accept(f"{URL_PREFIX}member/2/")


ANSWER: dict[str, Any] = {"valid": True, "card": {"name": "Mitgliedsausweis", "fields": []}}


@pytest.mark.parametrize(
    ("scan", "token"),
    [
        ("https://easyverein.com/public/TSV1/passes/verify/12:abc-DEF_9/", "12:abc-DEF_9"),
        ("12:abc-DEF_9", "12:abc-DEF_9"),
    ],
)
def test_checks_a_pass(scan: str, token: str) -> None:
    api = FakeApi(lambda call, index: Answer(body=ANSWER))

    assert api.client().passes.verify(scan, fields=["id", "member"]) == ANSWER
    assert api.calls[0].path == f"pass/verify/{token}/"
    assert (api.calls[0].key, api.calls[0].params) == ("key", {"query": "{id,member}"})


def test_reports_a_forged_or_deleted_pass_as_invalid() -> None:
    api = FakeApi(lambda call, index: Answer(404, body={"detail": "Nicht gefunden."}))

    assert api.client().passes.verify("12:forged") == {"valid": False, "card": None}
    assert verify_pass("12:forged", transport=api.transport) == {"valid": False, "card": None}


def test_checks_a_pass_without_a_key_for_public_scanners() -> None:
    api = FakeApi(lambda call, index: Answer(body=ANSWER))

    assert (
        verify_pass("https://easyverein.com/public/TSV1/passes/verify/12:abc/", transport=api.transport)
        == ANSWER
    )
    assert api.calls[0].key == ""


@pytest.mark.parametrize("scan", ["", "https://easyverein.com/public/TSV1/passes/", "a b"])
def test_refuses_what_is_no_verification_link(scan: str) -> None:
    with pytest.raises(ValueError, match="verification link"):
        verify_pass(scan)
