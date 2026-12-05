"""Tests standard tap features using the built-in SDK tests library."""

import datetime
import json

import pytest
import requests
from hotglue_singer_sdk.testing import get_standard_tap_tests

from tap_recurly.tap import TapRecurly

SAMPLE_CONFIG = {
    "start_date": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"),
    "api_key": "placeholder",
}

# _test_stream_connections makes live HTTP calls; excluded by default.
_STANDARD_TESTS = [
    t
    for t in get_standard_tap_tests(TapRecurly, config=SAMPLE_CONFIG)
    if getattr(t, "__name__", "") != "_test_stream_connections"
]


@pytest.mark.parametrize("test_func", _STANDARD_TESTS)
def test_standard(test_func):
    """Run built-in SDK tap tests (CLI output and catalog discovery)."""
    test_func()


def _list_response(body: dict) -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps(body).encode()
    return response


def test_pagination_follows_recurly_cursor_and_region():
    tap = TapRecurly(config={**SAMPLE_CONFIG, "region": "eu"})
    stream = tap.streams["invoices"]

    assert stream.url_base == "https://v3.eu.recurly.com"

    more = _list_response(
        {
            "has_more": True,
            "next": "/invoices?begin_time=2026-01-01T00%3A00%3A00Z&cursor=abc123%3A1796450507.98&limit=200",
            "data": [],
        }
    )
    assert stream.get_next_page_token(more, None) == "abc123:1796450507.98"
    params = stream.get_url_params(None, "abc123:1796450507.98")
    assert params["cursor"] == "abc123:1796450507.98"
    assert params["sort"] == "updated_at" and params["order"] == "asc"

    last = _list_response({"has_more": False, "next": None, "data": []})
    assert stream.get_next_page_token(last, "abc123:1796450507.98") is None
