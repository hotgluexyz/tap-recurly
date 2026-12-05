"""Stream type classes for tap-recurly.

Schemas live in ``tap_recurly/schemas`` and are generated from Recurly's v2021-02-25 OpenAPI spec.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from typing_extensions import override

from tap_recurly.client import RecurlyStream


class AccountsStream(RecurlyStream):
    """Customer accounts (code, company, contact, bill-to address, billing info summary)."""

    name = "accounts"
    path = "/accounts"


class InvoicesStream(RecurlyStream):
    """Charge and credit invoices with their line items.

    The list endpoint embeds line items but truncates them on large invoices
    (``has_more_line_items``); those invoices get their full line item list fetched.
    """

    name = "invoices"
    path = "/invoices"

    @override
    def post_process(self, row: dict, context: dict | None = None) -> dict | None:
        if row.get("has_more_line_items"):
            row["line_items"] = list(self.paginate(f"/invoices/{row['id']}/line_items"))
            row["has_more_line_items"] = False
        return row


class TransactionsStream(RecurlyStream):
    """Payments, refunds, and card verifications with their invoice and payment method."""

    name = "transactions"
    path = "/transactions"


class CreditPaymentsStream(RecurlyStream):
    """Credit applied from a credit invoice to a charge invoice, or refunded."""

    name = "credit_payments"
    path = "/credit_payments"


class ItemsStream(RecurlyStream):
    """Catalog items (one-time charges and item-backed add-ons)."""

    name = "items"
    path = "/items"


class PlansStream(RecurlyStream):
    """Subscription plans."""

    name = "plans"
    path = "/plans"


class AddOnsStream(RecurlyStream):
    """Plan add-ons across every plan.

    Editing an add-on does not change its plan's ``updated_at``, so this stream lists all plans
    and keeps one ``updated_at`` bookmark across them instead of following incremental plans.
    """

    name = "add_ons"
    path = "/plans/{plan_id}/add_ons"
    is_sorted = False  # sorted per plan, not across plans

    @override
    def get_url_params(self, context: dict | None, next_page_token: Any | None) -> dict[str, Any]:
        # Use the stream-level bookmark, not a per-plan partition.
        return super().get_url_params(None, next_page_token)

    @override
    def get_records(self, context: dict | None) -> Iterable[dict]:
        for plan in self.paginate("/plans"):
            yield from super().get_records({"plan_id": plan["id"]})
