# tap-recurly

A [Singer](https://www.singer.io/) tap for the [Recurly v3 API](https://recurly.com/developers/api/), built with the [Hotglue Singer SDK](https://github.com/hotgluexyz/HotglueSingerSDK).

- Private API key auth (HTTP Basic, key as username), US or EU data center.
- Pinned API version `v2021-02-25` (`Accept: application/vnd.recurly.v2021-02-25+json`).
- Every stream is incremental on `updated_at`: requests use `sort=updated_at&order=asc&begin_time=<bookmark>`, the order Recurly recommends so updated records never move behind the cursor. `begin_time` is inclusive, so the record at the bookmark is emitted again on the next run.
- Cursor pagination (`has_more` / `next`), 200 records per page.
- 429s wait for `Retry-After` / `X-RateLimit-Reset`, then retry with the SDK's bounded exponential backoff (8 tries). 5xx responses retry the same way.

## Streams

| Stream | Endpoint | Primary key | Replication key | Notes |
| ------ | -------- | ----------- | --------------- | ----- |
| `accounts` | `GET /accounts` | `id` | `updated_at` | Code, company, contact, address, billing info summary |
| `invoices` | `GET /invoices` | `id` | `updated_at` | Charge and credit invoices with nested `line_items`, `transactions`, `credit_payments`. Invoices with `has_more_line_items` get their full list from `GET /invoices/{id}/line_items`. |
| `transactions` | `GET /transactions` | `id` | `updated_at` | Purchases, refunds, verifications; invoice, payment method, gateway |
| `credit_payments` | `GET /credit_payments` | `id` | `updated_at` | Credit applied from a credit invoice (`original_invoice`) to a charge invoice (`applied_to_invoice`), or refunded |
| `items` | `GET /items` | `id` | `updated_at` | Catalog items |
| `plans` | `GET /plans` | `id` | `updated_at` | Subscription plans |
| `add_ons` | `GET /plans/{plan_id}/add_ons` | `id` | `updated_at` | Lists add-ons for every plan under one stream bookmark, because editing an add-on does not change its plan's `updated_at` |

Schemas in `tap_recurly/schemas/` are generated from Recurly's v2021-02-25 OpenAPI spec ([`openapi/api.yaml`](https://github.com/recurly/recurly-client-python/blob/master/openapi/api.yaml) in the official Python client). All fields are nullable; money amounts are decimals in the invoice currency.

## Configuration

| Setting | Required | Default | Description |
| ------- | -------- | ------- | ----------- |
| `api_key` | yes | | Recurly private API key (Integrations > API Credentials). Sensitive. |
| `region` | no | `us` | `us` (`v3.recurly.com`) or `eu` (`v3.eu.recurly.com`) |
| `start_date` | no | `2000-01-01T00:00:00Z` | Earliest `updated_at` to sync on the first run |

```json
{
  "api_key": "YOUR_PRIVATE_API_KEY",
  "region": "us",
  "start_date": "2024-01-01T00:00:00Z"
}
```

A read-only key is enough for the tap. Do not commit real credentials; keep local config, catalogs, and output in the git-ignored `.secrets/` directory.

## Usage

```bash
uv venv --python 3.10 --seed .venv
uv pip install --python .venv/bin/python -e .

mkdir -p .secrets && cd .secrets   # put config.json here
../.venv/bin/tap-recurly --config config.json --discover > catalog.json

# Select streams: set "selected": true on each stream's top-level metadata entry
# (breadcrumb []), or use https://github.com/hotgluexyz/singer-discover interactively.
jq '.streams |= map(.metadata |= map(if .breadcrumb == [] then .metadata.selected = true else . end))' \
  catalog.json > catalog-selected.json

# First run: no state, syncs everything updated since start_date.
../.venv/bin/tap-recurly --config config.json --catalog catalog-selected.json > data-1.singer
jq -c 'select(.type == "STATE") | .value' data-1.singer | tail -1 > state.json

# Each later run: pass the latest state, write a new output file, then save its state.
../.venv/bin/tap-recurly --config config.json --catalog catalog-selected.json --state state.json > data-2.singer
jq -c 'select(.type == "STATE") | .value' data-2.singer | tail -1 > state.json
```

## Development

Run from the repository root:

```bash
uv pip install --python .venv/bin/python pytest
.venv/bin/pytest
uvx ruff check . && uvx ruff format --check .
```

## License

MIT — see `LICENSE`.
