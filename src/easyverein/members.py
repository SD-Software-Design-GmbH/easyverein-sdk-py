from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from ._http import to_json
from .errors import ApiError
from .ids import Reference, to_id

if TYPE_CHECKING:
    from .client import Client


class Members:
    """Common tasks around members, as `client.members`."""

    def __init__(self, client: Client) -> None:
        self._client = client

    def create(self, contact: Mapping[str, Any], **member: Any) -> Any:
        """Creates the contact and the member.

        If the API rejects the member, the contact goes to the wastebasket.

        `contact` holds name, address and email. With `is_application=True` this creates a membership
        application.
        """
        to_json(member)
        contact_id = self._client.create("contact-details", contact)["id"]
        try:
            return self._client.create("member", {**member, "contact_details": contact_id})
        except ApiError as error:
            if error.status < 500:
                self._remove_contact(contact_id, error)
            raise

    def accept_application(self, member: Reference, join_date: str | None = None) -> Any:
        """Accepts a membership application. easyVerein then assigns the next free membership number."""
        data: dict[str, Any] = {"is_application": False}
        if join_date:
            data["join_date"] = join_date
        return self._client.update("member", member, data)

    def add_to_group(self, member: Reference, group: Reference, start: str) -> Any:
        """Adds a member to a group. Dates have the format `YYYY-MM-DD`.

        A member who is already in the group stays in it, one who has left it joins again.
        """
        assignment = self._find_group_assignment(member, group)
        if assignment is None:
            return self._client.create(
                "member-group-assignment",
                {
                    "user_object": to_id(member, "member"),
                    "member_group": to_id(group, "member-group"),
                    "start": start,
                },
            )
        if not assignment.get("end"):
            return assignment
        data: dict[str, Any] = {"end": None}
        if assignment["end"] <= _today():
            data["start"] = start
        return self._client.update("member-group-assignment", assignment, data)

    def remove_from_group(self, member: Reference, group: Reference, end: str) -> Any:
        """Ends the membership in a group.

        Does nothing if the member is not in the group or leaves it before `end`.
        """
        assignment = self._find_group_assignment(member, group)
        if assignment is not None and (not assignment.get("end") or assignment["end"] > end):
            return self._client.update("member-group-assignment", assignment, {"end": end})
        return assignment

    def set_custom_field(
        self, member: Reference, custom_field: Reference, value: str | int | float | bool
    ) -> Any:
        """Sets the value of a custom field, whether the member already has one or not.

        Dates have the format `YYYY-MM-DD`.
        """
        ids = {"user_object": to_id(member, "member"), "custom_field": to_id(custom_field, "custom-field")}
        assignments = self._client.list("member-custom-field-assignment", filters=ids)
        assignment = next(
            (
                entry
                for entry in assignments
                if to_id(entry["user_object"]) == ids["user_object"]
                and to_id(entry["custom_field"]) == ids["custom_field"]
            ),
            None,
        )
        text = ("True" if value else "False") if isinstance(value, bool) else str(value)
        if assignment is not None:
            return self._client.update("member-custom-field-assignment", assignment, {"value": text})
        return self._client.create("member-custom-field-assignment", {**ids, "value": text})

    def _remove_contact(self, contact_id: int, reason: ApiError) -> None:
        try:
            self._client.delete("contact-details", contact_id)
        except Exception:
            reason.args = (f"{reason.args[0]} (contact-details {contact_id} could not be removed)",)

    def _find_group_assignment(self, member: Reference, group: Reference) -> Any:
        ids = {"user_object": to_id(member, "member"), "member_group": to_id(group, "member-group")}
        assignments = self._client.list("member-group-assignment", filters=ids)
        return next(
            (
                entry
                for entry in assignments
                if to_id(entry["user_object"]) == ids["user_object"]
                and to_id(entry["member_group"]) == ids["member_group"]
            ),
            None,
        )


def _today() -> str:
    return datetime.now(ZoneInfo("Europe/Berlin")).date().isoformat()
