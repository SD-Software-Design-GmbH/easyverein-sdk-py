from __future__ import annotations

import contextlib
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any, Literal, NotRequired, TypedDict

from .ids import Reference, to_id

if TYPE_CHECKING:
    from .client import Client, Entry, FileContent


class InvoiceItem(TypedDict):
    """One position of an invoice. `unit_price` is the price of one piece in euros."""

    title: str
    quantity: int | float | Decimal
    unit_price: int | float | Decimal
    description: NotRequired[str]


class Invoices:
    """Common tasks around invoices, as `client.invoices`."""

    def __init__(self, client: Client) -> None:
        self._client = client

    def create(
        self,
        *,
        kind: Literal["revenue", "expense"],
        contact: Reference,
        description: str,
        items: Sequence[InvoiceItem],
        pdf: FileContent | None = None,
        finalize: bool = False,
    ) -> Any:
        """Creates an invoice with items, calculates the total and attaches the PDF.

        `kind` is `revenue` for an invoice to somebody, `expense` for one you received. `contact` is the
        contact the invoice belongs to, not the member. Without `finalize` the invoice stays a draft; once
        finalized it gets its number and can no longer be changed. If the API rejects the PDF, the draft goes
        to the wastebasket.
        """
        draft = self._client.request(
            "POST",
            "invoice/create-invoice",
            json={
                "kind": kind,
                "related_address": to_id(contact, "contact-details"),
                "description": description,
                "invoice_items": [dict(item) for item in items],
                "total_price": _total(items),
                "is_draft": True,
            },
        )
        if pdf is not None:
            self._attach(draft, pdf)
        if finalize:
            return self._client.update("invoice", draft, {"is_draft": False})
        return self._client.get("invoice", draft)

    def _attach(self, draft: Entry, pdf: FileContent) -> None:
        try:
            self._client.upload("invoice", draft, "path", pdf, "invoice.pdf")
        except BaseException:
            with contextlib.suppress(Exception):
                self._client.delete("invoice", draft)
            raise


def _total(items: Sequence[InvoiceItem]) -> str:
    total = sum(
        (Decimal(str(item["quantity"])) * Decimal(str(item["unit_price"])) for item in items), Decimal(0)
    )
    return str(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
