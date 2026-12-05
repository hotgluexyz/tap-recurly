"""Tests standard tap features using the built-in SDK tests library."""

import datetime
import json
import time
from urllib.parse import parse_qs, urlparse

import pytest
import requests
from hotglue_singer_sdk.exceptions import FatalAPIError
from hotglue_singer_sdk.testing import get_standard_tap_tests

from tap_recurly.client import RecurlyStream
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

    with pytest.raises(FatalAPIError):  # a 200 without a data array must not end the stream quietly
        stream.get_next_page_token(_list_response({}), None)


class _FakeSession(requests.Session):
    """Serves queued JSON bodies for GET requests and records the query params sent."""

    def __init__(self, bodies):
        super().__init__()
        self.bodies = list(bodies)
        self.calls = []

    def get(self, url, params=None, **kwargs):
        self.calls.append((url, dict(params or {})))
        return _list_response(self.bodies.pop(0))

    def send(self, prepared, **kwargs):
        parsed = urlparse(prepared.url)
        return self.get(
            f"{parsed.scheme}://{parsed.netloc}{parsed.path}",
            {k: v[0] for k, v in parse_qs(parsed.query).items()},
        )


def _line(i):
    return {"id": f"li{i}", "amount": 10.0}


def test_invoice_backfill_reads_every_line_item_page():
    stream = TapRecurly(config=SAMPLE_CONFIG).streams["invoices"]
    stream._requests_session = _FakeSession(
        [
            {
                "has_more": True,
                "next": "/invoices/inv1/line_items?cursor=c2&limit=200",
                "data": [_line(1), _line(2)],
            },
            {"has_more": False, "next": None, "data": [_line(3)]},
        ]
    )
    row = stream.post_process({"id": "inv1", "has_more_line_items": True, "line_items": [_line(1)]})

    assert [li["id"] for li in row["line_items"]] == ["li1", "li2", "li3"]
    assert row["has_more_line_items"] is False
    assert stream._requests_session.calls[1][1]["cursor"] == "c2"


@pytest.mark.parametrize(
    "bad_page",
    [
        {"has_more": True, "next": None, "data": [_line(2)]},  # more pages promised, no cursor
        {"has_more": False, "next": None},  # no data array
        {
            "has_more": True,
            "next": "/invoices/inv1/line_items?cursor=c2",
            "data": [_line(2)],
        },  # cursor repeats
    ],
)
def test_invoice_backfill_fails_instead_of_truncating(bad_page):
    stream = TapRecurly(config=SAMPLE_CONFIG).streams["invoices"]
    stream._requests_session = _FakeSession(
        [
            {"has_more": True, "next": "/invoices/inv1/line_items?cursor=c2", "data": [_line(1)]},
            bad_page,
        ]
    )
    embedded = [_line(1)]
    with pytest.raises(FatalAPIError):
        stream.post_process({"id": "inv1", "has_more_line_items": True, "line_items": embedded})


def test_add_ons_use_one_bookmark_for_every_plan():
    bookmark = "2026-06-01T00:00:00+00:00"
    state = {
        "bookmarks": {
            "add_ons": {"replication_key": "updated_at", "replication_key_value": bookmark}
        }
    }
    config = {**SAMPLE_CONFIG, "start_date": "2026-01-01T00:00:00Z"}
    stream = TapRecurly(config=config, state=state).streams["add_ons"]
    plans = {"has_more": False, "next": None, "data": [{"id": "plan_a"}, {"id": "plan_b"}]}
    session = _FakeSession(
        [
            plans,
            {"has_more": False, "data": [{"id": "a1", "updated_at": "2026-09-01T00:00:00Z"}]},
            {"has_more": False, "data": [{"id": "b1", "updated_at": "2026-07-01T00:00:00Z"}]},
        ]
    )
    stream._requests_session = session

    stream.sync()

    add_on_calls = [c for c in session.calls if "/add_ons" in c[0]]
    assert [c[0].rsplit("/", 2)[-2] for c in add_on_calls] == ["plan_a", "plan_b"]
    assert all(params["begin_time"] == bookmark for _, params in add_on_calls)
    # Out-of-order timestamps across plans still advance the bookmark to the newest one.
    assert stream.stream_state["replication_key_value"] == "2026-09-01T00:00:00Z"


@pytest.mark.parametrize(
    ("headers", "low", "high"),
    [
        ({"Retry-After": "0"}, 0, 0),
        ({"Retry-After": "-1", "X-RateLimit-Reset": "{now+120}"}, 110, 121),
        ({"Retry-After": "soon", "X-RateLimit-Reset": "{now+120}"}, 110, 121),
        ({"Retry-After": "nan"}, 5, 15),
        ({"X-RateLimit-Reset": "{now+10000}"}, 300, 300),
    ],
)
def test_rate_limit_wait(headers, low, high):
    now = time.time()
    resolved = {
        k: v.replace("{now+120}", str(now + 120)).replace("{now+10000}", str(now + 10000))
        for k, v in headers.items()
    }
    assert low <= RecurlyStream._rate_limit_wait(resolved) <= high


def test_accounts_never_emit_hosted_login_token(capsys):
    stream = TapRecurly(config=SAMPLE_CONFIG).streams["accounts"]
    account = {
        "id": "acct1",
        "code": "harborview-dental",
        "updated_at": "2026-12-05T06:01:45Z",
        "hosted_login_token": "secret-token",
    }
    stream._requests_session = _FakeSession([{"has_more": False, "next": None, "data": [account]}])

    stream.sync()

    messages = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    records = [m["record"] for m in messages if m["type"] == "RECORD"]
    assert len(records) == 1
    assert records[0]["id"] == "acct1"
    assert "hosted_login_token" not in records[0]
    assert "secret-token" not in json.dumps(messages)
