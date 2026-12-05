"""Recurly tap class."""

from __future__ import annotations

from hotglue_singer_sdk import Stream, Tap
from hotglue_singer_sdk import typing as th
from typing_extensions import override

from tap_recurly.streams import (
    AccountsStream,
    AddOnsStream,
    CreditPaymentsStream,
    InvoicesStream,
    ItemsStream,
    PlansStream,
    TransactionsStream,
)

STREAM_TYPES = [
    AccountsStream,
    InvoicesStream,
    TransactionsStream,
    CreditPaymentsStream,
    ItemsStream,
    PlansStream,
    AddOnsStream,
]


class TapRecurly(Tap):
    """Singer tap for the Recurly v3 API."""

    name = "tap-recurly"

    config_jsonschema = th.PropertiesList(
        th.Property(
            "api_key",
            th.StringType,
            required=True,
            description="Recurly private API key (Integrations > API Credentials)",
        ),
        th.Property(
            "region",
            th.StringType,
            default="us",
            description="Data center of the Recurly site: 'us' (v3.recurly.com) or 'eu' (v3.eu.recurly.com)",
        ),
        th.Property(
            "start_date",
            th.DateTimeType,
            default="2000-01-01T00:00:00Z",
            description="Earliest updated_at to sync on the first run",
        ),
    ).to_dict()

    @override
    def discover_streams(self) -> list[Stream]:
        return [stream_class(tap=self) for stream_class in STREAM_TYPES]


if __name__ == "__main__":
    TapRecurly.cli()
