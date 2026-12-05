"""Recurly v3 API client and base stream."""

from __future__ import annotations

import math
import random
import time
from collections.abc import Iterable
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlparse

import requests
from hotglue_singer_sdk.authenticators import BasicAuthenticator
from hotglue_singer_sdk.exceptions import FatalAPIError
from hotglue_singer_sdk.streams import RESTStream
from typing_extensions import override

SCHEMAS_DIR = Path(__file__).parent / "schemas"

API_URLS = {
    "us": "https://v3.recurly.com",
    "eu": "https://v3.eu.recurly.com",
}
API_VERSION = "v2021-02-25"
PAGE_SIZE = 200
MAX_RATE_LIMIT_WAIT = 300


class RecurlyStream(RESTStream):
    """Base stream for Recurly list endpoints.

    List responses look like ``{"object": "list", "has_more": bool, "next": "/path?cursor=...",
    "data": [...]}``. Incremental streams sort by ``updated_at`` ascending and filter with
    ``begin_time``, the order Recurly recommends so updated records never move behind the cursor.
    """

    records_jsonpath = "$.data[*]"
    primary_keys: ClassVar[list[str]] = ["id"]
    replication_key = "updated_at"
    is_sorted = True

    @property
    def schema_filepath(self) -> Path:
        return SCHEMAS_DIR / f"{self.name}.json"

    @override
    @property
    def url_base(self) -> str:
        region = (self.config.get("region") or "us").lower()
        if region not in API_URLS:
            raise ValueError(
                f"Unsupported Recurly region '{region}', expected one of {list(API_URLS)}"
            )
        return API_URLS[region]

    @override
    @property
    def authenticator(self) -> BasicAuthenticator:
        return BasicAuthenticator.create_for_stream(
            self, username=self.config["api_key"], password=""
        )

    @override
    @property
    def http_headers(self) -> dict:
        return {
            "Accept": f"application/vnd.recurly.{API_VERSION}+json",
            "User-Agent": "hotglue-tap-recurly",
        }

    @override
    def get_next_page_token(
        self, response: requests.Response, previous_token: Any | None
    ) -> Any | None:
        return _next_cursor(response.json(), previous_token, self.path)

    @override
    def get_url_params(self, context: dict | None, next_page_token: Any | None) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": PAGE_SIZE}
        if self.replication_key:
            params["sort"] = self.replication_key
            params["order"] = "asc"
            start = self.get_starting_timestamp(context)
            if start:
                params["begin_time"] = start.isoformat()
        if next_page_token:
            params["cursor"] = next_page_token
        return params

    # --- Rate limiting ---------------------------------------------------
    # On 429, wait until Recurly's Retry-After / X-RateLimit-Reset (epoch seconds) before the
    # SDK's bounded exponential retry fires.
    @override
    def validate_response(self, response: requests.Response) -> None:
        if response.status_code == 429:
            wait = self._rate_limit_wait(response.headers)
            self.logger.warning("Recurly rate limit hit, waiting %.0fs before retrying", wait)
            time.sleep(wait)
        super().validate_response(response)

    @staticmethod
    def _rate_limit_wait(headers: Any) -> float:
        """Seconds to wait: Retry-After (seconds or HTTP date), else X-RateLimit-Reset, else jitter."""
        now = time.time()
        retry_after = headers.get("Retry-After")
        if retry_after:
            try:
                wait = float(retry_after)
            except ValueError:
                try:
                    wait = parsedate_to_datetime(retry_after).timestamp() - now
                except (TypeError, ValueError):
                    wait = math.nan
            if math.isfinite(wait) and wait >= 0:
                return min(wait, MAX_RATE_LIMIT_WAIT)
        try:
            wait = float(headers.get("X-RateLimit-Reset") or "nan") - now
        except ValueError:
            wait = math.nan
        if math.isfinite(wait):
            return min(max(wait, 1), MAX_RATE_LIMIT_WAIT)
        return random.uniform(5, 15)

    @override
    def backoff_max_tries(self) -> int:
        return 8

    def paginate(self, path: str, params: dict | None = None) -> Iterable[dict]:
        """Yield every record of a list endpoint, outside the stream's main request loop."""
        params = {"limit": PAGE_SIZE, **(params or {})}
        url = f"{self.url_base}{path}"

        @self.request_decorator
        def _get(query: dict) -> requests.Response:
            response = self.requests_session.get(
                url,
                params=query,
                headers={**self.http_headers, **self.authenticator.auth_headers},
                timeout=self.timeout,
            )
            self.validate_response(response)
            return response

        while True:
            body = _get(params).json()
            cursor = _next_cursor(body, params.get("cursor"), path)
            yield from body["data"]
            if cursor is None:
                return
            params = {**params, "cursor": cursor}

    @override
    def response_error_message(self, response: requests.Response) -> str:
        message = super().response_error_message(response)
        try:
            body = response.json()
        except ValueError:
            return message
        error = body.get("error") if isinstance(body, dict) else None
        if not isinstance(error, dict):
            return message
        return f"{message} ({error.get('type')}: {error.get('message')})"


def _next_cursor(body: Any, previous_cursor: str | None, path: str) -> str | None:
    """Validate a list page and return the cursor of the next page, or None on the last page.

    Raises instead of ending early, or looping, when the page is malformed: no ``data`` array,
    ``has_more`` without a cursor, or the same cursor that requested this page.
    """
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        raise FatalAPIError(f"Unexpected Recurly list response for {path}: no 'data' array")
    if not body.get("has_more"):
        return None
    cursor = parse_qs(urlparse(body.get("next") or "").query).get("cursor", [None])[0]
    if not cursor:
        raise FatalAPIError(
            f"Recurly returned has_more=true without a next cursor for {path}: {body.get('next')!r}"
        )
    if cursor == previous_cursor:
        raise FatalAPIError(f"Recurly returned the same cursor again for {path}: {cursor!r}")
    return cursor
